"""Post comment trees and 'load more' children."""
from reddit.budget import budgeted
import re
import time
from curl_cffi.requests.exceptions import Timeout as RequestTimeout, ConnectionError as RequestConnectionError
from flask import Blueprint, jsonify, request
from parsing import drift
from parsing.media_detection import process_post, _parse_awards
from core.config import DISABLE_NSFW
from core.lang import lang_fields
from parsing.reddit_html import clean_reddit_html
from parsing.rtjson import body_markdown
from reddit.client import reddit_get
from reddit.archive import (fetch_archived_comment_tree, fetch_archived_post, fetch_archived_comment_bodies,
                            fetch_archived_original)
from gql.client import fetch_gql_comments, decode_cursor, CURSOR_PREFIX
from gql.posts import fetch_gql_post
from core.cache import fetch_cache, CACHE_TTL_FEED, cached_json, server_cache
from core.helpers import (api_errors, bot_fields, COMMENTS_LIMIT, SUBREDDIT_RE, POST_ID_RE, COMMENT_ID_RE,
    validate_params, hydrate_linked_posts, is_waf_block, parallel, GqlFirst, UpstreamError, log)
from core.config import COMMENT_SORTS
from routes.subreddit import _subreddit_error_state
from routes.avatars import _embed_comment_avatars

bp = Blueprint("comments", __name__)

# Comments loaded per "load more" click for a stub that isn't a GraphQL cursor: each is
# one GraphQL request, so the rest come back as another "load more".
MORECHILDREN_BATCH = 10


REST_COMMENT_FIELDS = ("id", "body", "author", "created_utc", "score")


def _parse_comment_fields(d):
    edited = d.get("edited")
    edited_utc = edited if isinstance(edited, (int, float)) and edited else None
    return {
        "id":                    d["id"],
        "author":                d.get("author", "[deleted]"),
        **bot_fields(d.get("author")),
        "body":                  body_markdown(d.get("body", "")),
        # Only for bodies without markdown (see process_post's selftext_html).
        "body_html":             clean_reddit_html(d.get("body_html")) if not d.get("body") else "",
        "score":                 d.get("score", 0),
        "score_hidden":          bool(d.get("score_hidden")),
        "likes":                 d.get("likes"),
        "created_utc":           d.get("created_utc", 0),
        "edited_utc":            edited_utc,
        "depth":                 d.get("depth", 0),
        "replies":               [],
        "distinguished":         d.get("distinguished"),
        "is_submitter":          d.get("is_submitter", False),
        "stickied":              d.get("stickied", False),
        "author_flair_text":     d.get("author_flair_text") or "",
        "author_flair_richtext": d.get("author_flair_richtext") or [],
        "author_flair_type":     d.get("author_flair_type", "text"),
        "author_flair_bg":       d.get("author_flair_background_color") or "",
        "author_flair_tc":       d.get("author_flair_text_color") or "dark",
        "awards":                _parse_awards(d.get("all_awardings")),
        **lang_fields(d.get("body", "")),
    }


def _parse_comment_tree(c, author_fullnames, source="rest_comment"):
    """A listing child (comment or "more" stub) with its replies, recursively.
    Records each author's fullname in `author_fullnames` for avatar lookup. `source`
    names where the tree came from, for parsing.drift."""
    d = c["data"]
    if c["kind"] == "more":
        return {
            "kind":     "more",
            "id":       d.get("id", ""),
            "children": d.get("children", [])[:100],
            "count":    d.get("count", 0),
            "depth":    d.get("depth", 0),
        }
    drift.note(source, d, REST_COMMENT_FIELDS)
    replies = []
    if d.get("replies") and isinstance(d["replies"], dict):
        replies = [_parse_comment_tree(r, author_fullnames, source) for r in d["replies"]["data"]["children"]]
    comment = _parse_comment_fields(d)
    author_fullnames.setdefault(comment["author"], d.get("author_fullname"))
    comment["replies"] = replies
    return comment


# Attempts at by_id before giving up: Reddit's WAF 403s it now and then, independently of
# which device token sent the request, so a retry on the pool's next device usually works.
BY_ID_ATTEMPTS = 4


