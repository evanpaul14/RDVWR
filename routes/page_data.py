"""Server-side data for the HTML page routes in routes/pages.py.

Every page is templates/index.html, and the data fetched for it does two jobs:

- JS hydration: the `initial_*` keys are injected as window.__INITIAL_*__ so the JS app
  can draw the first view without a second round trip. feed.js, postview.js and
  profile.js each check a few `_`-prefixed keys before trusting that data, so those
  keys must keep matching what the JS expects.
- The no-JS fallback: `ns_view` names the templates/noscript/<ns_view>.html partial
  rendered inside <noscript>, and `page` holds that view's data.

Each build_* function returns that template context as a dict (see _page), or
{"redirect": url} when the page should send the browser elsewhere instead.
"""
from reddit.budget import budget
from urllib.parse import urlencode, urlsplit
from flask import request
from core.base_path import BASE_PATH
from core.urls import safe_next
from core.config import DISABLE_NSFW, NSFW_ONLY_SEARCH, TIME_FILTERS
from core.helpers import UpstreamError, parallel, log
from core.ns_prefs import get_pref
from routes.home import fetch_frontpage, fetch_personalized_home, fetch_subscriptions
from routes.subreddit import (fetch_feed, fetch_about, fetch_rules, fetch_widgets,
                              fetch_duplicates, fetch_wiki, fetch_multireddit)
from routes.comments import fetch_comments, fetch_morechildren, fetch_restored_comments, restore_deleted, fetch_original
from core.textdiff import word_diff, similarity, REWRITE_SIMILARITY
from routes.users import fetch_user_about, fetch_user_overview, fetch_user_posts, fetch_user_comments, fetch_user_trophies
from routes.search import fetch_search_posts, fetch_search_communities, fetch_search_users
from routes.live import fetch_live_thread
from routes.account import fetch_full_texts
from reddit import login as reddit_login
from parsing.reddit_html import sanitize_reddit_html

SSR_TIMEOUT = 6   # shorter than the /api/* endpoints' — a page shouldn't hang on Reddit

FEED_SORT_ORDER = ('best', 'hot', 'new', 'top', 'rising', 'controversial')
TIMED_SORTS     = ('top', 'controversial')
# Pseudo-subreddits with no about/rules/wiki of their own.
LISTING_SUBS    = ('popular', 'all')

PROFILE_TABS  = ('overview', 'posts', 'comments')
PROFILE_SORTS = {'overview': ('hot', 'new', 'top'), 'posts': ('hot', 'new', 'top'), 'comments': ('new', 'top')}
SEARCH_TYPES  = ('posts', 'communities', 'users')


def page_url(path, **params):
    """A same-site URL with the given query params; falsy params are left out."""
    qs = {k: v for k, v in params.items() if v}
    return path + ('?' + urlencode(qs) if qs else '')


def _attempt(fetch, *args, **kwargs):
    """Call one of the shared fetch_* helpers. Returns (data, None) on success or
    (None, UpstreamError) on failure, so a page can still render its error state."""
    try:
        with budget(SSR_TIMEOUT):
            return fetch(*args, timeout=SSR_TIMEOUT, **kwargs), None
    except UpstreamError as e:
        return None, e
    except Exception as e:
        log.warning("page fetch %s%r failed: %s", fetch.__name__, args, e)
        return None, UpstreamError("Couldn't reach Reddit — try again in a moment")


def _page(view, title, page, **hydration):
    return {"ns_view": view, "page_title": f"{title} — RDVWR" if title else "RDVWR",
            "page": page, **hydration}


def _listing(kind, data, **params):
    if data is None:
        return {}
    return {"initial_listing": {"kind": kind, "params": params, "data": data,
                                "account": reddit_login.username() if reddit_login.request_account_active() else None}}


def listing_time(sort, t):
    return (t or 'all') if sort in TIMED_SORTS else ''


def _feed_nav(base, sort, t, next_after, **extra):
    """Sort bar, time filter and next-page link for a paginated post listing at base/<sort>."""
    timed = sort in TIMED_SORTS
    return {
        "base": base, "sorts": FEED_SORT_ORDER, "sort": sort, "time": t if timed else None,
        "params": {k: v for k, v in extra.items() if v and k != 'distance'},
        "next_url": page_url(f"{base}/{sort}", t=t if timed else '', after=next_after, **extra)
                    if next_after else None,
    }


def clean_time(t, default):
    return t if t in TIME_FILTERS else default


# ── Feeds ─────────────────────────────────────────────────────────────────────

