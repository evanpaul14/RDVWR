"""Opt-in media proxy (PROXY_MEDIA=1): serves Reddit/Imgur/Giphy media through the
server so the browser never contacts those CDNs directly.

/api/m/<host>/<path> mirrors the upstream URL path-for-path, so relative URIs in HLS
playlists (segments, alternate audio) resolve back through the proxy on their own.
When enabled, JSON and SPA HTML responses have allowlisted absolute media URLs
rewritten to that form in an after-request pass, which covers every route at once.
"""
import re
from urllib.parse import urljoin, urlparse
from flask import Blueprint, current_app, request, Response
from core.base_path import app_path
from reddit.client import SESSION, HEADERS
from core.helpers import MEDIA_HEADERS, STREAM_CHUNK_SIZE, log, open_media_stream, range_headers, stream_response

bp = Blueprint("mediaproxy", __name__)

# Keep in sync with _PROXY_HOSTS in static/utils.js.
MEDIA_PROXY_HOSTS = frozenset({
    'i.redd.it', 'v.redd.it', 'preview.redd.it', 'cf.preview.redd.it', 'external-preview.redd.it',
    'a.thumbs.redditmedia.com', 'b.thumbs.redditmedia.com', 'c.thumbs.redditmedia.com',
    'd.thumbs.redditmedia.com', 'e.thumbs.redditmedia.com',
    'styles.redditmedia.com', 'emoji.redditmedia.com', 'www.redditstatic.com',
    'i.reddituploads.com', 'reddit-uploaded-media.s3-accelerate.amazonaws.com',
    'i.imgur.com',
    'media.giphy.com', 'media0.giphy.com', 'media1.giphy.com', 'media2.giphy.com',
    'media3.giphy.com', 'media4.giphy.com', 'i.giphy.com',
})
MEDIA_PROXY_MAX_REDIRECTS = 3
_REDIRECT_CODES = (301, 302, 303, 307, 308)

_HOST_ALT = '|'.join(re.escape(h) for h in sorted(MEDIA_PROXY_HOSTS))
# Matches a quoted URL, plus the object key it's the value of (if any). Only the start of
# a string is rewritten, so links mid-way through text are left alone.
_BODY_URL_RE     = re.compile(rb'(?:"(\w+)"\s*:\s*)?"https://(' + _HOST_ALT.encode() + rb')/')
# Markdown/text fields: a body that is just an image URL must stay absolute so the
# markdown renderer still autolinks it (it applies the proxy itself when rendering).
_TEXT_KEYS       = frozenset({b'body', b'selftext', b'description', b'public_description',
                              b'sidebar', b'text', b'title'})
_PLAYLIST_URL_RE = re.compile(r'https://(' + _HOST_ALT + r')/')
_REWRITE_TYPES   = ('application/json', 'text/html')


def proxy_path(host, rest):
    return app_path(f"/api/m/{host}/{rest}")


@bp.route("/api/m/<host>/<path:rest>")
def proxy_media(host, rest):
    if host not in MEDIA_PROXY_HOSTS:
        return ('', 403)
    url = f"https://{host}/{rest}"
    if request.query_string:
        url += "?" + request.query_string.decode("utf-8", "replace")
    # Accept */* so i.redd.it serves the file instead of redirecting to its HTML viewer.
    headers = {**HEADERS, 'Referer': 'https://www.reddit.com/', 'Accept': '*/*',
               **range_headers(request.headers)}
    try:
        # Follow redirects by hand so a hop off the allowlist is never fetched server-side.
        for _ in range(MEDIA_PROXY_MAX_REDIRECTS + 1):
            upstream = open_media_stream(SESSION.get, url, headers=headers, timeout=20, allow_redirects=False)
            if upstream.status_code not in _REDIRECT_CODES:
                break
            upstream.close()
            url = urljoin(url, upstream.headers.get('Location', ''))
            parsed = urlparse(url)
            if parsed.scheme != 'https' or parsed.hostname not in MEDIA_PROXY_HOSTS:
                return ('', 502)
        else:
            return ('', 502)
    except Exception as e:
        log.warning("proxy_media fetch failed host=%s: %s", host, e)
        return ('', 502)

    content_type = upstream.headers.get('Content-Type', 'application/octet-stream')
    resp_headers = {'Content-Type': content_type, 'Accept-Ranges': 'bytes',
                    'Cache-Control': 'public, max-age=604800, immutable'}
    if upstream.status_code >= 400:
        upstream.close()
        return Response(b'', status=upstream.status_code, headers={'Cache-Control': 'no-store'})

    if rest.endswith('.m3u8') or 'mpegurl' in content_type.lower():
        # Playlists normally use relative URIs; rewrite any absolute ones too.
        try:   # a stream=True response has no .text: read the (small) playlist from the stream
            playlist = b''.join(upstream.iter_content(chunk_size=STREAM_CHUNK_SIZE)).decode('utf-8', 'replace')
        finally:
            upstream.close()
        text = _PLAYLIST_URL_RE.sub(lambda m: proxy_path(m.group(1), ''), playlist)
        resp_headers['Cache-Control'] = 'public, max-age=300'
        return Response(text, status=upstream.status_code, headers=resp_headers)

    for h in MEDIA_HEADERS:
        if h in upstream.headers:
            resp_headers[h] = upstream.headers[h]
    return stream_response(upstream, status=upstream.status_code, headers=resp_headers, direct_passthrough=True)


def _rewrite_match(m):
    key, host = m.group(1), m.group(2)
    if key in _TEXT_KEYS:
        return m.group(0)
    key_prefix = m.group(0)[:m.start(2) - m.start(0) - len(b'"https://')]
    return key_prefix + b'"' + app_path('/api/m/').encode() + host + b'/'


@bp.after_app_request
def rewrite_media_urls(resp):
    """Point allowlisted media URLs in API/SPA payloads at /api/m/ when PROXY_MEDIA is on.
    Registered after Flask-Compress, so it runs before compression."""
    if not current_app.config.get('PROXY_MEDIA'):
        return resp
    if resp.direct_passthrough or resp.is_streamed or request.path.endswith('.json'):
        return resp
    if not (resp.mimetype or '').startswith(_REWRITE_TYPES) or request.path.startswith('/api/m/'):
        return resp
    body = resp.get_data()
    new_body = _BODY_URL_RE.sub(_rewrite_match, body)
    if new_body != body:
        resp.set_data(new_body)
    return resp