def _by_id_post(post_id):
    """A post's raw data from by_id, or from the archive when Reddit has dropped it (deleted
    by its author, say); raises UpstreamError when neither has it."""
    try:
        return _restore_from_archive(_reddit_post(post_id))
    except UpstreamError as e:
        if e.status != 404:
            raise
        try:
            return fetch_archived_post(post_id)
        except UpstreamError:
            raise e from None


# "[ Removed by moderator ]", "[ Removed by Reddit ]": the title Reddit gives a removed post.
_REMOVED_TITLE_RE = re.compile(r"^\[ ?Removed by [^\]]+\]$", re.I)
# What a removal wipes besides the body: the archive's copy still has it. Score, comment
# count, lock state etc. stay as Reddit has them now.
_REMOVED_CONTENT_KEYS = ("title", "url", "url_overridden_by_dest", "domain", "is_self", "post_hint",
                         "is_video", "media", "secure_media", "media_embed", "secure_media_embed",
                         "preview", "is_gallery", "gallery_data", "media_metadata",
                         "crosspost_parent_list", "poll_data", "thumbnail")
_GONE_TEXT = ("[deleted]", "[removed]")


def _is_removed(raw):
    """True for a post a moderator (or Reddit) removed: it keeps its author, but its title,
    body and media are wiped."""
    return bool(_REMOVED_TITLE_RE.match(raw.get("title") or "")
                or (raw.get("selftext") or "").strip() == "[removed]"
                or raw.get("removed_by_category") not in (None, "", "deleted"))


def _restore_from_archive(raw):
    """Reddit keeps a post its author deleted as a stub (author and body "[deleted]"), and a
    removed post with its content wiped; take the author and original content from the
    archive when it has them."""
    deleted, removed = raw.get("author") == "[deleted]", _is_removed(raw)
    if not (deleted or removed):
        return raw
    try:
        archived = fetch_archived_post(raw.get("id", ""))
    except UpstreamError:
        return raw
    restored = {}
    if deleted and archived.get("author") not in (None, "", "[deleted]"):
        restored["author"] = archived["author"]
    if removed and not _REMOVED_TITLE_RE.match(archived.get("title") or ""):
        restored.update({k: archived[k] for k in _REMOVED_CONTENT_KEYS if k in archived})
    if restored:
        for key in ("selftext", "selftext_html"):
            if key in archived and archived[key] not in _GONE_TEXT:
                restored[key] = archived[key] or ""   # an empty body is the original: a title-only post
    if removed and restored:
        by_reddit = (raw.get("removed_by_category") in ("reddit", "anti_evil_ops", "content_takedown")
                     or (raw.get("title") or "").lower().startswith(("[ removed by reddit", "[removed by reddit")))
        restored["_removed_by"] = "Reddit" if by_reddit else "moderator"
    return {**raw, **restored, "_archived": True} if restored else raw


def _reddit_post(post_id):
    """A post's raw data (the app's GraphQL API first, then by_id); raises UpstreamError
    when Reddit won't give it."""
    first = GqlFirst(lambda: fetch_gql_post(post_id), "post")
    if first.ok:
        return first.value
    for attempt in range(BY_ID_ATTEMPTS):
        resp = reddit_get(f"https://www.reddit.com/by_id/t3_{post_id}.json", params={"raw_json": 1},
                          timeout=12)
        if resp.status_code == 200:
            break
        if resp.status_code not in (403, 429) and resp.status_code < 500:
            break
        log.warning("by_id %s returned %s (attempt %d/%d)", post_id, resp.status_code,
                    attempt + 1, BY_ID_ATTEMPTS)
        if attempt < BY_ID_ATTEMPTS - 1:
            time.sleep(0.3 * (attempt + 1))
    if is_waf_block(resp) and first.waf_fallback():
        try:   # Reddit blocks this IP's REST requests: the app's GraphQL API still answers
            return fetch_gql_post(post_id)
        except UpstreamError:
            raise
        except Exception as e:
            log.warning("gql post failed post=%s: %s", post_id, e)
    if resp.status_code != 200:
        raise UpstreamError.from_status(resp.status_code, "Post not found")
    posts = resp.json()["data"]["children"]
    if not posts:
        raise UpstreamError("Post not found", 404)
    return posts[0]["data"]