def build_home(sort, t, after, cookie=None, distance=4):
    """The home feed: personalized when `cookie` (the Reddit login) is given and works,
    else Reddit's logged-out front page — what the JS app's home shows without a session."""
    feed, err = _attempt(fetch_personalized_home, cookie, sort, t, after, distance=distance) if cookie else (None, None)
    if feed is None:
        # The time as /api/home passes it ('' for untimed sorts), so both share cache entries.
        feed, err = _attempt(fetch_frontpage, sort, listing_time(sort, t), after)
    return _page("home", "Home", {
        "nav": _feed_nav("/home", sort, t, feed and feed["after"], distance=min(distance + 4, 500) if cookie else ''),
        "posts": feed["posts"] if feed else [], "error": err,
    }, **_listing('home', feed, sort=sort, time=listing_time(sort, t), after=after or '',
                  mode='login' if cookie else None, distance=distance))


def build_subscribed(sort, t, after, base='/subscribed'):
    """The logged-in account's own front page (its joined subreddits), see routes/home.py."""
    subs, sub_err = _attempt(fetch_subscriptions)
    if sub_err is None and not subs:
        return build_message("Subscribed", "You haven't joined any subreddits yet.", "/", "Go home")
    feed, err = _attempt(fetch_frontpage, sort, t, after)
    return _page("home", "Home" if base == '/home' else "Subscribed", {
        "nav": _feed_nav(base, sort, t, feed and feed["after"]),
        "posts": feed["posts"] if feed else [], "error": err or sub_err,
    })


def build_account(tab, after):
    """The logged-in account's own profile: its posts or comments, with edit/delete controls
    (routes/account.py) and the profile-picture and sign-out forms."""
    name = reddit_login.username()
    tab = tab if tab in ('posts', 'comments') else 'posts'
    about, _ = _attempt(fetch_user_about, name)
    data, err = _attempt(fetch_user_posts if tab == 'posts' else fetch_user_comments, name, 'new', '', after)
    items = data[tab] if data else []
    full = {}   # listings cut post text short; the edit boxes need all of it
    if tab == 'posts' and items:
        full, _ = _attempt(fetch_full_texts, [f"t3_{p['id']}" for p in items if p.get('is_self')])
    return _page("account", "Your profile", {
        "username": name, "about": about, "tab": tab, "error": err, "full_texts": full or {},
        "tab_links": [(t, page_url("/account", tab=t if t != 'posts' else '')) for t in ('posts', 'comments')],
        "items": items,
        "next_url": page_url("/account", tab=tab if tab != 'posts' else '', after=data["after"]) if data and data["after"] else None,
    })


def build_subreddit(sub, sort, t, after, quarantine_opt_in=False):
    key = sub.lower()
    single = '+' not in sub
    real_sub = single and key not in LISTING_SUBS

    def optional(fetch, default):
        return (lambda: fetch(sub, timeout=SSR_TIMEOUT)) if real_sub else (lambda: default)

    region = get_pref('popular_region') if key == 'popular' else ''
    (feed, err), (about, _), rules, widgets = parallel(
        lambda: _attempt(fetch_feed, sub, sort, t, after, quarantine_opt_in, region),
        lambda: _attempt(fetch_about, sub) if single else (None, None),
        optional(fetch_rules, []), optional(fetch_widgets, []))

    if err and err.state == 'not_found':
        # Same as the JS app: an unknown subreddit name becomes a community search.
        return {"redirect": page_url("/search", q=sub, stype="communities")}

    hydration = {}
    if about is not None:
        about["_sub"] = key
        hydration["initial_about"] = about
    if feed is not None:
        hydration["initial_data"] = {**feed, "_sub": key, "_sort": sort, "_time": t, "_region": region}

    opt_in = 1 if quarantine_opt_in else ''
    return _page("subreddit", f"r/{sub}", {
        "sub": sub, "about": about, "rules": rules, "widgets": widgets,
        "nav": _feed_nav(f"/r/{sub}", sort, t, feed and feed["after"], quarantine_opt_in=opt_in),
        "posts": feed["posts"] if feed else [], "error": err,
        "continue_url": page_url(f"/r/{sub}/{sort}", t=t if sort in TIMED_SORTS else '', quarantine_opt_in=1)
                        if err and err.state == 'quarantined' else None,
        "show_wiki": real_sub and (about or {}).get("has_wiki") is not False,
        "rss_url": page_url(f"/r/{sub}/{sort}.rss", t=t if sort in TIMED_SORTS else '', quarantine_opt_in=opt_in),
    }, scope_sub=sub if real_sub else None, **hydration)


