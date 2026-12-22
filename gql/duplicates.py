"""Other posts of the same link, from the Reddit app's GraphQL search. Reddit's WAF blocks the
device tokens outright on REST's /duplicates, and the app has no operation for it, but its post
search takes `url:"..."`. Unlike REST this doesn't list crossposts of the post itself."""
import re
from urllib.parse import parse_qsl, urlencode, urlsplit
from gql.posts import fetch_gql_post
from gql.search import fetch_gql_search_posts, fetch_gql_search_posts_nsfw
from parsing.media_detection import YOUTUBE_RE

# Query parameters that say where a link was shared from, not what it points at.
_TRACKING_RE = re.compile(r'^(?:utm_\w+|at_\w+|fbclid|gclid|igsh|si|cid|smid|ref|ref_src)$', re.I)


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


def fetch_gql_duplicates(post_id, after="", timeout=15):
    """{"post" (raw REST-shaped dict of the original), "posts", "after"}. Raises UpstreamError
    (404) when Reddit has no such post."""
    post = fetch_gql_post(post_id, timeout)
    key = "" if post.get("is_self") else link_key(post.get("url"))
    if not key:
        return {"post": post, "posts": [], "after": None}
    quoted = key.replace('"', "%22")
    # SearchPosts finds more of them but never an over-18 post, so those use the other search.
    search = fetch_gql_search_posts_nsfw if post.get("over_18") else fetch_gql_search_posts
    found = search(f'url:"{quoted}"', "comments", "all", "", after, timeout)
    # The search matches words in a row, so a short address also finds every longer one.
    posts = [p for p in found["posts"] if p["id"] != post_id and link_key(p.get("url")) == key]
    return {"post": post, "posts": posts, "after": found["after"]}