def _gql_comments(post_id, comment_id, sort):
    """(post_raw, comments, author_fullnames): the post from by_id and the tree from the
    app's GraphQL API, fetched together."""
    post_raw, (comments, author_fullnames) = parallel(
        lambda: _by_id_post(post_id),
        lambda: fetch_gql_comments(post_id, sort, comment_id=comment_id))
    return post_raw, comments, author_fullnames


BLOCKED_COMMENTS_MSG = "Reddit is blocking comment loading right now (403)"


class _NoCommentsFound(UpstreamError):
    """GraphQL and the archive both answered, with no comments for a post that counts some."""


def _blocked_comments_fallback(post_id, comment_id):
    """(post_raw, comments, author_fullnames) when Reddit's WAF blocks the comment endpoint
    and GraphQL failed too: the post from by_id, the tree from the Arctic Shift archive."""
    post_raw = _by_id_post(post_id)
    try:
        author_fullnames = {}
        comments = [_parse_comment_tree(c, author_fullnames, "archive_comment")
                    for c in fetch_archived_comment_tree(post_id, comment_id)]
    except Exception as e:
        log.warning("archived comment tree failed post=%s: %s", post_id, e)
        raise UpstreamError(BLOCKED_COMMENTS_MSG, 403) from e
    if not comments and not comment_id and post_raw.get("num_comments"):
        # Not "no comments" (the count says otherwise) and not a block either: every source
        # that answered had nothing, so the comments were likely removed.
        raise _NoCommentsFound("Reddit returned no comments", 502)
    return post_raw, comments, author_fullnames


def _listing_comments(subreddit, post_id, comment_id, sort, timeout):
    """(post_raw, comments, author_fullnames) from Reddit's comment-tree endpoint."""
    params = {"raw_json": 1, "limit": COMMENTS_LIMIT, "sort": sort}
    if comment_id:
        params["comment"] = comment_id
        params["context"] = 8
    # %2F before "comments": Reddit's WAF 403s the plain path for OAuth device tokens
    # (the same trick redlib uses); the encoded form reaches the same endpoint.
    resp = reddit_get(
        f"https://www.reddit.com/r/{subreddit}%2Fcomments/{post_id}.json",
        params=params, timeout=timeout)
    if resp.status_code == 403:
        state, _ = _subreddit_error_state(resp)
        if state == "quarantined":
            resp = reddit_get(
                f"https://www.reddit.com/r/{subreddit}/comments/{post_id}.json",
                quarantine=True, params=params, timeout=timeout)
    if resp.status_code == 403 and "json" not in resp.headers.get("content-type", ""):
        # Network-level WAF block (HTML page) on the comment-tree endpoints; posts and
        # listings still work, so take the post from by_id and the tree from the archive.
        return _blocked_comments_fallback(post_id, comment_id)
    if resp.status_code != 200:
        raise UpstreamError.from_status(resp.status_code, "Post not found")
    data  = resp.json()
    posts = data[0]["data"]["children"]
    if not posts:
        raise UpstreamError("Post not found", 404)
    author_fullnames = {}
    comments = [_parse_comment_tree(c, author_fullnames) for c in data[1]["data"]["children"]]
    return _restore_from_archive(posts[0]["data"]), comments, author_fullnames


def _comments_error_message(e):
    """What went wrong loading a post's comments, for the comments area (the post itself
    loaded, so a 404 there is about the comments, not the post)."""
    if isinstance(e, UpstreamError):
        if e.status == 404:
            return "Reddit couldn't find this post's comments (404)"
        return e.message
    if isinstance(e, RequestTimeout):
        return "Reddit took too long to send the comments"
    if isinstance(e, RequestConnectionError):
        return "Couldn't reach Reddit to load the comments"
    return f"Comments failed to load ({type(e).__name__})"


