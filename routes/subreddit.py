"""Subreddit feed, about/rules/widgets, duplicates, wiki, and multireddits."""
from reddit.budget import budgeted, request as budget_request
import re
import html as html_lib
from flask import Blueprint, request
from parsing.media_detection import process_post, extract_posts, clean_url, banner_url
from parsing.reddit_html import clean_reddit_html
from parsing.rtjson import body_markdown
from reddit import login as reddit_login
from reddit.client import reddit_get
from reddit.scrape import fetch_listing_ids
from gql.duplicates import fetch_gql_duplicates
from gql.posts import fetch_gql_feed, fetch_gql_multireddit
from gql.subreddit import fetch_gql_about, fetch_gql_rules, fetch_gql_extras
from gql.wiki import fetch_gql_wiki
from core.cache import fetch_cache, CACHE_TTL_FEED, CACHE_TTL_SUBREDDIT, cached_json, server_cache
from core.helpers import (api_errors, FEED_LIMIT, SUBREDDIT_RE, USERNAME_RE, POST_ID_RE, MULTINAME_RE,
    add_time_param, feed_time, fetch_posts_by_id, validate_params,
    hydrate_linked_posts, is_waf_block, log, parallel, GqlFirst, UpstreamError)
from core.lang import lang_fields
from core.config import FEED_SORTS, POPULAR_REGIONS

bp = Blueprint("subreddit", __name__)


_WIDGET_KINDS = {"community-list", "calendar", "image", "textarea", "button", "menu"}


@fetch_cache(CACHE_TTL_SUBREDDIT, empty_ttl=60)
@budgeted
def fetch_widgets(subreddit, timeout=10):
    """A subreddit's sidebar widgets, in display order. Best-effort: [] on any failure."""
    try:
        resp = reddit_get(
            f"https://www.reddit.com/r/{subreddit}/api/widgets.json",
            params={"progressive_images": "true", "raw_json": 1}, timeout=timeout)
        if resp.status_code != 200:
            return []
        d       = resp.json()
        items   = d.get("items", {})
        order   = (d.get("layout", {}).get("sidebar", {}) or {}).get("order", [])
        topbar  = (d.get("layout", {}).get("topbar", {}) or {}).get("order", [])
        widgets = []
        for wid in [*topbar, *order]:
            w = items.get(wid)
            if not w or w.get("kind") not in _WIDGET_KINDS:
                continue
            kind = w["kind"]
            entry = {"kind": kind, "name": w.get("shortName", "")}
            if kind == "community-list":
                entry["items"] = [{
                    "name": c.get("name", ""),
                    "icon": clean_url(c.get("communityIcon") or c.get("iconUrl") or ""),
                    "subscribers": c.get("subscribers", 0),
                    "over18": bool(c.get("isNSFW")),
                } for c in w.get("data", [])]
            elif kind == "calendar":
                entry["events"] = [{
                    "title": ev.get("title", ""),
                    "startTime": ev.get("startTime"),
                    "allDay": bool(ev.get("allDay")),
                } for ev in w.get("data", [])][:8]
            elif kind == "image":
                entry["images"] = [{
                    "url": clean_url(im.get("url") or ""),
                    "linkUrl": im.get("linkUrl") or "",
                } for im in w.get("data", []) if im.get("url")]
            elif kind == "textarea":
                entry["text"] = w.get("text", "")
                entry["text_html"] = clean_reddit_html(w.get("textHtml"))
            elif kind == "button":
                entry["buttons"] = [{
                    "text": b.get("text", ""),
                    "url": b.get("url", ""),
                    "color": b.get("color", ""),
                } for b in w.get("buttons", [])]
            elif kind == "menu":
                entry["links"] = [{
                    "text": m.get("text", ""),
                    "url": m.get("url", ""),
                } for m in w.get("data", []) if m.get("url")]
            content_key = {"community-list": "items", "calendar": "events", "image": "images",
                           "button": "buttons", "menu": "links"}.get(kind)
            if content_key is not None and not entry.get(content_key):
                continue
            if kind == "textarea" and not entry.get("text", "").strip():
                continue
            widgets.append(entry)
        return widgets
    except Exception as e:
        log.warning("fetch_widgets failed sub=%s: %s", subreddit, e)
        return []


