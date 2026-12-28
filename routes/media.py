"""RedGifs, Reddit image, and Imgur album proxies, plus the reddit.com redirect resolver."""
import re
import json
import time
import threading
from urllib.parse import urljoin, urlparse
from flask import Blueprint, Response, jsonify, request
from core.base_path import app_path
from reddit.client import SESSION, HEADERS
from core.cache import CACHE_TTL_SUBREDDIT, cached_json, server_cache
from core.helpers import (MEDIA_HEADERS, REDGIFS_TOKEN_TTL, error_response, log, open_media_stream,
                          range_headers, stream_response)
from core.urls import checked_url_host
from core.config import IMGUR_CLIENT_ID

bp = Blueprint("media", __name__)


REDGIFS_ID_VALID_RE = re.compile(r'^[a-zA-Z0-9]+$')
IMGUR_ALBUM_ID_RE   = re.compile(r'^[a-zA-Z0-9]+$')
IMGUR_IMG_URL_RE    = re.compile(r'https://i\.imgur\.com/([A-Za-z0-9]{5,9})\.(jpe?g|png|gif|webp)', re.I)
_IMGUR_THUMB_CHARS  = frozenset('smbtlr')

_rg_token     = None
_rg_token_exp = 0.0
_rg_lock      = threading.Lock()


def invalidate_redgifs_token(stale):
    """Drop the cached token after upstream rejects it, unless another thread already replaced it."""
    global _rg_token, _rg_token_exp
    with _rg_lock:
        if _rg_token == stale:
            _rg_token, _rg_token_exp = None, 0.0


def redgifs_api_get(url):
    """GET a RedGifs API URL with the shared token, refreshing it once on a 401."""
    for attempt in range(2):
        token = get_redgifs_token()
        resp = SESSION.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=10)
        if resp.status_code != 401 or attempt:
            return resp
        log.info("redgifs token rejected, refreshing")
        invalidate_redgifs_token(token)
    return resp


def get_redgifs_token():
    global _rg_token, _rg_token_exp
    if _rg_token and time.time() < _rg_token_exp:
        return _rg_token
    with _rg_lock:
        if _rg_token and time.time() < _rg_token_exp:
            return _rg_token
        log.info("refreshing redgifs token")
        r = SESSION.get("https://api.redgifs.com/v2/auth/temporary", timeout=10)
        if not r.ok:
            log.warning("redgifs token HTTP %s: %s", r.status_code, r.text[:200])
        r.raise_for_status()
        _rg_token     = r.json()["token"]
        _rg_token_exp = time.time() + REDGIFS_TOKEN_TTL
        log.info("redgifs token refreshed, expires in %ss", REDGIFS_TOKEN_TTL)
        return _rg_token


# ── RedGifs proxy ────────────────────────────────────────────────────────────

# Videos (Name.mp4, Name-mobile.mp4, Name-silent.mp4) and stills (Name-poster.jpg, Name-mobile.jpg).
REDGIFS_MEDIA_RE = re.compile(r'^[A-Za-z0-9_-]+(?:\.mp4|-(?:poster|mobile)\.jpg)$')

def _redgifs_proxied(url):
    if not url: return None
    fname = url.rsplit("/", 1)[-1].split("?", 1)[0]
    return app_path(f"/api/redgifs/media/{fname}") if REDGIFS_MEDIA_RE.match(fname) else None

def _redgifs_urls(urls):
    """The playable sources plus a still: Safari shows a blank box for a video with no poster."""
    return {"hd": _redgifs_proxied(urls.get("hd")), "sd": _redgifs_proxied(urls.get("sd")),
            "poster": _redgifs_proxied(urls.get("poster")) or _redgifs_proxied(urls.get("thumbnail"))}

@bp.route("/api/redgifs/<gif_id>")
def get_redgifs(gif_id):
    if not REDGIFS_ID_VALID_RE.match(gif_id):
        return jsonify({"error": "Invalid ID"}), 400
    try:
        resp = redgifs_api_get(f"https://api.redgifs.com/v2/gifs/{gif_id}")
        if resp.status_code == 404:
            return jsonify({"error": "Not found"}), 404
        if resp.status_code != 200:
            return jsonify({"error": f"RedGifs returned {resp.status_code}"}), resp.status_code
        return cached_json(_redgifs_urls(resp.json()["gif"]["urls"]), 3600)
    except Exception:
        return error_response(500)


