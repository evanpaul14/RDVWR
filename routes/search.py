"""Post, community, and user search plus subreddit autocomplete."""
from reddit.budget import budgeted
from curl_cffi.requests.exceptions import Timeout
from flask import Blueprint, jsonify, request
from parsing.media_detection import extract_posts, clean_url
from core.config import DISABLE_NSFW
from reddit.client import reddit_get
from gql.search import (fetch_gql_search_posts, fetch_gql_search_posts_nsfw, fetch_gql_search_users,
    fetch_gql_search_communities)
from core.cache import fetch_cache, CACHE_TTL_FEED, cached_json, server_cache
from core.helpers import (FEED_LIMIT, error_response, hydrate_linked_posts, is_waf_block, log,
    GqlFirst, UpstreamError)
from core.config import SEARCH_SORTS

bp = Blueprint("search", __name__)


# ── Subreddit autocomplete ────────────────────────────────────────────────────

def fetch_subreddit_autocomplete(q, limit=8, timeout=5):
    """Raw `data` dicts of the subreddits Reddit's autocomplete suggests for `q` (at most 10)."""
    resp = reddit_get(
        "https://www.reddit.com/api/subreddit_autocomplete_v2.json",
        params={"query": q, "include_over_18": str(not DISABLE_NSFW).lower(),
                "include_profiles": "false", "limit": limit},
        timeout=timeout)
    if resp.status_code != 200:
        raise UpstreamError.from_status(resp.status_code)
    return [c["data"] for c in resp.json().get("data", {}).get("children", [])
            if c.get("data", {}).get("display_name")
            and not (DISABLE_NSFW and c["data"].get("over18"))]


@bp.route("/api/subreddit-search")
def subreddit_search():
    q = request.args.get("q", "").strip()
    if len(q) < 2:
        return jsonify({"subs": []})
    try:
        subs = [{
            "name":        d.get("display_name", ""),
            "icon":        clean_url(d.get("icon_img") or d.get("community_icon") or ""),
            "subscribers": d.get("subscribers", 0),
            "over18":      bool(d.get("over18")),
        } for d in fetch_subreddit_autocomplete(q)]
        return jsonify({"subs": subs[:8]})
    except Exception as e:
        log.warning("subreddit_search failed q=%r: %s", q, e)
        return jsonify({"subs": []})


# ── Search API ───────────────────────────────────────────────────────────────

@fetch_cache(CACHE_TTL_FEED)
@budgeted
def fetch_search_posts(q, sort='relevance', t='all', sub='', nsfw=False, after='', nsfw_only=False, timeout=10):
    """Post search, optionally restricted to one subreddit: {"posts", "after"}. `nsfw_only`
    keeps just the over-18 posts of each page (and implies `nsfw`)."""
    nsfw_only = nsfw_only and not DISABLE_NSFW
    nsfw = nsfw or nsfw_only
    if sort not in SEARCH_SORTS:
        sort = "relevance"
    url    = f"https://www.reddit.com/r/{sub}/search.json" if sub else "https://www.reddit.com/search.json"
    params = {"q": q, "sort": sort, "t": t, "limit": FEED_LIMIT, "raw_json": 1,
              "include_over_18": int(nsfw and not DISABLE_NSFW)}
    if sub:
        params["restrict_sr"] = 1
    if after:
        params["after"] = after

    def via_gql():
        # SearchPosts never returns NSFW posts, so a search that wants them asks DynamicSearch
        # (smaller pages). `nsfw` is the same on every page of a search, so a cursor always
        # goes back to the query that gave it.
        fetch = fetch_gql_search_posts_nsfw if nsfw else fetch_gql_search_posts
        feed = fetch(q, sort, t, sub, after)
        hydrate_linked_posts(feed["posts"])
        if nsfw_only:
            feed["posts"] = [p for p in feed["posts"] if p.get("over_18")]
        return feed
    # GraphQL answers first, except for pages of a REST search (their cursor is a post fullname)
    first = GqlFirst(via_gql, "post search", run=not after.startswith("t3_"))
    if first.ok:
        return first.value
    resp = reddit_get(url, params=params, timeout=timeout)
    if is_waf_block(resp) and first.waf_fallback():
        try:
            return via_gql()
        except Exception as e:
            log.warning("gql post search failed q=%r: %s", q, e)
    if resp.status_code != 200:
        raise UpstreamError.from_status(resp.status_code)
    try:
        listing = resp.json()["data"]
    except (ValueError, KeyError, TypeError):   # an HTML page with a 200 (an unknown multi, say)
        raise UpstreamError("Reddit returned an unexpected response")
    posts   = extract_posts(listing)
    if nsfw_only:
        posts = [p for p in posts if p.get("over_18")]
    hydrate_linked_posts(posts)
    return {"posts": posts, "after": listing.get("after")}