@bp.route("/api/r/<subreddit>/widgets")
@validate_params(subreddit=SUBREDDIT_RE)
@server_cache(CACHE_TTL_SUBREDDIT)
def get_widgets(subreddit):
    return cached_json({"widgets": fetch_widgets(subreddit)}, CACHE_TTL_SUBREDDIT)


# Reddit's error responses for non-200 subreddit requests carry a "reason" field
# identifying why access was blocked, distinct from a plain "doesn't exist" 404.
_SUBREDDIT_ERROR_MESSAGES = {
    "banned":      "This subreddit has been banned",
    "private":     "This subreddit is private",
    "quarantined": "This subreddit is quarantined",
    "gated":       "This subreddit requires content-warning acknowledgement",
}

def _subreddit_error_state(resp):
    """Classify a non-200 subreddit response. Returns (state, message)."""
    try:
        body = resp.json() or {}
    except Exception:
        body = {}
    reason = body.get("reason")
    if reason in _SUBREDDIT_ERROR_MESSAGES:
        message = (body.get("quarantine_message") or body.get("interstitial_warning_message")
                   or _SUBREDDIT_ERROR_MESSAGES[reason])
        return reason, message
    if resp.status_code == 404:
        return "not_found", "Subreddit not found"
    # A 403 that isn't JSON is Reddit's WAF block page, not a private subreddit.
    if resp.status_code == 403 and "json" in resp.headers.get("content-type", ""):
        return "private", "Subreddit is private"
    return "error", f"Reddit returned {resp.status_code}"


def _subreddit_error(resp):
    """Classify a non-200 subreddit response into an UpstreamError."""
    state, message = _subreddit_error_state(resp)
    status = 404 if state in ("banned", "not_found") else 403 if state != "error" else resp.status_code
    return UpstreamError(message, status, state)


def _quarantine_fallback_posts(subreddit, after=None, target=FEED_LIMIT):
    """Quarantined subreddit listings are blocked for anonymous sessions even after
    opt-in. Fall back: paginate the comments feed (accessible) to collect post IDs,
    then batch-fetch those posts via /by_id/."""
    from reddit.client import _get_quarantine_session
    s = _get_quarantine_session()
    try:
        seen, ids, cursor = set(), [], after
        for _ in range(4):          # up to 4 pages of comments (400 comments max)
            params = {"limit": 100, "raw_json": 1}
            if cursor:
                params["after"] = cursor
            rc = budget_request(s.get,
                f"https://www.reddit.com/r/{subreddit}/comments.json",
                params=params,
                timeout=10,
            )
            if not rc.ok:
                break
            data = rc.json().get("data", {})
            for c in data.get("children", []):
                lid = c.get("data", {}).get("link_id", "")
                if lid and lid not in seen:
                    seen.add(lid)
                    ids.append(lid)
            cursor = data.get("after")
            if not cursor or len(ids) >= target:
                break
        if not ids:
            return [], None
        rb = budget_request(s.get,
            f"https://www.reddit.com/by_id/{','.join(ids[:target])}.json",
            params={"raw_json": 1},
            timeout=10,
        )
        if not rb.ok:
            return [], None
        return extract_posts(rb.json()["data"]), cursor
    except Exception as e:
        log.warning("quarantine fallback failed sub=%s: %s", subreddit, e)
        return [], None


def _scraped_combined_feed(subreddit, sort, after):
    """{"posts", "after"} for a combined feed's New or Rising: ids from the listing page,
    the posts themselves from by_id."""
    ids, next_id = fetch_listing_ids(subreddit, sort, (after or "").removeprefix("t3_"))
    raw = fetch_posts_by_id(ids)
    posts = extract_posts({"children": [{"kind": "t3", "data": raw[i]} for i in ids if i in raw]})
    if not posts:
        raise UpstreamError("Reddit returned 403", 403)
    hydrate_linked_posts(posts)
    return {"posts": posts, "after": f"t3_{next_id}" if next_id else None}