@bp.route("/api/redgifs/batch")
def get_redgifs_batch():
    raw = request.args.get('ids', '')
    ids = [i for i in raw.split(',') if i and REDGIFS_ID_VALID_RE.match(i)][:50]
    if not ids:
        return jsonify({}), 200
    try:
        resp = redgifs_api_get(f"https://api.redgifs.com/v2/gifs?ids={','.join(ids)}")
        if resp.status_code != 200:
            return jsonify({"error": f"RedGifs returned {resp.status_code}"}), resp.status_code
        gifs = resp.json().get("gifs") or []
        result = {}
        for gif in gifs:
            gid = gif.get("id")
            if not gid:
                continue
            result[gid] = _redgifs_urls(gif.get("urls") or {})
        return cached_json(result, 3600)
    except Exception:
        return error_response(500)


@bp.route("/api/redgifs/media/<filename>")
def proxy_redgifs_media(filename):
    if not REDGIFS_MEDIA_RE.match(filename):
        return jsonify({"error": "Invalid filename"}), 400
    url = f"https://media.redgifs.com/{filename}"
    proxy_headers = {
        **HEADERS,
        "Referer":  "https://www.redgifs.com/",
        "Origin":   "https://www.redgifs.com",
        "Accept":   "*/*",
        **range_headers(request.headers),
    }
    try:
        upstream = open_media_stream(SESSION.get, url, headers=proxy_headers, timeout=20)
        if upstream.status_code >= 400:
            # Never cached: one bad moment upstream would leave the video broken for a week.
            upstream.close()
            return Response(b"", status=upstream.status_code, headers={"Cache-Control": "no-store"})
        resp_headers = {
            "Content-Type":  upstream.headers.get("Content-Type", "image/jpeg" if filename.endswith(".jpg") else "video/mp4"),
            "Accept-Ranges": "bytes",
        }
        for h in MEDIA_HEADERS:
            if h in upstream.headers:
                resp_headers[h] = upstream.headers[h]
        resp_headers["Cache-Control"] = "public, max-age=604800, immutable"
        return stream_response(upstream, status=upstream.status_code, headers=resp_headers)
    except Exception:
        return error_response(502)


# cf.preview.redd.it: Reddit's newer CDN alias for preview.redd.it, seen in comment image links.
IMG_PROXY_HOSTS = frozenset({'i.redd.it', 'preview.redd.it', 'cf.preview.redd.it', 'external-preview.redd.it'})
IMG_PROXY_MAX_REDIRECTS = 3
_REDIRECT_CODES = (301, 302, 303, 307, 308)

@bp.route("/api/img")
def proxy_img():
    url = request.args.get('url', '').strip()
    host = checked_url_host(url)
    if host not in IMG_PROXY_HOSTS:
        return ('', 403)
    try:
        # Follow redirects by hand so a hop off the allowlist is never fetched server-side.
        for _ in range(IMG_PROXY_MAX_REDIRECTS + 1):
            upstream = SESSION.get(url, headers={'Referer': 'https://www.reddit.com/'}, stream=True,
                                   timeout=20, allow_redirects=False)
            if upstream.status_code not in _REDIRECT_CODES:
                break
            upstream.close()
            url = urljoin(url, upstream.headers.get('Location', ''))
            if checked_url_host(url) not in IMG_PROXY_HOSTS:
                return ('', 502)
        else:
            return ('', 502)
        if not upstream.ok:
            upstream.close()
            return ('', upstream.status_code)
        # Optional size cap (gallery strips' gif previews): refused before the body is read.
        max_bytes = request.args.get('max', type=int)
        length = upstream.headers.get('Content-Length', '')
        if max_bytes and length.isdigit() and int(length) > max_bytes:
            upstream.close()
            return ('', 413)
        content_type = upstream.headers.get('Content-Type', 'image/jpeg')
        resp = stream_response(upstream, content_type=content_type)
        resp.headers['Cache-Control'] = 'public, max-age=604800, immutable'
        return resp
    except Exception as e:
        log.warning("proxy_img fetch failed host=%s: %s", host, e)
        return ('', 502)


RESOLVE_MAX_REDIRECTS = 5


def _is_reddit_url(url):
    hostname = checked_url_host(url) or ''
    return hostname == 'reddit.com' or hostname.endswith('.reddit.com')


def resolve_reddit_url(url):
    """Follow a reddit.com URL's redirects (e.g. a /r/<sub>/s/<token> share link) to where
    it ends up. Redirects are followed by hand so a hop off reddit.com (e.g. an
    outbound-link redirect) is returned instead of being requested server-side.
    Raises ValueError for a non-reddit.com URL."""
    if not _is_reddit_url(url):
        raise ValueError("Only reddit.com URLs supported")
    for _ in range(RESOLVE_MAX_REDIRECTS):
        r = SESSION.head(url, allow_redirects=False, timeout=5)
        location = r.headers.get('Location') if r.status_code in (301, 302, 303, 307, 308) else None
        if not location:
            break
        url = urljoin(url, location)
        if not _is_reddit_url(url):
            break
    return url