def build_multi(username, multiname, sort, t, after):
    feed, err = _attempt(fetch_multireddit, username, multiname, sort, t, after)
    title = feed["title"] if feed else multiname
    return _page("multi", title, {
        "username": username, "title": title,
        "nav": _feed_nav(f"/user/{username}/m/{multiname}", sort, t, feed and feed["after"]),
        "posts": feed["posts"] if feed else [], "error": err,
    }, **_listing('multi', feed, username=username.lower(), multiname=multiname.lower(),
                  sort=sort, time=listing_time(sort, t), after=after or ''))


def build_duplicates(sub, post_id, after):
    data, err = _attempt(fetch_duplicates, sub, post_id, after)
    post = data and data["post"]
    return _page("duplicates", f"Duplicates: {post['title']}" if post else "Duplicates", {
        "sub": sub, "post_id": post_id, "post": post, "error": err,
        "posts": data["posts"] if data else [],
        "next_url": page_url(f"/r/{sub}/duplicates/{post_id}", after=data["after"])
                    if data and data["after"] else None,
    })


def build_wiki(sub, page):
    data, err = _attempt(fetch_wiki, sub, page)
    return _page("wiki", f"{page} — {sub} wiki", {
        "sub": sub, "page": page, "error": err,
        "html": sanitize_reddit_html(data["content_html"]) if data else '',
        "revision_date": data.get("revision_date") if data else None,
    }, scope_sub=sub)


# ── Post + comments ───────────────────────────────────────────────────────────

def _find_comment(comments, comment_id):
    for c in comments:
        if c.get("id") == comment_id:
            return c
        found = _find_comment(c.get("replies") or [], comment_id)
        if found:
            return found
    return None


def _post_back_url(sub, post_id):
    """The no-JS post page's "back" link (the JS app uses history.back()): the same-site
    page that linked here, else the post's subreddit. Skips a Referer that is this post
    itself (a comment sort or vote reloads it) or the settings page."""
    fallback = f"/r/{sub}"
    ref = urlsplit(request.referrer or '')
    if ref.netloc != request.host:
        return fallback
    path = ref.path
    if BASE_PATH:
        if path != BASE_PATH and not path.startswith(BASE_PATH + '/'):
            return fallback
        path = path[len(BASE_PATH):] or '/'
    lower = path.lower()
    if lower.startswith(f"/r/{sub.lower()}/comments/{post_id.lower()}") or lower.startswith('/settings'):
        return fallback
    return safe_next(path + (f"?{ref.query}" if ref.query else ''))


def build_post(sub, post_id, comment_id='', sort='confidence', show_context=False, more_ids='', restore=False,
               original=False):
    """A post and its comments. Mirrors the JS post view's thread modes:
    - comment_id: just that comment's thread (show_context adds its parent comments);
    - more_ids: the comments behind a "load more comments" stub (the JS app splices
      these into the page; without JS they get a page of their own).
    - restore (with comment_id): that comment, if deleted, swapped for its Arctic Shift
      archive copy (the JS app's "restore" button fills it in place; without JS each
      deleted comment's link opens its own thread page restored).
    - original: the edit diff for the comment (with comment_id) or self post, against the
      archive's first copy (the JS app's "view original" button; see _original_view)."""
    with_avatars = get_pref('show_avatars') and get_pref('layout') != 'minimal'
    if more_ids:
        (data, err), (more, more_err) = parallel(
            lambda: _attempt(fetch_comments, sub, post_id, sort=sort, with_avatars=with_avatars),
            lambda: _attempt(fetch_morechildren, post_id, more_ids, sort, with_avatars=with_avatars))
        err = err or more_err
    else:
        data, err = _attempt(fetch_comments, sub, post_id, comment_id or None, sort=sort, with_avatars=with_avatars)
    if err:
        return _page("post", "Post", {"error": err, "sub": sub})

    post = data["post"]
    comments = data["comments"]
    thread_link = None
    base = f"/r/{sub}/comments/{post_id}"
    if more_ids:
        comments = more["comments"]
        thread_link = page_url(base, sort=sort)
    elif comment_id:
        is_top_level = any(c.get("id") == comment_id for c in comments)
        if show_context or is_top_level:
            thread_link = page_url(base, sort=sort)
        else:
            thread_link = page_url(f"{base}/_/{comment_id}", sort=sort, context=1)
            target = _find_comment(comments, comment_id)
            comments = [target] if target else comments

    restore = restore and bool(comment_id)
    restore_error = None
    if restore:
        restored, restore_error = _attempt(fetch_restored_comments, comment_id)
        comments = restore_deleted(comments, {k: v for k, v in (restored or {}).items() if k == comment_id})

    original_view = None
    if original:
        target = _find_comment(comments, comment_id) if comment_id else post
        if target and target.get("edited_utc") and not (target is post and post.get("archived")):
            current = target.get("body", "") if comment_id else target.get("selftext", "")
            original_view = _original_view("comment" if comment_id else "post",
                                           comment_id or post_id, current)

    thread_path = f"{base}/_/{comment_id}" if comment_id else base
    hydration = {}
    if sort == 'confidence' and not restore and not original_view:
        hydration["initial_post"] = {**data, "_sub": sub.lower(), "_post_id": post_id,
                                     "_comment_id": comment_id or ''}
    return _page("post", post["title"], {
        "post": post, "comments": comments, "comment_sort": sort, "thread_link": thread_link,
        "back_url": _post_back_url(sub, post_id),
        "comments_error": data.get("comments_error"),
        "comment_id": comment_id or '',
        "restore_id": comment_id if restore else '', "restore_error": restore_error,
        "original": original_view,
        "sort_links": {s: page_url(thread_path, sort=s, context=1 if show_context else '', more=more_ids)
                       for s in ('confidence', 'top', 'new', 'controversial', 'old', 'qa')},
    }, scope_sub=sub, **hydration)