def _gql_feed(subreddit, sort, t, after, region=''):
    feed = fetch_gql_feed(subreddit, sort, t, after, region=region)
    hydrate_linked_posts(feed["posts"])
    return feed


def _listing_url(subreddit, sort):
    """The JSON listing URL of a subreddit feed. A literal "+" in combined feeds (a+b) makes
    oauth.reddit.com redirect to the HTML front page; the percent-encoded form returns the
    merged listing."""
    if subreddit.lower() == 'all':
        # Reddit answers /r/all with a block page but serves the same feed as the combined
        # feed "all+". That refuses New and Rising, which are site-wide at /new and /rising
        # (except as the logged-in account, whose /new is its home feed).
        if sort not in ('new', 'rising'):
            return f"https://www.reddit.com/r/all%2B/{sort}.json"
        if not reddit_login.request_account_active():
            return f"https://www.reddit.com/{sort}.json"
    return f"https://www.reddit.com/r/{subreddit.replace('+', '%2B')}/{sort}.json"


@fetch_cache(CACHE_TTL_FEED)
@budgeted
def fetch_feed(subreddit, sort, t='', after='', quarantine_opt_in=False, region='', timeout=10):
    """A subreddit (or a+b combined) listing: {"posts", "after"}. Raises UpstreamError
    (with .state set, see _subreddit_error_state) when Reddit refuses it. `region` is
    r/popular's (core.config.POPULAR_REGIONS); '' lets Reddit pick it from the server's IP."""
    url   = _listing_url(subreddit, sort)
    params = {"limit": FEED_LIMIT, "raw_json": 1}
    add_time_param(params, sort, feed_time(sort, t))
    if after:
        params["after"] = after
    region = region if subreddit.lower() == 'popular' and region in POPULAR_REGIONS else ''
    if region:
        params["geo_filter"] = region
    # The app's GraphQL feed answers first; it has no combined (a+b) feeds or quarantine opt-in.
    # Nor r/all, nor the real r/popular: its popular feed ranks live game/episode threads first
    # and reshuffles between pages, so it is only r/popular's fallback for a WAF block.
    first = GqlFirst(lambda: _gql_feed(subreddit, sort, t, after), "feed",
                     run='+' not in subreddit and not quarantine_opt_in
                         and subreddit.lower() not in ('popular', 'all'))
    if first.ok:
        return first.value
    resp = reddit_get(url, quarantine=bool(quarantine_opt_in), params=params, timeout=timeout)
    if resp.status_code != 200:
        if '+' in subreddit and sort in ("new", "rising"):
            # Reddit's JSON API refuses these sorts of combined feeds; the listing page has them
            try:
                return _scraped_combined_feed(subreddit, sort, after)
            except Exception as e:
                log.warning("scraped combined feed failed sub=%s sort=%s: %s", subreddit, sort, e)
        if is_waf_block(resp) and '+' not in subreddit and subreddit.lower() != 'all' and first.waf_fallback():
            # Reddit blocks this IP's REST requests: the app's GraphQL endpoint still answers
            # (it has no r/all, and its popular feed is a different one)
            try:
                return _gql_feed(subreddit, sort, t, after, region)
            except UpstreamError:
                raise
            except Exception as e:
                log.warning("gql feed failed sub=%s: %s", subreddit, e)
        if quarantine_opt_in and _subreddit_error_state(resp)[0] == "quarantined":
            posts, fallback_after = _quarantine_fallback_posts(subreddit, after or None)
            if posts:
                hydrate_linked_posts(posts)
                return {"posts": posts, "after": fallback_after}
        raise _subreddit_error(resp)
    listing = resp.json()["data"]
    posts   = extract_posts(listing)
    next_after = listing.get("after")
    if not posts and quarantine_opt_in:
        posts, next_after = _quarantine_fallback_posts(subreddit, after or None)
    hydrate_linked_posts(posts)
    return {"posts": posts, "after": next_after}


