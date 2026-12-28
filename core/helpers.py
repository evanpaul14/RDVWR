"""Shared request helpers for the route modules: allowlist regexes, upstream errors,
param validation, the same-site gate, and batch post fetching.

Settings and allowed sort/time values live in core/config.py, caching in core/cache.py,
URL checks in core/urls.py."""
import re
import secrets
import logging
import time
import contextvars
from concurrent.futures import ThreadPoolExecutor
from functools import wraps
from urllib.parse import urlsplit
from curl_cffi.requests.exceptions import Timeout
from flask import Response, jsonify, request
from werkzeug.exceptions import HTTPException
from core.config import DEFAULT_SETTINGS, TIME_FILTERS
from parsing.media_detection import process_post
from reddit import client as reddit_client
from reddit.client import reddit_get


FEED_LIMIT           = 25
COMMENTS_LIMIT       = 200
STREAM_CHUNK_SIZE    = 65536


_RETRY_STATUSES = (500, 502, 503, 504)
_RETRY_WITHIN = 5   # seconds; after a slower failure the player has moved on or will ask again

# Validators let the browser cache partial (206) responses, so a replay or a seek back doesn't
# download the same range again.
MEDIA_HEADERS = ('Content-Length', 'Content-Range', 'ETag', 'Last-Modified')


def range_headers(request_headers):
    """The client's partial-download headers, to pass on to the media host."""
    return {h: request_headers[h] for h in ('Range', 'If-Range') if h in request_headers}


def open_media_stream(get, url, **kwargs):
    """`get(url, stream=True, ...)`, tried again once when it fails quickly (a dropped
    connection or a CDN hiccup), which a video player would otherwise show as a stall."""
    started = time.monotonic()
    try:
        upstream = get(url, stream=True, **kwargs)
        if upstream.status_code not in _RETRY_STATUSES or time.monotonic() - started > _RETRY_WITHIN:
            return upstream
        upstream.close()
    except Exception as e:
        if time.monotonic() - started > _RETRY_WITHIN:
            raise
        log.info("media fetch failed, retrying once: %s", e)
    return get(url, stream=True, **kwargs)


def stream_response(upstream, **kwargs):
    """A Flask Response relaying an open stream=True curl_cffi response, closing it once the
    body is sent or the client goes away. curl_cffi reads streams on a background thread, so
    an unclosed one keeps downloading the rest of the file into memory."""
    def body():
        try:
            yield from upstream.iter_content(chunk_size=STREAM_CHUNK_SIZE)
        finally:
            upstream.close()
    resp = Response(body(), **kwargs)
    resp.call_on_close(upstream.close)   # also when the client leaves before the first chunk
    return resp
REDGIFS_TOKEN_TTL    = 23 * 3600

log = logging.getLogger(__name__)


SUBREDDIT_RE = re.compile(r'^[A-Za-z0-9_]{1,50}(?:\+[A-Za-z0-9_]{1,50}){0,49}$')
USERNAME_RE  = re.compile(r'^[A-Za-z0-9_-]{1,50}$')
POST_ID_RE   = re.compile(r'^[A-Za-z0-9]{1,10}$')
# Comment permalinks can carry 13-character IDs; posts use the shorter limit.
COMMENT_ID_RE = re.compile(r'^[A-Za-z0-9]{1,13}$')
MULTINAME_RE = re.compile(r'^[A-Za-z0-9_]{1,50}$')


def feed_time(sort, t):
    """The time window for a subreddit-style feed: `t` when valid, else the default (today
    unless RDVWR_DEFAULT_SUB_TIME says otherwise), because Reddit reads a missing `t` on
    top/controversial as all time. "" for sorts without a time window."""
    if sort not in ("top", "controversial"):
        return ""
    return t if t in TIME_FILTERS else DEFAULT_SETTINGS["subTime"]


def add_time_param(params, sort, t, sorts_with_time=("top", "controversial")):
    """Reddit only honors the `t` (time-window) param for certain sorts (top/controversial
    by default; some endpoints only support it for "top")."""
    if sort in sorts_with_time and t in TIME_FILTERS:
        params["t"] = t


