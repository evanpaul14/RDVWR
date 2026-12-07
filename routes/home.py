"""Home feed: the logged-in shreddit feed when a cookie is supplied, else the anonymous front page."""
from reddit.budget import budgeted, request as budget_request
import re
import uuid
from urllib.parse import urlparse, parse_qs
from flask import Blueprint, abort, jsonify, request, make_response
from curl_cffi import requests as cffi_requests
from parsing.media_detection import process_post, extract_posts, filter_nsfw
from reddit import login as reddit_login
from reddit.client import reddit_get, PROXIES
from parsing.shreddit import _parse_shreddit_post, parse_html, text_of
from gql.posts import fetch_gql_frontpage
from core.cache import fetch_cache, CACHE_TTL_FEED, cached_json
from core.config import DISABLE_PERSONALIZED_HOME, FEED_SORTS
from core.helpers import (FEED_LIMIT, add_time_param, feed_time, error_response, fetch_posts_by_id,
    hydrate_linked_posts, is_waf_block, log, GqlFirst, UpstreamError)

bp = Blueprint("home", __name__)


@fetch_cache(CACHE_TTL_FEED)
@budgeted
def fetch_frontpage(sort, t='', after='', timeout=10):
    """Reddit's anonymous (logged-out) front page: {"posts", "after"}."""
    params = {"limit": FEED_LIMIT, "raw_json": 1}
    add_time_param(params, sort, feed_time(sort, t))
    if after:
        params["after"] = after

    def via_gql():
        feed = fetch_gql_frontpage(sort, t, after)
        hydrate_linked_posts(feed["posts"])
        return feed
    # REST first: the app's popular feed (GraphQL's only front page) ranks live game/episode
    # threads first and reshuffles between pages, so it is only the fallback for a WAF block.
    first = GqlFirst(via_gql, "front page", run=False)
    if first.ok:
        return first.value
    resp = reddit_get(f"https://www.reddit.com/{sort}.json", params=params, timeout=timeout)
    if is_waf_block(resp) and first.waf_fallback():
        try:   # Reddit blocks this IP's REST requests: the app's GraphQL popular feed still answers
            return via_gql()
        except Exception as e:
            log.warning("gql front page failed: %s", e)
    if resp.status_code != 200:
        raise UpstreamError.from_status(resp.status_code)
    listing = resp.json()["data"]
    posts   = extract_posts(listing)
    hydrate_linked_posts(posts)
    return {"posts": posts, "after": listing.get("after")}


@budgeted
def fetch_personalized_home(cookie, sort, t='', after='', distance=4, timeout=15):
    """The logged-in shreddit home feed for these cookies: {"posts", "after", "via"}."""
    shreddit_sort = {"best": "HOT", "hot": "HOT", "new": "NEW",
                     "top": "TOP", "rising": "RISING",
                     "controversial": "CONTROVERSIAL"}.get(sort, "HOT")
    nav_id = str(uuid.uuid4())
    params = {"sort": shreddit_sort, "distance": distance, "adDistance": 2,
              "navigationSessionId": nav_id, "referer": "www.reddit.com"}
    add_time_param(params, sort, feed_time(sort, t))
    if after:
        params["after"] = after
        params["cursor"] = after
    resp = budget_request(cffi_requests.get,
        "https://www.reddit.com/svc/shreddit/feeds/home-feed",
        params=params,
        headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:151.0) Gecko/20100101 Firefox/151.0",
            "Accept": "text/vnd.reddit.partial+html, text/html;q=0.9",
            "Cookie": cookie,
            "x-reddit-client-version": "2026-06-04T20:11Z~59b9f87c",
            "Referer": "https://www.reddit.com/?feed=home",
            "x-original-referer": "https://www.reddit.com/?feed=home",
        },
        impersonate="firefox133",
        proxies=PROXIES,
        timeout=timeout,
        # A redirect would carry the manually-set Cookie header to wherever
        # Location points, even cross-host — the endpoint is fixed and not
        # attacker-steerable, but there's no reason to allow it either.
        allow_redirects=False,
    )
    if resp.status_code != 200:
        log.warning("shreddit home-feed non-OK: %s %.300s", resp.status_code, resp.text)
        raise UpstreamError.from_status(resp.status_code)
    tree = parse_html(resp.text)
    posts = []
    current_label = None
    last_source = None
    _SKIP_TAGS = {'script', 'hr', 'faceplate-loader', 'faceplate-partial',
                  'ac-publish', 'style', 'link', 'meta',
                  'shreddit-ad-post'}
    for child in tree.body.iter() if tree.body else ():
        if child.tag == 'article':
            post_el = child.css_first('shreddit-post')
            if post_el:
                if ('promoted' in post_el.attributes or
                        child.css_first('shreddit-ad-post') or
                        'promoted' in str(child.attributes).lower()):
                    continue
                post = _parse_shreddit_post(post_el)
                src = post.get('recommendation_source', '')
                if current_label and src != last_source:
                    post['feed_label'] = current_label
                    current_label = None
                last_source = src
                posts.append(post)
            elif child.css_first('shreddit-ad-post') or 'promotedlink' in (child.attributes.get('class') or ''):
                continue
        elif child.tag not in _SKIP_TAGS:
            txt = text_of(child, separator=' ', strip=True)
            if txt and len(txt) < 300:
                current_label = txt
    posts = filter_nsfw(posts)
    # Batch-fetch gallery data + flair (not present in shreddit's HTML) via the JSON API
    if posts:
        try:
            by_id = fetch_posts_by_id([p["id"] for p in posts])
            for post in posts:
                d = by_id.get(post['id'])
                if not d:
                    continue
                full = process_post(d)
                post['likes'] = full['likes']
                post['flair'] = full['flair']
                post['flair_richtext'] = full['flair_richtext']
                post['flair_type'] = full['flair_type']
                post['flair_bg'] = full['flair_bg']
                post['flair_tc'] = full['flair_tc']
                if full.get('selftext'):
                    # The real markdown, so the card renders it like the post view does
                    post['selftext'] = full['selftext']
                    post['selftext_html'] = full['selftext_html']
                    post['selftext_plain'] = False
                if post['post_hint'] == 'gallery' and not post['gallery'] and full.get('gallery'):
                    post['gallery'] = full['gallery']
                    if full.get('preview_img'):
                        post['preview_img'] = full['preview_img']
                if post.get('crosspost_from'):
                    # The shreddit HTML crosspost embed only exposes an HLS src, so
                    # shreddit.py has to guess the v.redd.it encoding (DASH vs CMAF);
                    # info.json's crosspost_parent_list carries the real fallback_url,
                    # which process_post() uses to detect it correctly — prefer that.
                    if full.get('crosspost_from'):
                        post['crosspost_from'] = full['crosspost_from']
                elif full.get('is_video') and full.get('hls_url'):
                    post['is_video'] = True
                    post['video_url'] = full['video_url']
                    post['hls_url'] = full['hls_url']
                    post['audio_url'] = full['audio_url']
        except Exception as ge:
            log.warning("home-feed flair/gallery batch-fetch failed: %s", ge)
    hydrate_linked_posts(posts)
    next_after = None
    next_partial = tree.css_first('faceplate-partial#feed-next-page-partial')
    if next_partial and next_partial.attributes.get('src'):
        qs = parse_qs(urlparse(next_partial.attributes['src']).query)
        next_after = (qs.get('after') or qs.get('cursor') or [None])[0]
    if not next_after:
        m = re.search(r'"after"\s*:\s*"([A-Za-z0-9_-]+)"', resp.text)
        next_after = m.group(1) if m else None
    return {"posts": posts, "after": next_after, "via": "shreddit"}