@bp.route("/api/search")
@server_cache(CACHE_TTL_FEED)
def search_posts():
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify({"error": "Missing query"}), 400
    try:
        return cached_json(fetch_search_posts(
            q, request.args.get("sort", "relevance"), request.args.get("t", "all"),
            request.args.get("sub", ""), request.args.get("nsfw", "0") == "1",
            request.args.get("after", ""), request.args.get("nsfw_only", "0") == "1"), CACHE_TTL_FEED)
    except UpstreamError as e:
        return e.response()
    except Timeout:
        return jsonify({"error": "Request timed out"}), 504
    except Exception:
        return error_response(500)


def _search_things(q, kind, after, timeout):
    """Raw `data` dicts of one kind (t5 subreddits / t2 users) from Reddit's search,
    plus the next-page cursor; (None, None) when the WAF blocks it. Subreddits come from
    /subreddits/search, which Reddit still answers when /search?type=sr is blocked."""
    params = {"q": q, "limit": FEED_LIMIT, "raw_json": 1}
    if kind == "t5":
        url = "https://www.reddit.com/subreddits/search.json"
        if not DISABLE_NSFW:
            params["include_over_18"] = "on"
    else:
        url = "https://www.reddit.com/search.json"
        params["type"] = "user"
    if after:
        params["after"] = after
    resp = reddit_get(url, params=params, timeout=timeout)
    if is_waf_block(resp):
        return None, None
    if resp.status_code != 200:
        raise UpstreamError.from_status(resp.status_code)
    listing = resp.json()["data"]
    return [c["data"] for c in listing["children"] if c.get("kind") == kind], listing.get("after")


def _community(d):
    return {
        "name":        d.get("display_name", ""),
        "title":       d.get("title", ""),
        "description": d.get("public_description", ""),
        "subscribers": d.get("subscribers", 0),
        "over_18":     bool(d.get("over_18") or d.get("over18")),
        "icon":        clean_url(d.get("icon_img") or d.get("community_icon") or "") or "",
    }


@budgeted
def fetch_search_communities(q, after='', timeout=10):
    """Community search: the app's GraphQL search, else Reddit's REST search (first for the
    logged-in account), else (first page only, no paging) the subreddit autocomplete. A page
    cursor goes back to the search that gave it: REST cursors are subreddit fullnames,
    anything else is GraphQL's."""
    first = GqlFirst(lambda: fetch_gql_search_communities(q, after, nsfw=not DISABLE_NSFW),
                     "community search", run=not after.startswith("t5_"))
    if first.ok:
        return first.value
    things = None
    if not after or after.startswith("t5_"):
        things, next_after = _search_things(q, "t5", after, timeout)
    if things is not None:
        return {"communities": [_community(d) for d in things if not (DISABLE_NSFW and d.get("over_18"))],
                "after": next_after}
    try:
        if first.tried:
            raise first.error
        return fetch_gql_search_communities(q, after, nsfw=not DISABLE_NSFW)
    except Exception as e:
        if after:
            raise
        log.warning("gql community search failed q=%r, using autocomplete: %s", q, e)
    return {"communities": [_community(d) for d in fetch_subreddit_autocomplete(q, limit=10, timeout=timeout)],
            "after": None}


@budgeted
def fetch_search_users(q, after='', timeout=10):
    """User search: the app's GraphQL search, else Reddit's REST search (first for the
    logged-in account, and for the pages of a REST search, whose cursor is a fullname)."""
    first = GqlFirst(lambda: fetch_gql_search_users(q, after), "user search", run=not after.startswith("t2_"))
    if first.ok:
        return first.value
    things, next_after = _search_things(q, "t2", after, timeout)
    if things is None:   # REST blocked
        if first.tried:
            raise first.error
        return fetch_gql_search_users(q, after)
    results = [{
        "name":          d.get("name", ""),
        "icon":          clean_url(d.get("icon_img") or d.get("snoovatar_img") or "") or "",
        "karma_post":    d.get("link_karma", 0),
        "karma_comment": d.get("comment_karma", 0),
        "created_utc":   d.get("created_utc", 0),
    } for d in things]
    return {"users": results, "after": next_after}


def _best_effort_search(fetch, key):
    """Community/user search answers an empty result instead of an error, so the JS
    search page just shows "none found"."""
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify({key: [], "after": None})
    try:
        return jsonify(fetch(q, request.args.get("after", "")))
    except Exception as e:
        log.warning("%s failed q=%r: %s", fetch.__name__, q, e)
        return jsonify({key: [], "after": None})


@bp.route("/api/search/communities")
@server_cache(CACHE_TTL_FEED)
def search_communities():
    return _best_effort_search(fetch_search_communities, "communities")


@bp.route("/api/search/users")
@server_cache(CACHE_TTL_FEED)
def search_users():
    return _best_effort_search(fetch_search_users, "users")