class UpstreamError(Exception):
    """Raised by the shared fetch_* helpers in routes/ when Reddit (or another upstream)
    answers with something other than the requested data. `state` optionally classifies
    the failure (e.g. a subreddit's "quarantined"/"private"), for callers that branch on it.
    The /api/* endpoints turn it into a JSON error via .response(); the server-rendered
    noscript pages show .message instead."""

    def __init__(self, message, status=502, state=None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.state = state

    def response(self):
        body = {"error": self.message}
        if self.state:
            body["state"] = self.state
        return jsonify(body), self.status

    @classmethod
    def from_status(cls, status_code, not_found="Not found"):
        """Generic error for a non-200 upstream response."""
        if status_code == 404:
            return cls(not_found, 404)
        return cls(f"Reddit returned {status_code}", status_code)


# "bot" at the end of a name, at its start, or next to a separator/digit (so not e.g. "Robotics").
_BOT_NAME_RE = re.compile(r'(?:^|[_\-\d])bot(?:[_\-\d]|$)|bot$', re.I)


def bot_fields(author, account_type=None):
    """A comment's bot flags. `is_app` (Reddit marks the account as an app, which only
    GraphQL says) labels it BOT. `is_bot` starts it collapsed: an app, AutoModerator, or a
    name that looks like a bot's, too much of a guess to label."""
    is_app = account_type == "APP"
    is_bot = is_app or author == "AutoModerator" or bool(_BOT_NAME_RE.search(author or ""))
    return {"is_bot": is_bot, "is_app": is_app}


def parallel(*fns):
    """Run each zero-arg callable in its own thread and return results in order."""
    # Each thread runs in a copy of this context so the request (and with it the local
    # Reddit login, see reddit_login.request_account_active) is visible inside fetches.
    with ThreadPoolExecutor(max_workers=len(fns)) as ex:
        futures = [ex.submit(contextvars.copy_context().run, fn) for fn in fns]
        return [f.result() for f in futures]


def is_waf_block(resp):
    """Reddit's "Blocked" page: a 403 (or 429) that isn't JSON, unlike a private subreddit's."""
    return resp.status_code in (403, 429) and "json" not in resp.headers.get("content-type", "")


def gql_first():
    """True when the app's GraphQL API answers before REST: any request not made as the
    logged-in account. The account's own requests stay on REST, which carries its vote,
    save and membership state."""
    provider = reddit_client.USER_TOKEN_PROVIDER
    return not (provider and provider())


class GqlFirst:
    """Runs a GraphQL fetch before REST when gql_first() says so. `ok` and `value` hold its
    answer; when it fails (or isn't run) the caller goes on to REST. run=False skips it, for
    a request GraphQL can't answer."""

    def __init__(self, fetch, what, run=True):
        self.tried, self.ok, self.value, self.error = run and gql_first(), False, None, None
        if not self.tried:
            return
        try:
            self.value, self.ok = fetch(), True
        except Exception as e:
            self.error = e
            log.info("gql %s failed, trying REST: %s", what, e)

    def waf_fallback(self):
        """For a WAF-blocked REST answer: True when the caller's GraphQL fallback should run
        (GraphQL wasn't asked yet). When it was and gave an UpstreamError (a missing
        subreddit, say), that error is raised, since it says more than the block page."""
        if not self.tried:
            return True
        if isinstance(self.error, UpstreamError):
            raise self.error
        return False


def _gql_posts_by_id(ids):
    from gql.posts import fetch_gql_posts_by_id   # imported here: gql_posts imports helpers
    return fetch_gql_posts_by_id(ids)


def fetch_posts_by_id(ids):
    """{post id: raw REST-shaped post dict} for these ids, {} when they can't be fetched.
    The app's GraphQL API answers first, except for the logged-in account's single-post
    lookups: Reddit's WAF blocks the device tokens outright on api/info.json and on by_id
    with more than one id, so only a single id ever goes to REST (by_id)."""
    if len(ids) != 1:
        try:
            return _gql_posts_by_id(ids)
        except Exception as e:
            log.warning("gql posts-by-id failed: %s", e)
            return {}
    first = GqlFirst(lambda: _gql_posts_by_id(ids), "posts-by-id")
    if first.ok:
        return first.value
    resp = reddit_get(f"https://www.reddit.com/by_id/t3_{ids[0]}.json",
                      params={'raw_json': 1}, timeout=8)
    if is_waf_block(resp) and not first.tried:
        try:
            return _gql_posts_by_id(ids)
        except Exception as e:
            log.warning("gql posts-by-id failed: %s", e)
            return {}
    if not resp.ok:
        return {}
    return {c['data']['id']: c['data'] for c in resp.json()['data']['children']}


def hydrate_linked_posts(posts):
    """Batch-fetch full data (title/media) for plain link-posts that point at another
    Reddit post, so they can be rendered with the same embed as real crossposts."""
    targets = [p for p in posts if p.get('linked_post')][:100]
    if not targets:
        return
    ids = [p['linked_post']['id'] for p in targets]
    try:
        by_id = fetch_posts_by_id(ids)
        for p in targets:
            raw = by_id.get(p['linked_post']['id'])
            if raw:
                try:
                    p['linked_post'] = process_post(raw)
                except Exception as e:
                    log.warning("linked-post process_post failed id=%s: %s", raw.get('id'), e)
    except Exception as e:
        log.warning("linked-post batch-fetch failed: %s", e)


def error_response(status=500, message="Upstream request failed"):
    """Call from inside an `except` block: logs the traceback server-side and returns
    an opaque JSON error, so exception text (upstream URLs, internals) never reaches clients."""
    log.exception("%s %s failed", request.method, request.path)
    return jsonify({"error": message}), status


def api_errors(f):
    """Route decorator for the JSON endpoints: an UpstreamError becomes its own JSON error,
    an upstream timeout a 504, and anything else an opaque, logged 500. Flask's own
    HTTP errors (abort(404) and the like) pass through. Put it below @server_cache, so
    error responses are made before the cache sees them, as when each view caught its own."""
    @wraps(f)
    def wrapper(*args, **kwargs):
        try:
            return f(*args, **kwargs)
        except UpstreamError as e:
            return e.response()
        except Timeout:
            return jsonify({"error": "Request timed out"}), 504
        except HTTPException:
            raise
        except Exception:
            return error_response(500)
    return wrapper


def validate_params(**patterns):
    """Route decorator: 400 if a path/view param doesn't match its allowlist regex."""
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            for key, pattern in patterns.items():
                if key in kwargs and not pattern.match(kwargs[key]):
                    return jsonify({"error": f"Invalid {key}"}), 400
            return f(*args, **kwargs)
        return wrapper
    return decorator
# --- Same-site gate for /api/* ----------------------------------------------------
# The frontend serves `<meta name="referrer" content="no-referrer">` (templates/index.html),
# so browser-issued requests never carry a Referer, and plain <img>/<video src>/top-level-
# navigation requests (media proxy, downloads) never carry Origin either — only JS fetch()
# calls do. Sec-Fetch-Site is sent by all modern browsers on every request type regardless
# of Referrer-Policy, so it's the primary signal; Origin/Referer are the fallback for the
# rare browser that omits it. A request with none of the three is either a very old browser
# or a non-browser client (curl, a script) — treated as disallowed either way.
SAME_SITE_VALUES = {'same-origin', 'same-site'}


def is_same_site_request():
    sec_fetch_site = request.headers.get('Sec-Fetch-Site')
    if sec_fetch_site is not None:
        return sec_fetch_site in SAME_SITE_VALUES
    # Double-submit cookie fallback: app.js echoes the rdvwr_csrf cookie back as a
    # header on every fetch() it makes (see static/app.js). Some browser privacy
    # hardening (Firefox's privacy.resistFingerprinting) strips Sec-Fetch-Site,
    # Origin, and Referer from every request, which would otherwise be
    # indistinguishable from a non-browser client here. A cross-site page can't read
    # this origin's cookie to forge the matching header, regardless of SameSite.
    csrf_cookie = request.cookies.get('rdvwr_csrf')
    csrf_header = request.headers.get('X-Rdvwr-Fetch')
    if csrf_cookie and csrf_header and secrets.compare_digest(csrf_cookie, csrf_header):
        return True
    # Hostname-only comparison for the Origin/Referer fallback: a reverse proxy in
    # front of Flask (e.g. nginx's `proxy_set_header Host $host;`) commonly strips
    # the port from the Host header it forwards, while a browser's Origin/Referer
    # always includes it — comparing full netlocs would then 403 every same-site
    # request on a non-default port. The port isn't part of what this check is
    # protecting against (a different origin's JS calling the API), so dropping it
    # from the comparison doesn't weaken it.
    host = urlsplit(f'//{request.host}').hostname
    origin = request.headers.get('Origin')
    if origin is not None:
        return urlsplit(origin).hostname == host
    referer = request.headers.get('Referer')
    if referer is not None:
        return urlsplit(referer).hostname == host
    return False
