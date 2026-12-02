"""User profile endpoints (about, trophies, posts, comments, overview) with archive fallback."""
from reddit.budget import budgeted
from flask import Blueprint, jsonify, request
from parsing.media_detection import process_post, extract_posts, clean_url
from core.config import DISABLE_NSFW
from reddit.client import reddit_get
from gql.client import fetch_gql_user_about
from gql.posts import fetch_gql_user_posts
from gql.user import fetch_gql_user_comments, fetch_gql_user_overview, OVERVIEW_PREFIX
from core.cache import fetch_cache, CACHE_TTL_FEED, CACHE_TTL_SUBREDDIT, cached_json, server_cache
from core.helpers import (FEED_LIMIT, USERNAME_RE, POST_ID_RE, add_time_param, error_response,
    validate_params, fetch_posts_by_id, hydrate_linked_posts, is_waf_block, log, GqlFirst, UpstreamError)
from reddit.archive import (_normalize_comment, _fetch_archived_posts, _fetch_archived_comments,
                     _fetch_archived_overview, _arc_cursor)

bp = Blueprint("users", __name__)


@bp.route("/api/posts/live-info")
@server_cache(30)
def get_posts_live_info():
    """Arctic Shift's score/comment-count is a snapshot from whenever it first
    crawled the post, which for recently-posted content is often just the
    author's initial upvote. Lets the frontend lazily refresh archived post
    cards with current numbers from Reddit, without blocking the initial
    (already-slow) archived-feed response on it."""
    ids = [i for i in request.args.get("ids", "").split(",") if POST_ID_RE.match(i)][:100]
    if not ids:
        return jsonify({})
    try:
        by_id = fetch_posts_by_id(ids)
        if not by_id:
            return jsonify({})
        out = {pid: {"score": d.get("score", 0), "num_comments": d.get("num_comments", 0)}
               for pid, d in by_id.items()}
        return cached_json(out, 30)
    except Exception as e:
        log.warning("live-info fetch failed: %s", e)
        return jsonify({})


@fetch_cache(CACHE_TTL_FEED)
@budgeted
def fetch_user_about(username, timeout=10):
    """The app's GraphQL profile query first, then REST (first for the logged-in account),
    which also answers when Reddit's WAF blocks GraphQL. GraphQL has no moderator /
    verified badges or award karma, so an anonymous profile shows none."""
    def via_gql():
        about = fetch_gql_user_about(username, timeout=timeout)
        if not about:
            raise UpstreamError("User not found", 404)
        return about
    first = GqlFirst(via_gql, "user about")
    if first.ok:
        return first.value
    resp = reddit_get(
        f"https://www.reddit.com/user/{username}/about.json",
        params={"raw_json": 1}, timeout=timeout, waf_key="user_about")
    if is_waf_block(resp) and first.waf_fallback():
        try:
            about = fetch_gql_user_about(username, timeout=timeout)
            if about:
                return about
        except Exception as e:
            log.warning("gql user about failed user=%s: %s", username, e)
    if resp.status_code != 200:
        raise UpstreamError.from_status(resp.status_code, "User not found")
    d    = resp.json()["data"]
    icon = clean_url(d.get("icon_img") or d.get("snoovatar_img") or "")
    sub  = d.get("subreddit") or {}
    return {
        "name":                d["name"],
        "icon":                icon or "",
        "description":         sub.get("public_description", "") or "",
        "karma_post":          d.get("link_karma", 0),
        "karma_comment":       d.get("comment_karma", 0),
        "karma_award":         d.get("awarder_karma", 0),
        "karma_total":         d.get("total_karma", d.get("link_karma", 0) + d.get("comment_karma", 0)),
        "created_utc":         d.get("created_utc", 0),
        "is_premium":          d.get("is_gold", False),
        "is_mod":              d.get("is_mod", False),
        "is_employee":         d.get("is_employee", False),
        "verified":            d.get("verified", False),
        "has_verified_email":  d.get("has_verified_email", False),
    }


@bp.route("/api/user/<username>/about")
@validate_params(username=USERNAME_RE)
@server_cache(CACHE_TTL_FEED)
def get_user_about(username):
    try:
        return cached_json(fetch_user_about(username), CACHE_TTL_FEED)
    except UpstreamError as e:
        return e.response()
    except Exception:
        return error_response(500)