def _missing_comments(post_raw, comments, comment_id):
    """True when a source sent an empty tree for a post whose count says it has comments."""
    return not comments and not comment_id and bool(post_raw.get("num_comments"))


@fetch_cache(CACHE_TTL_FEED, skip=lambda r: r.get('comments_error'))
@budgeted
def fetch_comments(subreddit, post_id, comment_id=None, sort='confidence', timeout=12, with_avatars=False):
    """A post plus its comment tree: {"post", "comments", "avatar_prefetch"}. With
    `comment_id`, the tree is that comment's thread (plus a few parents of context)."""
    if sort not in COMMENT_SORTS:
        sort = 'confidence'
    comments_error = None
    try:
        try:
            post_raw, comments, author_fullnames = _gql_comments(post_id, comment_id, sort)
            if _missing_comments(post_raw, comments, comment_id):
                # GraphQL sometimes answers with an empty forest; try the other sources.
                raise UpstreamError("Reddit sent an empty comment tree", 502)
        except Exception as e:
            log.warning("gql comments failed post=%s: %s", post_id, e)
            # Reddit's WAF blocks the comment-tree endpoint for OAuth device tokens, so the
            # archive goes first and the listing is only the last resort.
            try:
                post_raw, comments, author_fullnames = _blocked_comments_fallback(post_id, comment_id)
            except Exception as archive_err:
                log.warning("archived comments failed post=%s: %s", post_id, archive_err)
                try:
                    post_raw, comments, author_fullnames = _listing_comments(
                        subreddit, post_id, comment_id, sort, timeout)
                except UpstreamError as listing_err:
                    if not isinstance(archive_err, _NoCommentsFound):
                        raise
                    # The listing is WAF-blocked for our tokens; the empty answers are what
                    # we know, so report those instead of the block.
                    log.warning("listing comments failed post=%s: %s", post_id, listing_err)
                    post_raw, comments, author_fullnames = _by_id_post(post_id), [], {}
    except Exception as e:
        # The post and its comments load independently: when the combined fetch fails,
        # still show the post (via by_id) and report the comments as failed.
        log.warning("comment fetch failed post=%s: %s", post_id, e)
        try:
            posts = [_by_id_post(post_id)]
        except Exception:
            posts = []
        if not posts:
            raise e if isinstance(e, UpstreamError) else UpstreamError("Post not found", 502) from None
        post_raw, comments, author_fullnames = posts[0], [], {}
        comments_error = _comments_error_message(e)
    if not comments_error and _missing_comments(post_raw, comments, comment_id):
        # Every source came back empty though Reddit counts comments: say so rather than
        # "No comments yet". (They may all have been removed, so this is no hard error.)
        n = post_raw["num_comments"]
        comments_error = (f"Reddit returned no comments, though it counts {n} on this post. "
                          "They may have been removed.")
    post     = process_post(post_raw)
    if post_raw.get("_archived"):
        post["archived"] = True   # recovered from the archive: Reddit no longer has it
    if post_raw.get("_removed_by"):
        post["removed_by"] = post_raw["_removed_by"]   # removed on Reddit, restored from the archive
    if DISABLE_NSFW and post.get("over_18"):
        raise UpstreamError("Post not found", 404)
    post["selftext"] = body_markdown(post_raw.get("selftext", ""))   # full text in post view
    post.update(lang_fields(f"{post.get('title', '')}\n{post['selftext']}"))
    try:
        hydrate_linked_posts([post])
    except Exception as e:
        log.warning("linked post hydration failed post=%s: %s", post_id, e)

    try:
        avatar_prefetch = _embed_comment_avatars(comments, author_fullnames) if with_avatars else {}
    except Exception as e:
        log.warning("comment avatars failed post=%s: %s", post_id, e)
        avatar_prefetch = {}
    result = {"post": post, "comments": comments, "avatar_prefetch": avatar_prefetch}
    if comments_error:
        result["comments_error"] = comments_error
    return result