@bp.route("/api/r/<subreddit>")
@validate_params(subreddit=SUBREDDIT_RE)
@server_cache(CACHE_TTL_FEED)
@api_errors
def get_posts(subreddit):
    sort = request.args.get("sort", "top")
    if sort not in FEED_SORTS:
        sort = "top"
    return cached_json(fetch_feed(subreddit, sort, request.args.get("t", ""),
                                  request.args.get("after", ""),
                                  bool(request.args.get("quarantine_opt_in", "")),
                                  request.args.get("geo", "")), CACHE_TTL_FEED)


@fetch_cache(CACHE_TTL_FEED)
@budgeted
def fetch_about(subreddit, timeout=10):
    """_fetch_about plus `lang`, the detected language of the sidebar text (drives the translate button)."""
    about = _fetch_about(subreddit, timeout)
    return {**about, **lang_fields(about.get("sidebar") or about.get("description") or "")}


def _fetch_about(subreddit, timeout):
    """A subreddit's header info. `sidebar` is the raw markdown the JS sidebar renders;
    `sidebar_html` is Reddit's pre-rendered, sanitized copy for the noscript page.
    The weekly counts and ranking only come from GraphQL, fetched alongside REST's answer.
    GraphQL's own about answers first, though it has no "online now" count."""
    first = GqlFirst(lambda: fetch_gql_about(subreddit, timeout), "about")
    if first.ok:
        return first.value
    resp, extras = parallel(
        lambda: reddit_get(f"https://www.reddit.com/r/{subreddit}/about.json",
                           params={"raw_json": 1}, timeout=timeout),
        lambda: fetch_gql_extras(subreddit, timeout))
    if is_waf_block(resp) and first.waf_fallback():
        try:
            return fetch_gql_about(subreddit)
        except UpstreamError:
            raise
        except Exception as e:
            log.warning("gql about failed sub=%s: %s", subreddit, e)
    if resp.status_code != 200:
        raise _subreddit_error(resp)
    d      = resp.json()["data"]
    icon   = clean_url(d.get("icon_img") or d.get("community_icon") or "")
    active = d.get("active_user_count") or d.get("accounts_active") or 0
    sub_type = d.get("subreddit_type", "public")
    state = "quarantined" if d.get("quarantine") else (sub_type if sub_type != "public" else None)
    return {
        "title":        d.get("title", subreddit),
        "description":  d.get("public_description", ""),
        "sidebar":      d.get("description", ""),
        "sidebar_html": clean_reddit_html(d.get("description_html")),
        "subscribers":  d.get("subscribers", 0),
        "user_is_subscriber": d.get("user_is_subscriber"),  # the logged-in account's membership, else None
        "active":       active,
        "icon":         icon or "",
        "state":        state,
        "created_utc":  int(d.get("created_utc") or 0),
        "banner":       banner_url(d.get("banner_background_image") or d.get("banner_img")),
        "banner_mobile": banner_url(d.get("mobile_banner_image")),
        **extras,
    }


@bp.route("/api/r/<subreddit>/about")
@validate_params(subreddit=SUBREDDIT_RE)
@server_cache(CACHE_TTL_FEED)
@api_errors
def get_about(subreddit):
    return cached_json(fetch_about(subreddit), CACHE_TTL_FEED)