@fetch_cache(CACHE_TTL_SUBREDDIT, empty_ttl=60)
@budgeted
def fetch_user_trophies(username, timeout=10):
    """Public profile trophies, shared with the no-JS profile details page."""
    try:
        resp = reddit_get(
            f"https://www.reddit.com/api/v1/user/{username}/trophies.json",
            params={"raw_json": 1}, timeout=timeout)
        if resp.status_code != 200:
            return []
        trophies = resp.json().get("data", {}).get("trophies", [])
        out = []
        for t in trophies:
            td = t.get("data", {})
            if not td.get("name"):
                continue
            out.append({
                "name":        td.get("name", ""),
                "description": td.get("description") or "",
                "icon":        clean_url(td.get("icon_40") or td.get("icon_70") or ""),
                "granted_at":  td.get("granted_at") or 0,
            })
        return out
    except Exception as e:
        log.warning("get_user_trophies failed user=%s: %s", username, e)
        return []


@bp.route("/api/user/<username>/trophies")
@validate_params(username=USERNAME_RE)
@server_cache(CACHE_TTL_SUBREDDIT)
def get_user_trophies(username):
    return cached_json({"trophies": fetch_user_trophies(username)}, CACHE_TTL_SUBREDDIT)


_PROFILE_GONE = "User not found or profile is private"


def _archived(items, hydrate):
    if hydrate:
        hydrate_linked_posts(items)
    return items, _arc_cursor(items, FEED_LIMIT)


def _fetch_listing_with_archive(username, after, do_live_request, parse_live_items,
                                fetch_archived, hydrate=False, fetch_gql=None):
    """Shared control flow for a user's posts and comments listings: serve from Reddit's
    live listing, transparently falling back to the Arctic Shift archive on 403/404 or
    an empty result (both usually mean a suspended/shadowbanned/deleted account whose
    data only survives in the archive). `fetch_gql` (the app's GraphQL listing, returning
    (items, next_after)) answers first except for the logged-in account, and when Reddit's
    WAF blocks REST. An empty first page from it goes on to REST, which can tell a gone
    account (and so the archive) from an empty one.
    Returns (items, next_after, archived)."""
    if after.startswith("arc:"):
        return (*_archived(fetch_archived(FEED_LIMIT, before=int(after[4:])), hydrate), True)

    def via_gql():
        items, next_after = fetch_gql()
        if hydrate:
            hydrate_linked_posts(items)
        return items, next_after
    first = GqlFirst(via_gql, "user listing", run=bool(fetch_gql))
    if first.ok and (first.value[0] or after):
        return (*first.value, False)
    resp = do_live_request()
    if first.ok and is_waf_block(resp):   # GraphQL's empty page stands
        return (*first.value, False)
    if fetch_gql and is_waf_block(resp) and not first.tried:
        try:
            return (*via_gql(), False)
        except Exception as e:
            log.warning("gql listing failed for %s: %s", username, e)
    if resp.status_code in (403, 404):
        try:
            items = fetch_archived(FEED_LIMIT)
            if items:
                return (*_archived(items, hydrate), True)
        except Exception as e:
            log.warning("archived fallback failed for %s: %s", username, e)
        raise UpstreamError(_PROFILE_GONE, 404)
    if resp.status_code != 200:
        raise UpstreamError.from_status(resp.status_code)
    listing = resp.json()["data"]
    items   = parse_live_items(listing)
    if not items and not after:
        try:
            archived = fetch_archived(FEED_LIMIT)
            if archived:
                return (*_archived(archived, hydrate), True)
        except Exception as e:
            log.warning("archived fallback failed for %s: %s", username, e)
    if hydrate:
        hydrate_linked_posts(items)
    return items, listing.get("after"), False


def _pair(feed, key):
    return feed[key], feed["after"]


def _listing_params(sort, t, after):
    params = {"limit": FEED_LIMIT, "raw_json": 1, "sort": sort}
    add_time_param(params, sort, t, sorts_with_time=("top",))
    if after:
        params["after"] = after
    return params


@fetch_cache(CACHE_TTL_FEED)
@budgeted
def fetch_user_posts(username, sort='new', t='', after='', timeout=10):
    """A user's submissions: {"posts", "after"}, plus "archived": True when served
    from the Arctic Shift archive."""
    posts, next_after, archived = _fetch_listing_with_archive(
        username, after,
        do_live_request=lambda: reddit_get(f"https://www.reddit.com/user/{username}/submitted.json",
                                            params=_listing_params(sort, t, after), timeout=timeout),
        parse_live_items=extract_posts,
        fetch_archived=lambda limit, before=None: _fetch_archived_posts(username, limit, before=before),
        hydrate=True,
        fetch_gql=lambda: _pair(fetch_gql_user_posts(username, sort, t, after), "posts"),
    )
    return {"posts": posts, "after": next_after, **({"archived": True} if archived else {})}


def _parse_comment_listing(listing):
    return [_normalize_comment(c["data"]) for c in listing["children"] if c.get("kind") == "t1"]