def _original_view(kind, item_id, current):
    """The no-JS "view original" panel: {"id", "status", …} where status is "diff" (with
    "diff" segments), "rewritten" (shown as the original whole), "same" (the archive only
    has the edited text), "missing" (not archived) or "error". The first three also carry
    "original" and "retrieved_utc"."""
    view = {"kind": kind, "id": item_id}
    found, err = _attempt(fetch_original, kind, item_id)
    if err:
        return {**view, "status": "error"}
    if not found:
        return {**view, "status": "missing"}
    view.update(retrieved_utc=found["retrieved_utc"], original=found["body"])
    if found["body"].strip() == current.strip():
        return {**view, "status": "same"}
    diff = word_diff(found["body"], current)
    if similarity(diff) < REWRITE_SIMILARITY:
        return {**view, "status": "rewritten"}
    return {**view, "status": "diff", "diff": diff}


# ── Users ─────────────────────────────────────────────────────────────────────

def build_profile(username, tab='overview', sort='new', t='all', after='', archive=False, show_about=False):
    """A user profile. Tabs/sorts mirror the JS profile view (profile.js), which keeps
    them in page state instead of the URL — here they're query params."""
    if tab not in PROFILE_TABS:
        tab = 'overview'
    if sort not in PROFILE_SORTS[tab]:
        sort = 'new'
    t = t if sort == 'top' else ''

    def listing():
        if tab == 'posts':
            return _attempt(fetch_user_posts, username, sort, t, after)
        if tab == 'comments':
            return _attempt(fetch_user_comments, username, sort, t, after)
        # The Arctic Shift archive fallback is slow, so it's opt-in for page loads (the JS
        # app runs it in the background instead); `archive` is the noscript opt-in link.
        return _attempt(fetch_user_overview, username, sort, t, after,
                        allow_archive=archive or after.startswith("arc:"))

    (data, err), (about, _), (trophies, _) = parallel(
        listing, lambda: _attempt(fetch_user_about, username),
        lambda: _attempt(fetch_user_trophies, username) if show_about else ([], None))

    items = []
    if data:
        if tab == 'posts':
            items = [{"type": "post", "data": p} for p in data["posts"]]
        elif tab == 'comments':
            items = [{"type": "comment", "data": c} for c in data["comments"]]
        else:
            items = data["items"]

    hydration = {}
    if data and tab == 'overview' and sort == 'new' and not t:
        hydration["initial_profile"] = {**data, "_username": username.lower(), "_about": about}

    base = f"/user/{username}"

    def url(tab_, sort_='', **extra):
        return page_url(base, tab=tab_ if tab_ != 'overview' else '', sort=sort_ if sort_ != 'new' else '',
                        **{'about': '1' if show_about else '', **extra})

    counts = {}
    for item in items:
        community = item['data'].get('subreddit')
        if community:
            counts[community] = counts.get(community, 0) + 1

    return _page("profile", f"u/{username}", {
        "username": username, "about": about, "tab": tab, "sort": sort, "time": t or 'all', "base": base,
        "trophies": trophies or [], "show_about": show_about,
        "about_url": url(tab, sort, t=t, after=after, about=1),
        "active_subs": sorted(counts, key=counts.get, reverse=True)[:8],
        "tab_links": [(tab_, url(tab_)) for tab_ in PROFILE_TABS],
        "sort_links": [(sort_, url(tab, sort_)) for sort_ in PROFILE_SORTS[tab]],
        "items": items, "archived": bool(data and data.get("archived")), "error": err,
        "archive_url": url('overview', archive=1) if err and tab == 'overview' and not archive else None,
        "next_url": url(tab, sort, t=t, after=data["after"]) if data and data.get("after") else None,
    }, **hydration)