@fetch_cache(CACHE_TTL_SUBREDDIT)
@budgeted
def fetch_rules(subreddit, timeout=10):
    """Best-effort: [] on any failure."""
    first = GqlFirst(lambda: fetch_gql_rules(subreddit, timeout), "rules")
    if first.ok:
        return first.value
    try:
        resp = reddit_get(
            f"https://www.reddit.com/r/{subreddit}/about/rules.json",
            params={"raw_json": 1}, timeout=timeout)
        if is_waf_block(resp):
            return fetch_gql_rules(subreddit) if not first.tried else []
        if resp.status_code != 200:
            return []
        return [{"short_name": r.get("short_name", ""), "description": r.get("description", "")}
                for r in resp.json().get("rules", [])]
    except Exception as e:
        log.warning("fetch_rules failed sub=%s: %s", subreddit, e)
        return []


@bp.route("/api/r/<subreddit>/rules")
@validate_params(subreddit=SUBREDDIT_RE)
@server_cache(CACHE_TTL_SUBREDDIT)
def get_rules(subreddit):
    return cached_json({"rules": fetch_rules(subreddit)}, CACHE_TTL_SUBREDDIT)


@budgeted
def fetch_duplicates(subreddit, post_id, after='', timeout=10):
    """Other posts linking to the same URL: {"post" (the original), "posts", "after"}."""
    def result(raw, posts, next_after):
        post = process_post(raw) if raw else None
        if post:
            post["selftext"] = body_markdown(raw.get("selftext", ""))
        hydrate_linked_posts(([post] if post else []) + posts)
        return {"post": post, "posts": posts, "after": next_after}

    def via_gql():
        found = fetch_gql_duplicates(post_id, after, timeout)
        return result(found["post"], found["posts"], found["after"])
    # GraphQL answers first, except for pages of a REST listing (their cursor is a post fullname)
    first = GqlFirst(via_gql, "duplicates", run=not after.startswith("t3_"))
    if first.ok:
        return first.value
    params = {"raw_json": 1, "limit": 25}
    if after:
        params["after"] = after
    resp = reddit_get(
        f"https://old.reddit.com/r/{subreddit}/duplicates/{post_id}.json",
        params=params, timeout=timeout, waf_key="duplicates")
    if is_waf_block(resp) and not after.startswith("t3_") and first.waf_fallback():
        try:
            return via_gql()
        except UpstreamError:
            raise
        except Exception as e:
            log.warning("gql duplicates failed id=%s: %s", post_id, e)
    if resp.status_code != 200:
        raise UpstreamError.from_status(resp.status_code, "Post not found")
    data = resp.json()
    originals = data[0]["data"]["children"]
    listing = data[1]["data"]
    return result(originals[0]["data"] if originals else None, extract_posts(listing), listing.get("after"))


@bp.route("/api/r/<subreddit>/duplicates/<post_id>")
@validate_params(subreddit=SUBREDDIT_RE, post_id=POST_ID_RE)
@server_cache(CACHE_TTL_FEED)
@api_errors
def get_duplicates(subreddit, post_id):
    return cached_json(fetch_duplicates(subreddit, post_id, request.args.get("after", "")), CACHE_TTL_FEED)


WIKI_PAGE_RE = re.compile(r'^[A-Za-z0-9_\-]+(?:/[A-Za-z0-9_\-]+)*$')


@budgeted
def fetch_wiki(subreddit, page='index', timeout=10):
    """A wiki page. `content_html` is Reddit's unsanitized HTML: the JS app runs it through
    DOMPurify, and the noscript page through media_detection.sanitize_reddit_html."""
    if not WIKI_PAGE_RE.match(page):
        raise UpstreamError("Invalid page name", 400)
    # Reddit's REST wiki JSON answers 403 to anonymous and device-token clients, so the
    # app's GraphQL endpoint goes first; REST is the fallback when that fails.
    try:
        return fetch_gql_wiki(subreddit, page)
    except UpstreamError:
        raise
    except Exception as e:
        log.warning("gql wiki failed sub=%s page=%s: %s", subreddit, page, e)
    resp = reddit_get(
        f"https://www.reddit.com/r/{subreddit}/wiki/{page}.json",
        params={"raw_json": 1}, timeout=timeout)
    if resp.status_code == 403:
        raise UpstreamError("Wiki is private or disabled", 403)
    if resp.status_code != 200:
        raise UpstreamError.from_status(resp.status_code, "Wiki page not found")
    d = resp.json()["data"]
    raw_html = html_lib.unescape(d.get("content_html", ""))
    raw_html = re.sub(r'<!--\s*SC_(?:OFF|ON)\s*-->', '', raw_html).strip()
    return {
        "content_html":  raw_html,
        "revision_date": d.get("revision_date"),
    }