@bp.route("/api/r/<subreddit>/comments/<post_id>")
@validate_params(subreddit=SUBREDDIT_RE, post_id=POST_ID_RE)
@server_cache(CACHE_TTL_FEED)
@api_errors
def get_comments(subreddit, post_id):
    comment_id = request.args.get('comment')
    sort = request.args.get('sort', 'confidence')
    with_avatars = request.args.get('avatars') == '1'
    data = fetch_comments(subreddit, post_id, comment_id, sort, with_avatars=with_avatars)
    # A post whose comments failed must not be cached, so a reload retries them.
    return cached_json(data, 0 if data.get("comments_error") else CACHE_TTL_FEED)


@budgeted
def fetch_morechildren(post_id, children, sort='confidence', timeout=12, with_avatars=False):
    """Expand a "load more comments" stub: `children` is its comma-separated comment ids.
    Returns {"comments", "avatar_prefetch"} with the loaded comments re-nested."""
    if sort not in COMMENT_SORTS:
        sort = "confidence"
    if not children:
        return {"comments": [], "avatar_prefetch": {}}
    if children.startswith(CURSOR_PREFIX):
        # a stub from the GraphQL fallback: its single child id is an encoded cursor
        try:
            roots, author_fullnames = fetch_gql_comments(post_id, sort, after=decode_cursor(children.split(",")[0]))
        except Exception as e:
            raise UpstreamError("Couldn't load these comments", 502) from e
        avatar_prefetch = _embed_comment_avatars(roots, author_fullnames) if with_avatars else {}
        return {"comments": roots, "avatar_prefetch": avatar_prefetch}
    return _morechildren_by_id(post_id, children, sort, with_avatars)


def _find_comment(comments, cid):
    for c in comments:
        if c.get("id") == cid and c.get("kind") != "more":
            return c
        found = _find_comment(c.get("replies") or [], cid)
        if found:
            return found
    return None


def _gql_comment_thread(post_id, cid, sort):
    """(comment with its replies, author_fullnames) from the app's GraphQL API, focused on
    that comment; None when GraphQL can't answer."""
    try:
        roots, author_fullnames = fetch_gql_comments(post_id, sort, comment_id=cid)
    except Exception as e:
        log.warning("gql comment thread failed post=%s comment=%s: %s", post_id, cid, e)
        return None
    comment = _find_comment(roots, cid)
    return (comment, author_fullnames) if comment else None


def _morechildren_by_id(post_id, children, sort, with_avatars):
    """fetch_morechildren's result for a stub listing plain comment ids (from the archive
    or the REST tree). Reddit's REST endpoints for this (/api/morechildren, comment
    permalinks) are WAF-blocked for device tokens, and a burst of those blocks pauses every
    upstream call, so they're never used: each comment comes from GraphQL, and the ones
    GraphQL can't load from the Arctic Shift archive. Only the first MORECHILDREN_BATCH ids
    are loaded; the rest come back as a trailing "more" stub."""
    ids = [i for i in children.split(",") if COMMENT_ID_RE.fullmatch(i)]
    batch, rest = ids[:MORECHILDREN_BATCH], ids[MORECHILDREN_BATCH:]
    results = parallel(*[lambda cid=cid: _gql_comment_thread(post_id, cid, sort) for cid in batch]) if batch else []
    author_fullnames = {}
    found = {}
    for cid, r in zip(batch, results):
        if r:
            found[cid] = r[0]
            for name, fullname in r[1].items():
                author_fullnames.setdefault(name, fullname)
    missing = [cid for cid in batch if cid not in found]
    if missing:
        try:
            archived = [_parse_comment_tree(c, author_fullnames, "archive_comment")
                        for c in fetch_archived_comment_tree(post_id)]
            for cid in missing:
                comment = _find_comment(archived, cid)
                if comment:
                    found[cid] = comment
        except Exception as e:
            log.warning("archived comments failed post=%s: %s", post_id, e)
    if batch and not found:
        raise UpstreamError("Couldn't load these comments", 502)
    roots = [found[cid] for cid in batch if cid in found]
    if rest:
        roots.append({"kind": "more", "id": rest[0], "children": rest,
                      "count": len(rest), "depth": 0})
    avatar_prefetch = _embed_comment_avatars(roots, author_fullnames) if with_avatars else {}
    return {"comments": roots, "avatar_prefetch": avatar_prefetch}