# ── Search ────────────────────────────────────────────────────────────────────

def build_search(q, stype='posts', sort='relevance', t='all', sub='', scope='', after='', nsfw_only=False):
    """Search results. `sub` restricts a post search to one subreddit; `scope` remembers
    which subreddit the "r/<sub>" checkbox toggles, so it survives being unticked."""
    scope = scope or sub
    scoped = bool(sub) or 'flair:' in q
    if scoped or stype not in SEARCH_TYPES:
        stype = 'posts'   # the JS app hides the type tabs for scoped searches, too
    if sort != 'top':
        t = 'all'         # only "top" offers a time filter
    hiding = get_pref('nsfw_hide') or get_pref('nsfw_search_hide')
    nsfw_only_offered = NSFW_ONLY_SEARCH and not DISABLE_NSFW and get_pref('nsfw_only_search') and not hiding
    nsfw_only = bool(nsfw_only and nsfw_only_offered)

    def url(**overrides):
        params = {"q": q, "stype": stype, "sort": sort, "t": t, "sub": sub, "scope": scope, "nsfw_only": nsfw_only, **overrides}
        return page_url("/search", q=params["q"],
                        stype=params["stype"] if params["stype"] != 'posts' else '',
                        sort=params["sort"] if params["sort"] != 'relevance' else '',
                        t=params["t"] if params["t"] != 'all' else '', sub=params["sub"],
                        scope=params["scope"] if params["scope"] != params["sub"] else '',
                        nsfw_only='1' if params["nsfw_only"] else '',
                        after=params.get("after", ''))

    page = {
        "q": q, "stype": stype, "sort": sort, "time": t, "sub": sub, "scope": scope, "scoped": scoped,
        "type_links": [(s, url(stype=s, sort='relevance', t='all')) for s in SEARCH_TYPES],
        "sort_links": [(s, url(sort=s, t='all')) for s in ('relevance', 'hot', 'top', 'new')],
        # The JS app's "only r/<sub>" checkbox: toggling it re-runs the search.
        "scope_toggle_url": url(sub='' if sub else scope) if scope else None,
        "nsfw_only": nsfw_only,
        # The "only NSFW" checkbox (opt-in via RDVWR_ENABLE_NSFW_ONLY_SEARCH).
        "nsfw_only_toggle_url": url(nsfw_only=not nsfw_only) if nsfw_only_offered else None,
        "time_form_fields": {"q": q, "sort": sort, "sub": sub, "scope": scope if scope != sub else '',
                             "nsfw_only": '1' if nsfw_only else ''},
        "results": [], "error": None, "next_url": None,
    }
    if not q:
        return _page("search", "Search", page)

    nsfw = not (get_pref('nsfw_hide') or get_pref('nsfw_search_hide'))
    if stype == 'communities':
        data, err = _attempt(fetch_search_communities, q, after)
    elif stype == 'users':
        data, err = _attempt(fetch_search_users, q, after)
    else:
        data, err = _attempt(fetch_search_posts, q, sort, t, sub, nsfw, after, nsfw_only)
    page.update(results=data[stype] if data else [], error=err,
                next_url=url(after=data["after"]) if data and data.get("after") else None)
    return _page("search", f"Search: {q}" + (f" in r/{sub}" if sub else ""), page, scope_sub=sub or None,
                 **_listing('search', data, query=q, type=stype, sort=sort if stype == 'posts' else '',
                            time=t if stype == 'posts' else '', sub=sub if stype == 'posts' else '',
                            nsfw=nsfw if stype == 'posts' else False, after=after or '',
                            **({'nsfw_only': nsfw_only} if stype == 'posts' else {})))


# ── Everything else ───────────────────────────────────────────────────────────

def build_live(thread_id, after=''):
    data, err = _attempt(fetch_live_thread, thread_id, after)
    return _page("live", f"{data['title']} — LIVE" if data else "Live thread", {
        "thread_id": thread_id, "thread": data, "error": err, "is_first_page": not after,
        "next_url": page_url(f"/live/{thread_id}", after=data["after"]) if data and data["after"] else None,
    })


def build_message(title, message, link=None, link_label=None):
    """A page that's just a message, e.g. one with no no-JS version (it reads the
    visitor's localStorage) or a URL that doesn't exist."""
    return _page("message", title, {"title": title, "message": message,
                                    "link": link, "link_label": link_label})