@bp.route("/api/r/<subreddit>/wiki")
@bp.route("/api/r/<subreddit>/wiki/<path:page>")
@validate_params(subreddit=SUBREDDIT_RE)
@server_cache(CACHE_TTL_SUBREDDIT)
@api_errors
def get_wiki(subreddit, page='index'):
    return cached_json(fetch_wiki(subreddit, page), CACHE_TTL_SUBREDDIT)


def _multireddit_via_graphql(username, multiname, sort, t, after, title=None, raising=False):
    """The multireddit from the app's GraphQL API, or None when that fails (raising=True
    lets the failure through). A multireddit that doesn't exist raises its 404. The app
    doesn't name a multireddit, so without the REST title it's shown under its path name."""
    try:
        feed = fetch_gql_multireddit(username, multiname, sort, t, after)
    except UpstreamError:
        raise
    except Exception as e:
        if raising:
            raise
        log.warning("gql multireddit failed user=%s multi=%s: %s", username, multiname, e)
        return None
    hydrate_linked_posts(feed["posts"])
    return {**feed, "title": title or multiname}


@budgeted
def fetch_multireddit(username, multiname, sort, t='', after='', timeout=10):
    """A user multireddit's combined listing: {"posts", "after", "title"}."""
    params = {"limit": FEED_LIMIT, "raw_json": 1}
    add_time_param(params, sort, feed_time(sort, t))
    if after:
        params["after"] = after
    first = GqlFirst(lambda: _multireddit_via_graphql(username, multiname, sort, t, after, raising=True),
                     "multireddit")
    if first.ok:
        return first.value
    meta = reddit_get(
        f"https://www.reddit.com/api/multi/user/{username}/m/{multiname}.json",
        params={"raw_json": 1}, timeout=timeout)
    if is_waf_block(meta) and first.waf_fallback():
        feed = _multireddit_via_graphql(username, multiname, sort, t, after)
        if feed:
            return feed
    if meta.status_code != 200:
        raise UpstreamError.from_status(meta.status_code, "Multireddit not found")
    meta_data = meta.json().get("data", {})
    subs = [s["name"] for s in meta_data.get("subreddits", [])]
    display = meta_data.get("display_name") or meta_data.get("name") or multiname
    if not subs:
        return {"posts": [], "after": None, "title": display}
    # percent-encoded "+": a literal one makes oauth.reddit.com redirect to the HTML front page
    # (see fetch_feed)
    combined = "%2B".join(subs[:100])
    resp = reddit_get(
        f"https://www.reddit.com/r/{combined}/{sort}.json",
        params=params, timeout=timeout)
    if is_waf_block(resp) and first.waf_fallback():
        feed = _multireddit_via_graphql(username, multiname, sort, t, after, display)
        if feed:
            return feed
    if resp.status_code != 200:
        raise UpstreamError.from_status(resp.status_code)
    listing = resp.json()["data"]
    posts   = extract_posts(listing)
    hydrate_linked_posts(posts)
    return {"posts": posts, "after": listing.get("after"), "title": display}


@bp.route("/api/user/<username>/m/<multiname>")
@validate_params(username=USERNAME_RE, multiname=MULTINAME_RE)
@server_cache(CACHE_TTL_FEED)
@api_errors
def get_multireddit(username, multiname):
    sort = request.args.get("sort", "hot")
    if sort not in FEED_SORTS:
        sort = "hot"
    return cached_json(fetch_multireddit(username, multiname, sort, request.args.get("t", ""),
                                         request.args.get("after", "")), CACHE_TTL_FEED)
