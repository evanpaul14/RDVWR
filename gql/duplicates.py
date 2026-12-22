"""Other posts of the same link, from the Reddit app's GraphQL search. Reddit's WAF blocks the
device tokens outright on REST's /duplicates, and the app has no operation for it, but its post
search takes `url:"..."`, which finds crossposts as well."""
import json
import re
from urllib.parse import parse_qsl, urlencode, urlsplit
from core.config import DISABLE_NSFW
from core.helpers import UpstreamError, log, parallel
from gql.posts import fetch_gql_post
from gql.search import fetch_gql_search_posts, fetch_gql_search_posts_nsfw
from parsing.media_detection import YOUTUBE_RE

# Query parameters that say where a link was shared from, not what it points at.
_TRACKING_RE = re.compile(r'^(?:utm_\w+|at_\w+|fbclid|gclid|igsh|si|cid|smid|ref|ref_src)$', re.I)


# SearchPosts returns every post but the over-18 ones. DynamicSearch has those, but leaves some
# out, different ones in each sort, so its sorts are merged.
_MAIN = "main"
_OVER_18_SORTS = ("comments", "relevance", "top")


def link_key(url):
    """What makes two links the same: the video id for YouTube, else the address without its
    scheme, www/m prefix, trailing slash, fragment and tracking parameters. "" if not a link."""
    youtube = YOUTUBE_RE.search(url or "")
    if youtube:
        return youtube.group(1)
    try:
        parts = urlsplit(url or "")
        host = re.sub(r'^(?:www|m)\.', '', parts.hostname or "")
    except ValueError:
        return ""
    if not host:
        return ""
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                       if not _TRACKING_RE.match(k)])
    return host + parts.path.rstrip("/") + (f"?{query}" if query else "")


def _cursors(after):
    """The searches still to page, {name: cursor}, from the cursor the last page gave."""
    if not after:
        return dict.fromkeys((_MAIN,) if DISABLE_NSFW else (_MAIN, *_OVER_18_SORTS), "")
    try:
        cursors = json.loads(after)
        if cursors and all(k in (_MAIN, *_OVER_18_SORTS) and isinstance(v, str) for k, v in cursors.items()):
            return cursors
    except (ValueError, AttributeError):
        pass
    raise UpstreamError("Invalid page cursor", 400)


def fetch_gql_duplicates(post_id, after="", timeout=15):
    """{"post" (raw REST-shaped dict of the original), "posts" (most commented first), "after"}.
    A later page can repeat a post of an earlier one (the page drops those). Raises
    UpstreamError (404) when Reddit has no such post."""
    cursors = _cursors(after)
    post = fetch_gql_post(post_id, timeout)
    key = "" if post.get("is_self") else link_key(post.get("url"))
    if not key:
        return {"post": post, "posts": [], "after": None}
    query = 'url:"{}"'.format(key.replace('"', "%22"))

    def search(name, cursor):
        try:
            if name == _MAIN:
                return fetch_gql_search_posts(query, "comments", "all", "", cursor, timeout)
            return fetch_gql_search_posts_nsfw(f"{query} nsfw:yes", name, "all", "", cursor, timeout)
        except Exception as e:
            log.warning("gql duplicates search failed id=%s search=%s: %s", post_id, name, e)
            return None
    found = dict(zip(cursors, parallel(*[lambda n=n, c=c: search(n, c) for n, c in cursors.items()])))
    if not any(found.values()):
        raise RuntimeError("every duplicates search failed")
    # The search matches words in a row, so a short address also finds every longer one.
    posts = {p["id"]: p for page in found.values() if page for p in page["posts"]
             if p["id"] != post_id and link_key(p.get("url")) == key}
    more = {name: page["after"] for name, page in found.items() if page and page["after"]}
    return {"post": post, "posts": sorted(posts.values(), key=lambda p: -(p.get("num_comments") or 0)),
            "after": json.dumps(more, separators=(",", ":")) if more else None}
