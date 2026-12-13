"""Comment trees from the Reddit Android app's GraphQL endpoint (gql-fed.reddit.com).

Reddit's WAF blocks every REST comment-tree endpoint for the OAuth device tokens, but the
app's own persisted GraphQL query still answers. The query hashes live in gql_hashes.json,
kept current from the latest APK by .github/workflows/update-gql-hash.yml; when Reddit
rejects ours we re-read that file from GitHub, so a rotation heals without a deploy; and if
GITHUB_DISPATCH_TOKEN is set, a failure also kicks that workflow off right away.
Results are converted to the same dicts routes/comments.py builds."""
import base64
from reddit.budget import budgeted, request as budget_request
import json
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from parsing import drift
from parsing.media_detection import clean_url
from core.lang import lang_fields
from reddit.client import _get_device, _record_ratelimit, fingerprint_blocked, is_fingerprint_block, SESSION
from reddit.waf import note_waf_block, waf_blocked_response, waf_cooling
from core.helpers import bot_fields, log

GQL_URL = "https://gql-fed.reddit.com/"
GQL_ACCEPT = "multipart/mixed;deferSpec=20220824, application/graphql-response+json, application/json"
HASHES_FILE = Path(__file__).parent / "gql_hashes.json"
HASHES_URL = "https://raw.githubusercontent.com/evanpaul14/RDVWR/main/gql/gql_hashes.json"
HASHES_REFRESH_MIN_INTERVAL = 600   # seconds between GitHub re-reads
WORKFLOW_DISPATCH_URL = ("https://api.github.com/repos/evanpaul14/RDVWR/actions/workflows/"
                         "update-gql-hash.yml/dispatches")
WORKFLOW_MIN_INTERVAL = 3600        # seconds between workflow runs we trigger
HASH_RE = re.compile(r"^[0-9a-f]{64}$")
CURSOR_PREFIX = "gql:"   # marks a "more" stub's child id as an encoded GraphQL cursor
GQL_CURSOR_RE = re.compile(r"^gql:[A-Za-z0-9_=-]{1,600}$")
TOP_LEVEL_COUNT = 100
MAX_DEPTH = 8


def _valid_hashes(d):
    return isinstance(d, dict) and all(isinstance(k, str) and isinstance(v, str) and HASH_RE.match(v)
                                       for k, v in d.items())


_hashes = json.loads(HASHES_FILE.read_text())
_last_refresh = 0.0
_last_dispatch = 0.0
failing = {}   # operation -> why Reddit refused it last time (dropped once it answers again)


def _refresh_hashes():
    """Re-read the hashes from GitHub (throttled). True when any of them changed."""
    global _hashes, _last_refresh
    if time.time() - _last_refresh < HASHES_REFRESH_MIN_INTERVAL:
        return False
    _last_refresh = time.time()
    try:
        fresh = budget_request(SESSION.get, HASHES_URL, timeout=10).json()
    except Exception as e:
        log.warning("gql hash refresh failed: %s", e)
        return False
    if not _valid_hashes(fresh) or all(_hashes.get(k) == v for k, v in fresh.items()):
        return False
    _hashes = {**_hashes, **fresh}
    log.info("gql hashes updated from GitHub")
    return True