@bp.route("/api/resolve")
def resolve_url():
    url = request.args.get('url', '').strip()
    try:
        return jsonify({'url': resolve_reddit_url(url)})
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except Exception:
        log.warning("resolve_url failed host=%s", urlparse(url).hostname)
        return jsonify({'error': 'Request failed'}), 502


# ── Imgur album proxy ────────────────────────────────────────────────────────

def _imgur_items_to_images(items):
    out = []
    for item in (items or []):
        url = item.get("url") or item.get("link", "")
        if not url:
            continue
        if url.lower().endswith(".gifv"):
            url = url[:-5] + ".mp4"
        out.append({
            "url":         url,
            "width":       item.get("width")  or 0,
            "height":      item.get("height") or 0,
            "description": item.get("description") or "",
        })
    return out


def _imgur_from_next_data(data):
    page_props = data.get("props", {}).get("pageProps", {})
    for obj in (page_props.get("album", {}), page_props.get("ssrData", {}), page_props):
        if not isinstance(obj, dict):
            continue
        for key in ("media", "images", "imgs"):
            items = obj.get(key)
            if isinstance(items, dict):
                items = items.get("images", [])
            imgs = _imgur_items_to_images(items)
            if imgs:
                return imgs
    return None


def _imgur_from_post_data_json(html_text):
    m = re.search(r'window\.postDataJSON\s*=\s*"((?:[^"\\]|\\.)*)"', html_text)
    if not m:
        return None
    try:
        data = json.loads(json.loads('"' + m.group(1) + '"'))
        for key in ("media", "images"):
            imgs = _imgur_items_to_images(data.get(key))
            if imgs:
                return imgs
    except Exception as e:
        log.debug("imgur postDataJSON parse failed: %s", e)
    return None


def _imgur_from_regex(html_text):
    seen, out = set(), []
    for m in IMGUR_IMG_URL_RE.finditer(html_text):
        img_hash, ext = m.group(1), m.group(2).lower()
        base = img_hash[:-1] if (len(img_hash) > 5 and img_hash[-1] in _IMGUR_THUMB_CHARS) else img_hash
        if base not in seen:
            seen.add(base)
            out.append({"url": f"https://i.imgur.com/{base}.{ext}", "width": 0, "height": 0, "description": ""})
    return out or None


def _scrape_imgur_album(album_id):
    resp = SESSION.get(f"https://imgur.com/a/{album_id}", timeout=15)
    resp.raise_for_status()
    html_text = resp.text

    m = re.search(r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>', html_text, re.S)
    if m:
        try:
            imgs = _imgur_from_next_data(json.loads(m.group(1)))
            if imgs:
                return imgs
        except Exception as e:
            log.debug("imgur __NEXT_DATA__ parse failed album=%s: %s", album_id, e)

    imgs = _imgur_from_post_data_json(html_text)
    if imgs:
        return imgs

    return _imgur_from_regex(html_text)


def fetch_imgur_album(album_id):
    """An Imgur album's images ([{"url", "width", "height", "description"}]), or [] when
    they can't be found."""
    # Official API if client ID is available (legacy support)
    if IMGUR_CLIENT_ID:
        try:
            resp = SESSION.get(
                f"https://api.imgur.com/3/album/{album_id}/images",
                headers={"Authorization": f"Client-ID {IMGUR_CLIENT_ID}"},
                timeout=10)
            if resp.status_code == 200:
                imgs = _imgur_items_to_images(resp.json().get("data", []))
                if imgs:
                    return imgs
        except Exception as e:
            log.warning("imgur API fetch failed album=%s: %s", album_id, e)
    # Fall back to scraping the album page
    try:
        return _scrape_imgur_album(album_id) or []
    except Exception as e:
        log.warning("imgur scrape failed album=%s: %s", album_id, e)
        return []


@bp.route("/api/imgur/album/<album_id>")
@server_cache(CACHE_TTL_SUBREDDIT)
def get_imgur_album(album_id):
    if not IMGUR_ALBUM_ID_RE.match(album_id):
        return jsonify({"error": "Invalid album ID"}), 400
    imgs = fetch_imgur_album(album_id)
    if imgs:
        return cached_json({"images": imgs}, CACHE_TTL_SUBREDDIT)
    return jsonify({"error": "no_images"}), 404