@bp.route("/api/r/<subreddit>/morechildren/<post_id>")
@validate_params(subreddit=SUBREDDIT_RE, post_id=POST_ID_RE)
@server_cache(CACHE_TTL_FEED)
@api_errors
def get_morechildren(subreddit, post_id):
    return cached_json(fetch_morechildren(post_id, request.args.get("children", ""),
                                          request.args.get("sort", "confidence"),
                                          with_avatars=request.args.get("avatars") == "1"),
                       CACHE_TTL_FEED)


# The archive's copy of a comment doesn't change, so restores are kept for an hour.
CACHE_TTL_RESTORED = 3600


@fetch_cache(CACHE_TTL_RESTORED)
def fetch_restored_comments(ids, timeout=15):
    """{id: {"author", "body", lang fields}} for comments whose author or text was deleted,
    from the archive (see fetch_archived_comment_bodies for what's left blank).
    `ids` is a comma-separated string (the cache key). Raises UpstreamError when the archive
    can't be reached."""
    wanted = [i for i in ids.split(",") if COMMENT_ID_RE.fullmatch(i)]
    try:
        found = fetch_archived_comment_bodies(wanted, timeout=timeout)
    except Exception as e:
        log.warning("archived comment restore failed ids=%s: %s", ids[:100], e)
        raise UpstreamError("Couldn't reach the archive", 502) from e
    return {cid: {**c, **bot_fields(c["author"]), **(lang_fields(c["body"]) if c["body"] else {})}
            for cid, c in found.items()}


_GONE_BODIES = ("", "[deleted]", "[removed]")


def restore_deleted(comments, restored):
    """A copy of a comment tree with each deleted author and text swapped for its `restored`
    version (flagged "restored" when anything changed); the cached tree is left alone."""
    out = []
    for c in comments:
        if c.get("kind") == "more":
            out.append(c)
            continue
        c = {**c, "replies": restore_deleted(c.get("replies") or [], restored)}
        r = restored.get(c["id"])
        if r and c.get("author") == "[deleted]" and r["author"] != "[deleted]":
            c.update(author=r["author"], restored=True, **bot_fields(r["author"]))
        if r and r["body"] and c.get("body", "") in _GONE_BODIES:
            c.update(r, author=c["author"], restored=True, body_html="",
                     is_bot=c.get("is_bot", False), is_app=c.get("is_app", False))
        out.append(c)
    return out


@bp.route("/api/archive/comments")
@api_errors
def get_restored_comments():
    """Original author and text of deleted comments: ?ids=a,b,c (up to 100)."""
    ids = ",".join(i for i in request.args.get("ids", "").split(",")[:100] if COMMENT_ID_RE.fullmatch(i))
    if not ids:
        return jsonify({"error": "No comment ids"}), 400
    return cached_json({"comments": fetch_restored_comments(ids)}, CACHE_TTL_RESTORED)


@fetch_cache(CACHE_TTL_RESTORED)
def fetch_original(kind, item_id, timeout=15):
    """The archive's first copy of an edited comment's or self post's text: {"body",
    "retrieved_utc"}, or None when it isn't archived. Raises UpstreamError when the archive
    can't be reached."""
    try:
        return fetch_archived_original(kind, item_id, timeout=timeout)
    except Exception as e:
        log.warning("archived original failed %s=%s: %s", kind, item_id, e)
        raise UpstreamError("Couldn't reach the archive", 502) from e


@bp.route("/api/archive/original/<kind>/<item_id>")
@api_errors
def get_original(kind, item_id):
    """Text of an edited comment or post as first archived, for the "view original" diff."""
    if kind not in ("comment", "post") or not (COMMENT_ID_RE if kind == "comment" else POST_ID_RE).fullmatch(item_id):
        return jsonify({"error": "Bad id"}), 400
    original = fetch_original(kind, item_id)
    if original is None:
        return jsonify({"error": "Not archived"}), 404
    return cached_json(original, CACHE_TTL_RESTORED)