@budgeted
def fetch_subscriptions(timeout=10):
    """Names of the subreddits the logged-in account has joined, A-Z. Account requests only."""
    names, after = [], ''
    for _ in range(5):   # 100 per page; 500 is more than any feed can use
        resp = reddit_get("https://www.reddit.com/subreddits/mine/subscriber.json",
                          params={"limit": 100, "raw_json": 1, "after": after}, timeout=timeout)
        if resp.status_code != 200:
            raise UpstreamError.from_status(resp.status_code)
        data = resp.json()["data"]
        names += [c["data"]["display_name"] for c in data["children"]]
        after = data.get("after")
        if not after:
            break
    return sorted(set(names), key=str.lower)


def _require_account():
    if not reddit_login.request_account_active():
        abort(404)


@bp.route("/api/subscriptions")
def get_subscriptions():
    """The logged-in account's joined subreddits (local requests only)."""
    _require_account()
    try:
        return cached_json({"subs": fetch_subscriptions()}, 0)
    except UpstreamError as e:
        return e.response()


@bp.route("/api/subscribed")
def get_subscribed():
    """The logged-in account's own front page: posts from the subreddits it has joined,
    all of them (unlike a /r/a+b+c multireddit, which is capped at 50 names)."""
    _require_account()
    sort = request.args.get("sort", "hot")
    try:
        return cached_json(fetch_frontpage(sort if sort in FEED_SORTS else "hot", request.args.get("t", ""),
                                           request.args.get("after", "")), 0)
    except UpstreamError as e:
        return e.response()


def _home_cookie():
    """Cookies to personalize the home feed with: ones the visitor's browser sends, or
    (on request, from this machine only) the Reddit login."""
    if DISABLE_PERSONALIZED_HOME:
        return ""
    cookie = request.headers.get("X-Reddit-Cookie", "").strip()
    if not cookie and request.args.get("login") == "1":
        cookie = reddit_login.request_cookie_header() or ""
    return cookie


@bp.route("/api/home")
def get_home():
    sort  = request.args.get("sort", "best")
    t     = request.args.get("t", "")
    after = request.args.get("after", "")
    if sort not in FEED_SORTS:
        sort = "best"
    try:
        distance = min(max(int(request.args.get("distance", 4)), 4), 500)
    except ValueError:
        distance = 4

    cookie = _home_cookie()
    if cookie:
        try:
            resp_out = make_response(jsonify(fetch_personalized_home(cookie, sort, t, after, distance)))
            resp_out.headers['Cache-Control'] = 'private, no-store'
            return resp_out
        except Exception as e:
            log.warning("shreddit home-feed failed: %s", e)

    # Fallback: anonymous JSON API
    try:
        return cached_json({**fetch_frontpage(sort, t, after), "via": "anonymous"}, CACHE_TTL_FEED)
    except UpstreamError as e:
        return e.response()
    except cffi_requests.exceptions.Timeout:
        return jsonify({"error": "Request timed out"}), 504
    except Exception:
        return error_response(500)