def _dispatch_workflow():
    """Ask GitHub to run the hash-update workflow (throttled, needs GITHUB_DISPATCH_TOKEN: a
    fine-grained token with Actions read/write on the repo). Fire-and-forget."""
    global _last_dispatch
    token = os.environ.get("GITHUB_DISPATCH_TOKEN", "").strip()
    if not token or time.time() - _last_dispatch < WORKFLOW_MIN_INTERVAL:
        return
    _last_dispatch = time.time()

    def run():
        try:
            resp = SESSION.post(WORKFLOW_DISPATCH_URL, json={"ref": "main"}, timeout=10, headers={
                "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
            log.info("gql hash workflow dispatched: HTTP %s", resp.status_code)
        except Exception as e:
            log.warning("gql hash workflow dispatch failed: %s", e)
    threading.Thread(target=run, daemon=True).start()


def encode_cursor(cursor):
    """A GraphQL cursor as a URL/comma-safe stub child id."""
    return CURSOR_PREFIX + base64.urlsafe_b64encode(cursor.encode()).decode()


def decode_cursor(child):
    return base64.urlsafe_b64decode(child[len(CURSOR_PREFIX):].encode()).decode()


def _epoch(iso):
    try:
        return datetime.fromisoformat(iso).timestamp() if iso else None
    except ValueError:
        return None


# `![img](<media id>)`, optionally with a quoted title (`![img](<id> "caption")`).
_MEDIA_REF_RE = re.compile(r'!\[([^\]]*)\]\(([A-Za-z0-9]+)(\s+"[^"]*")?\)')


def _resolve_media(content):
    """Comment markdown with `![img](<media id>)` refs swapped for the asset's URL
    (the app sends them separately in richtextMedia, like REST's media_metadata). Videos
    have no plain URL, so they become reddit's video player link, which the frontend
    turns into an embed (render.js embedRedditCommentVideos)."""
    markdown = content.get("markdown") or ""
    media = content.get("richtextMedia") or []
    urls = {m.get("id"): m["url"] for m in media if m.get("url")}
    urls.update({m["id"]: f"https://www.reddit.com/link/_/video/{m['id']}/player"
                 for m in media if m.get("__typename") == "VideoAsset" and m.get("id")})
    if not urls:
        return markdown

    def swap(m):
        url = urls.get(m.group(2))
        if not url:
            return m.group(0)
        return url if "/video/" in url else f"![{m.group(1)}]({url}{m.group(3) or ''})"
    return _MEDIA_REF_RE.sub(swap, markdown)


def _flair_parts(flair):
    """REST-style richtext parts from authorFlair.richtext (a JSON string of emoji/text parts)."""
    try:
        parts = json.loads(flair.get("richtext") or "[]")
    except ValueError:
        return []
    return [{**p, "u": clean_url(p.get("u", ""))} if p.get("e") == "emoji" else p
            for p in parts if isinstance(p, dict)]


GQL_COMMENT_FIELDS = ("id", "createdAt", "content", "authorInfo")


def _comment(n, depth):
    author = n.get("authorInfo") or {}
    flair = n.get("authorFlair") or {}
    flair_parts = _flair_parts(flair)
    template = flair.get("template") or {}
    awards = []
    for a in sorted(n.get("awardings") or [], key=lambda a: -a.get("total", 0))[:5]:
        icon = clean_url(((a.get("award") or {}).get("static_icon_32") or {}).get("url", ""))
        if icon:
            awards.append({"name": a["award"].get("name", ""), "count": a.get("total", 1), "icon": icon})
    _body = _resolve_media(n.get("content") or {})
    vote = n.get("voteState")
    return {
        "id":                    n["id"].removeprefix("t1_"),
        "author":                author.get("name") or "[deleted]",
        **bot_fields(author.get("name"), author.get("accountType")),
        "body":                  _body,
        "body_html":             "",
        "score":                 n.get("score") or 0,
        "score_hidden":          bool(n.get("isScoreHidden")),
        "likes":                 True if vote == "UPVOTE" else False if vote == "DOWNVOTE" else None,
        "created_utc":           _epoch(n.get("createdAt")) or 0,
        "edited_utc":            _epoch(n.get("editedAt")),
        "depth":                 depth,
        "replies":               [],
        "distinguished":         (n.get("distinguishedAs") or "").lower() or None,
        "is_submitter":          bool(n.get("isOP")),
        "stickied":              bool(n.get("isStickied")),
        "author_flair_text":     flair.get("text") or "",
        "author_flair_richtext": flair_parts,
        "author_flair_type":     "richtext" if flair_parts else "text",
        "author_flair_bg":       template.get("backgroundColor") or "",
        "author_flair_tc":       (flair.get("textColor") or "dark").lower(),
        "awards":                awards,
        **lang_fields(_body),
    }


def _post(body, timeout):
    """POST a query; during a WAF cooldown answer with the block page without sending it."""
    if waf_cooling():
        return waf_blocked_response(GQL_URL)
    resp = None
    reauthed = False
    fingerprint_retries = 0
    for _ in range(5):
        device = _get_device()
        profile = device.impersonate
        # The app's Apollo client names the persisted query in headers too.
        headers = {**device.api_headers(),
                   "X-APOLLO-OPERATION-NAME": body["operationName"],
                   "X-APOLLO-OPERATION-ID": body["extensions"]["persistedQuery"]["sha256Hash"],
                   "Accept": GQL_ACCEPT}
        resp = budget_request(device.session.post, GQL_URL, headers=headers, json=body,
                                   impersonate=profile, timeout=timeout,
                                   http_version="v1")  # Reddit 403s this host over HTTP/2
        _record_ratelimit(device, resp, gql=True)
        if resp.status_code == 401 and not reauthed:
            reauthed = True
            device.expires_at = 0.0  # force this device to re-auth next use
            continue
        if is_fingerprint_block(resp):
            # Reddit refused this TLS fingerprint, not the IP: no cooldown, switch and retry (up to 3 times).
            fingerprint_blocked(profile)
            fingerprint_retries += 1
            if fingerprint_retries <= 3:
                continue
            return resp
        break
    if resp.status_code == 403:
        note_waf_block()
    return resp


def _json_body(resp):
    """The reply as a dict, also on a 400 (whose `errors` say which variable Reddit
    rejected); {} for a non-JSON reply such as a WAF block page."""
    try:
        data = resp.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _rejected_variable(data):
    """The variable Reddit refused (400 INVALID_INPUT), e.g. a new required one the app's
    query gained in a release; None for any other failure."""
    for e in data.get("errors") or []:
        path = e.get("path") or []
        if (e.get("extensions") or {}).get("code") == "INVALID_INPUT" and path[:1] == ["variable"]:
            return ".".join(map(str, path[1:])) or "?"
    return None


def _error_text(data):
    message = (data.get("errors") or [{}])[0].get("message")
    bad_var = _rejected_variable(data)
    return f"{message} (variable {bad_var})" if bad_var else message


def _give_up(operation, resp, data, attempt):
    """After a refused query: remember it for /healthz and scripts/check_gql.py, and heal a
    rotated hash from GitHub. True when the caller should raise, False to retry with the
    refreshed hashes. A WAF 403 or a rejected variable isn't a stale hash, so neither
    refreshes nor dispatches the hash workflow (new hashes can't fix them)."""
    bad_var = _rejected_variable(data)
    if resp.status_code != 403:
        failing[operation] = (f"Reddit rejects variable {bad_var}: the app's query changed, "
                              "update the variables we send" if bad_var
                              else f"HTTP {resp.status_code}: {_error_text(data)}")
    if resp.status_code == 403 or bad_var:
        return True
    if attempt == 1 or not _refresh_hashes():
        _dispatch_workflow()
        return True
    return False


@budgeted
def gql_query(operation, variables, timeout=15):
    """The response body of a persisted query, healing a rotated hash like fetch_gql_comments
    does. Raises RuntimeError when Reddit still rejects it; a body that has `errors` but also
    carries data for a missing target (NOT_FOUND) is returned so the caller can classify it."""
    for attempt in range(2):
        body = {"operationName": operation, "variables": variables,
                "extensions": {"persistedQuery": {"version": 1, "sha256Hash": _hashes[operation]}}}
        resp = _post(body, timeout)
        data = _json_body(resp)
        errors = data.get("errors") or []
        if "data" in data and (not errors or all((e.get("extensions") or {}).get("code") == "NOT_FOUND"
                                                 for e in errors)):
            failing.pop(operation, None)
            return data
        log.warning("gql %s failed status=%s errors=%s", operation, resp.status_code, _error_text(data))
        if _give_up(operation, resp, data, attempt):
            raise RuntimeError(f"GraphQL {operation} failed")


@budgeted
def fetch_gql_comments(post_id, sort="confidence", after=None, comment_id=None, timeout=15):
    """(roots, author_fullnames): a post's comment tree, nested like fetch_comments builds it.
    "more" stubs carry one encoded cursor in `children`; pass the decoded cursor back as
    `after` to load it. `comment_id` narrows to that comment's thread."""
    variables = {"id": f"t3_{post_id}", "sortType": sort.upper(), "count": TOP_LEVEL_COUNT,
                 "maxDepth": MAX_DEPTH, "includePremiumAvatarTreatment": False,
                 "includeConsistencyToken": False, "commentAnnotationTypes": []}
    if after:
        variables["after"] = after
    if comment_id:
        variables["focusedCommentContext"] = {"commentId": f"t1_{comment_id}", "isFocusedThreadOnly": True}
    for attempt in range(2):
        body = {"operationName": "PostComments", "variables": variables,
                "extensions": {"persistedQuery": {"version": 1, "sha256Hash": _hashes["PostComments"]}}}
        resp = _post(body, timeout)
        data = _json_body(resp)
        if not data.get("errors") and (data.get("data") or {}).get("postInfoById"):
            failing.pop("PostComments", None)
            break
        log.warning("gql comments failed post=%s status=%s errors=%s",
                    post_id, resp.status_code, _error_text(data))
        if _give_up("PostComments", resp, data, attempt):
            raise RuntimeError("GraphQL comment fetch failed")

    by_id, roots, author_fullnames = {}, [], {}
    deleted = None   # (placeholder, its siblings) for the last DeletedComment seen
    for entry in data["data"]["postInfoById"]["commentForest"]["trees"]:
        node, more = entry.get("node"), entry.get("more")
        parent_id = (entry.get("parentId") or "").removeprefix("t1_")
        if deleted and parent_id and parent_id not in by_id and entry.get("depth", 0) == deleted[0]["depth"] + 1:
            # A DeletedComment comes without an id; its replies (which follow it) name it
            # as their parent. Keep it as a [deleted] comment so they nest under it instead
            # of landing among the top-level comments. One with no replies is left out.
            placeholder, placeholder_siblings = deleted
            placeholder["id"] = parent_id
            by_id[parent_id] = placeholder
            placeholder_siblings.append(placeholder)
        deleted = None
        parent = by_id.get(parent_id)
        siblings = parent["replies"] if parent else roots
        if node and node.get("__typename") == "DeletedComment":
            deleted = ({**_comment({"id": "", "createdAt": node.get("createdAt")}, entry.get("depth", 0)),
                        "body": "[removed]" if node.get("removedByCategory") else "[deleted]"}, siblings)
        elif node and node.get("__typename") == "Comment":
            drift.note("gql_comment", node, GQL_COMMENT_FIELDS)
            c = _comment(node, entry.get("depth", 0))
            author_fullnames.setdefault(c["author"], (node.get("authorInfo") or {}).get("id"))
            by_id[c["id"]] = c
            siblings.append(c)
        elif more and more.get("cursor"):
            siblings.append({"kind": "more", "id": entry.get("parentId") or "top",
                             "children": [encode_cursor(more["cursor"])],
                             "count": more.get("count", 0), "depth": entry.get("depth", 0)})
    return roots, author_fullnames


@budgeted
def fetch_gql_user_about(username, timeout=10):
    """A user's profile as the dict routes/users.fetch_user_about builds, or None when
    Reddit has no such user. The app's profile query has no moderator / verified / award-karma
    fields, so those come back False / 0."""
    variables = {"name": username, "includePremiumAvatarTreatment": False}
    for attempt in range(2):
        body = {"operationName": "UserProfile", "variables": variables,
                "extensions": {"persistedQuery": {"version": 1, "sha256Hash": _hashes["UserProfile"]}}}
        resp = _post(body, timeout)
        data = _json_body(resp)
        if not data.get("errors") and "data" in data:
            failing.pop("UserProfile", None)
            break
        log.warning("gql user about failed user=%s status=%s errors=%s",
                    username, resp.status_code, _error_text(data))
        if _give_up("UserProfile", resp, data, attempt):
            raise RuntimeError("GraphQL user fetch failed")
    user = data["data"].get("redditorInfoByName")
    if not user:
        return None
    karma = user.get("karma") or {}
    profile = user.get("profile") or {}
    styles = profile.get("styles") or {}
    icon = ((styles.get("legacyIcon") or {}).get("url") or styles.get("icon")
            or (user.get("snoovatarIcon") or {}).get("url") or "")
    post, comment = int(karma.get("fromPosts") or 0), int(karma.get("fromComments") or 0)
    return {
        "name":                user["name"],
        "icon":                clean_url(icon),
        "description":         profile.get("publicDescriptionText") or "",
        "karma_post":          post,
        "karma_comment":       comment,
        "karma_award":         0,
        "karma_total":         int(karma.get("total") or post + comment),
        "created_utc":         _epoch(profile.get("createdAt")) or 0,
        "is_premium":          bool(user.get("isGilded")),
        "is_mod":              False,
        "is_employee":         bool(user.get("isEmployee")),
        "verified":            False,
        "has_verified_email":  False,
    }