@fetch_cache(CACHE_TTL_FEED)
@budgeted
def fetch_user_comments(username, sort='new', t='', after='', timeout=10):
    """A user's comments: {"comments", "after"}, plus "archived" like fetch_user_posts."""
    comments, next_after, archived = _fetch_listing_with_archive(
        username, after,
        do_live_request=lambda: reddit_get(f"https://www.reddit.com/user/{username}/comments.json",
                                            params=_listing_params(sort, t, after), timeout=timeout),
        parse_live_items=_parse_comment_listing,
        fetch_archived=lambda limit, before=None: _fetch_archived_comments(username, limit, before=before),
        fetch_gql=lambda: _pair(fetch_gql_user_comments(username, sort, t, after), "comments"),
    )
    return {"comments": comments, "after": next_after, **({"archived": True} if archived else {})}


def _user_listing_endpoint(fetch, username):
    try:
        return cached_json(fetch(username, request.args.get("sort", "new"), request.args.get("t", ""),
                                 request.args.get("after", "")), CACHE_TTL_FEED)
    except UpstreamError as e:
        return e.response()
    except Exception:
        return error_response(500)


@bp.route("/api/user/<username>/posts")
@validate_params(username=USERNAME_RE)
@server_cache(CACHE_TTL_FEED)
def get_user_posts_api(username):
    return _user_listing_endpoint(fetch_user_posts, username)


@bp.route("/api/user/<username>/comments")
@validate_params(username=USERNAME_RE)
@server_cache(CACHE_TTL_FEED)
def get_user_comments_api(username):
    return _user_listing_endpoint(fetch_user_comments, username)


def _gql_overview(username, sort, t, after):
    feed = fetch_gql_user_overview(username, sort, t, after)
    hydrate_linked_posts([i["data"] for i in feed["items"] if i["type"] == "post"])
    return feed


@fetch_cache(CACHE_TTL_FEED)
@budgeted
def fetch_user_overview(username, sort='new', t='', after='', timeout=10, allow_archive=True):
    """A user's mixed posts+comments feed: {"items": [{"type", "data"}], "after"}, plus
    "archived": True when served from the Arctic Shift archive.

    allow_archive=False skips the Arctic Shift fallback entirely (which does
    two sequential slow third-party API calls) and just reports the failure,
    so a caller that can't afford to block on it — namely SSR page injection —
    gets a fast answer and leaves the archive fetch to a later, non-blocking
    client-side request instead."""
    if after.startswith("arc:"):
        items, next_after = _fetch_archived_overview(username, before=int(after[4:]))
        return {"items": items, "after": next_after, "archived": True}
    if after.startswith(OVERVIEW_PREFIX):   # a composite cursor only GraphQL can continue
        return _gql_overview(username, sort, t, after)

    # GraphQL answers first; a later page of a REST listing (fullname cursor) stays on REST
    first = GqlFirst(lambda: _gql_overview(username, sort, t, after), "user overview", run=not after)
    if first.ok and first.value["items"]:
        return first.value
    resp = reddit_get(
        f"https://www.reddit.com/user/{username}/overview.json",
        params=_listing_params(sort, t, after), timeout=timeout)
    if is_waf_block(resp) and first.waf_fallback():
        try:
            return _gql_overview(username, sort, t, after)
        except UpstreamError:
            raise
        except Exception as e:
            log.warning("gql overview failed for %s: %s", username, e)
    if resp.status_code in (403, 404):
        if allow_archive:
            try:
                items, next_after = _fetch_archived_overview(username)
                if items:
                    return {"items": items, "after": next_after, "archived": True}
            except Exception as e:
                log.warning("archived overview fallback failed for %s: %s", username, e)
        raise UpstreamError(_PROFILE_GONE, 404)
    if resp.status_code != 200:
        raise UpstreamError.from_status(resp.status_code)
    listing = resp.json()["data"]
    items = []
    for child in listing["children"]:
        kind = child.get("kind")
        d    = child.get("data", {})
        if kind == "t3":
            try:
                post = process_post(d)
                if not (DISABLE_NSFW and post.get("over_18")):
                    items.append({"type": "post", "data": post})
            except Exception as e:
                log.warning("overview process_post failed id=%s: %s", d.get("id"), e)
        elif kind == "t1":
            items.append({"type": "comment", "data": _normalize_comment(d)})
    hydrate_linked_posts([i["data"] for i in items if i["type"] == "post"])
    if not items and not after and allow_archive:
        try:
            arc_items, next_after = _fetch_archived_overview(username)
            if arc_items:
                return {"items": arc_items, "after": next_after, "archived": True}
        except Exception as e:
            log.warning("archived overview fallback failed for %s: %s", username, e)
    return {"items": items, "after": listing.get("after")}


@bp.route("/api/user/<username>/overview")
@validate_params(username=USERNAME_RE)
@server_cache(CACHE_TTL_FEED)
def get_user_overview_api(username):
    return _user_listing_endpoint(fetch_user_overview, username)
