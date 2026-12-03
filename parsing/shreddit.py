"""Parsers for shreddit (new-Reddit web component) HTML post markup, on selectolax's
lexbor parser."""
import re
from selectolax.lexbor import LexborHTMLParser
from parsing.reddit_html import sanitize_reddit_html
from datetime import datetime
from urllib.parse import urlparse
from parsing.media_detection import (extract_redgifs_id, YOUTUBE_RE, STREAMABLE_RE, VREDDDIT_RE, LINK_POST_RE,
                              GIFV_RE, https_url, proxy_if_reddit_preview, build_reddit_video_urls, proxy_hls)


# Shreddit wraps a card's text in an <a> to the post's permalink, around text that has
# links of its own. An HTML5 parser splits nested <a>s apart (as browsers do), scattering
# the text across copies of the wrapper, so before parsing, each <a> that has another <a>
# opened inside it becomes a <rdvwr-a> (its matching </a> too), which nests like any element.
_LINK_TOKEN = re.compile(r'<script\b.*?</script\s*>|<!--.*?-->|<(/?)a(?=[\s>/])', re.I | re.S)
NESTING_LINK = 'rdvwr-a'
LINKS = f'a[href], {NESTING_LINK}[href]'


def _rename_nesting_links(html):
    open_links, renames = [], []   # open_links: [offset of "<a", has a nested <a>]
    for m in _LINK_TOKEN.finditer(html):
        if m.group(1) == '':          # <a (None: a skipped script or comment)
            if open_links:
                open_links[-1][1] = True
            open_links.append([m.start(), False])
        elif m.group(1) and open_links:   # </a>
            start, nested = open_links.pop()
            if nested:
                renames += [(start, 2), (m.start(), 3)]
    if not renames:
        return html
    out, last = [], 0
    for pos, length in sorted(renames):
        out += [html[last:pos], f'<{NESTING_LINK}' if length == 2 else f'</{NESTING_LINK}']
        last = pos + length
    out.append(html[last:])
    return ''.join(out)


def parse_html(html):
    """The lexbor tree of a shreddit partial (or of any markup with shreddit-post elements)."""
    return LexborHTMLParser(_rename_nesting_links(html))


def _attr(el, name, default=''):
    """An attribute's value; a valueless (boolean) attribute reads as ''."""
    if name not in el.attributes:
        return default
    return el.attributes[name] or ''


def _has(el, name):
    return name in el.attributes


def _first(el, selector):
    """First descendant matching `selector` (lexbor's css_first can match el itself)."""
    for node in el.css(selector):
        if node != el:
            return node
    return None


def text_of(el, separator='', strip=False):
    """bs4's get_text(): with strip, each text piece is stripped and empty ones dropped."""
    if not strip:
        return el.text(separator=separator)
    parts = (t.strip() for t in el.text(separator='\x00').split('\x00'))
    return separator.join(t for t in parts if t)


def _is_nsfw(el):
    # Current partials use nsfw/subreddit-nsfw; older markup used is-nsfw.
    # is-not-brand-safe is also present on unflagged posts, so it isn't a substitute.
    return any(_has(el, attr) for attr in ('nsfw', 'subreddit-nsfw', 'is-nsfw'))


_SUB_HREF = re.compile(r'^/r/([^/]+)/?$')
_COMMENTS_HREF = re.compile(r'^/r/([^/]+)/comments/([A-Za-z0-9]+)')


def _first_href(el, pattern):
    """The first <a href> under el whose href matches `pattern`, as a match object."""
    for a in el.css(LINKS):
        m = pattern.match(a.attributes['href'] or '')
        if m:
            return m
    return None


def _parse_shreddit_crosspost(el):
    """Extract the original post's subreddit/title/media from a crosspost shreddit-post
    element's embedded 'post-media-container' block (the original media is inlined there)."""
    container = _first(el, 'div[slot="post-media-container"]')
    if not container:
        return None

    orig_sub = ''
    orig_id = ''
    orig_title = ''
    credit_bar = _first(container, '.crosspost-credit-bar')
    if credit_bar:
        a = _first(credit_bar, LINKS)
        if a:
            m = _SUB_HREF.match(a.attributes['href'] or '')
            if m:
                orig_sub = m.group(1)
    title_div = _first(container, '.crosspost-title')
    if title_div:
        a = _first(title_div, LINKS)
        if a:
            orig_title = text_of(a, strip=True)
            pm = _COMMENTS_HREF.match(a.attributes['href'] or '')
            if pm:
                orig_sub = orig_sub or pm.group(1)
                orig_id = pm.group(2)

    # Link-post crossposts render a plain card instead of the
    # crosspost-credit-bar/crosspost-title elements above (no wrapping <a> on
    # the title, and the sub/comments links live in a differently-classed
    # block) — fall back to structure-agnostic lookups within the container.
    if not orig_id:
        pm = _first_href(container, _COMMENTS_HREF)
        if pm:
            orig_sub = orig_sub or pm.group(1)
            orig_id = pm.group(2)
    if not orig_sub:
        m = _first_href(container, _SUB_HREF)
        if m:
            orig_sub = m.group(1)
    if not orig_title:
        # Both crosspost-title layouts mark the title element with dir="auto".
        text_div = _first(container, '[dir="auto"]')
        if text_div:
            orig_title = text_of(text_div, strip=True)

    preview_img = None
    gallery = []
    is_video = False
    video_url = hls_url = audio_url = None

    player = _first(container, 'shreddit-player')
    if player:
        src = _attr(player, 'src')
        m = VREDDDIT_RE.match(src)
        base = m.group(1) if m else None
        if base:
            is_video = True
            # src is always the HLS playlist URL here, which carries no DASH-vs-CMAF hint;
            # there's no way to detect the actual encoding from a shreddit-player tag alone.
            urls = build_reddit_video_urls(base, cmaf=False)
            hls_url, video_url, audio_url = proxy_hls(urls['hls_url']), urls['video_url'], urls['audio_url']
        poster = _attr(player, 'poster')
        if poster:
            preview_img = proxy_if_reddit_preview(poster)
    else:
        seen = set()
        for img in container.css('img'):
            src = _img_src(img)
            if not src or src in seen:
                continue
            h = urlparse(src).hostname or ''
            if h not in ('preview.redd.it', 'external-preview.redd.it', 'i.redd.it'):
                continue
            seen.add(src)
            proxied = proxy_if_reddit_preview(src)
            if _has(img, 'data-post-media-primary') or not gallery:
                gallery.append({'url': proxied, 'width': 0, 'height': 0, 'caption': ''})
        if len(gallery) == 1:
            preview_img = gallery[0]['url']
            gallery = []
        elif gallery:
            preview_img = gallery[0]['url']

    if not orig_id and not preview_img and not is_video and not gallery:
        return None

    return {
        'id': orig_id, 'title': orig_title, 'author': '[deleted]', 'subreddit': orig_sub,
        'score': 0, 'upvote_ratio': 0, 'num_comments': 0, 'created_utc': 0,
        'url': f'https://www.reddit.com/r/{orig_sub}/comments/{orig_id}' if orig_id else '',
        'permalink': f'https://www.reddit.com/r/{orig_sub}/comments/{orig_id}' if orig_id else '',
        'is_self': False, 'selftext': '', 'selftext_html': None,
        'preview_img': preview_img, 'gallery': gallery,
        'is_video': is_video, 'video_url': video_url, 'hls_url': hls_url, 'audio_url': audio_url,
        'youtube_id': None, 'tiktok_id': None, 'streamable_id': None, 'embed_url': None,
        'redgifs_id': None, 'gif_url': None, 'gif_is_video': False, 'imgur_album_id': None,
        'post_hint': '', 'is_devvit': False, 'devvit_url': None, 'over_18': _is_nsfw(el),
        'flair': '', 'flair_richtext': [], 'flair_type': 'text', 'flair_bg': '', 'flair_tc': 'dark',
        'domain': _attr(el, 'domain'), 'poll': None, 'crosspost_from': None, 'linked_post': None,
        'is_stickied': False, 'is_oc': False, 'is_spoiler': False, 'locked': False,
        'edited_utc': None, 'awards': [],
    }


_PAGE_SLOT = re.compile(r'^page-\d+$')


def _img_src(img):
    return _attr(img, 'src') or _attr(img, 'data-lazy-src') or _attr(img, 'data-src')


def _int(value, default=0):
    try: return int(value)
    except (TypeError, ValueError): return default


def _parse_shreddit_post(el):
    """A post dict (process_post's shape) from a <shreddit-post> node of parse_html()'s tree."""
    raw_id  = _attr(el, 'id')
    post_id = raw_id[3:] if raw_id.startswith('t3_') else raw_id
    permalink = _attr(el, 'permalink')
    content_href = _attr(el, 'content-href')
    post_type = _attr(el, 'post-type')

    try:
        created_utc = int(datetime.fromisoformat(
            _attr(el, 'created-timestamp').replace('+0000', '+00:00')
        ).timestamp())
    except Exception:
        created_utc = 0

    score = _int(_attr(el, 'score', 0))
    try: upvote_ratio = round(float(_attr(el, 'upvote-ratio', 0)) * 100)
    except (TypeError, ValueError): upvote_ratio = 0
    num_comments = _int(_attr(el, 'comment-count', 0))

    domain_str = _attr(el, 'domain')
    is_self = post_type in ('self', 'text', 'poll') or domain_str.startswith('self.')
    is_crosspost = post_type == 'crosspost' or _has(el, 'is-crosspost')
    url = content_href if (content_href and not is_self and not is_crosspost) else f'https://www.reddit.com{permalink}'

    selftext = ''
    selftext_html = None
    if is_self:
        body_el = _first(el, '[slot="text-body"]')
        if body_el:
            # Shreddit wraps the card's text in a link to the post's own permalink; that
            # wrapper isn't content, but other links are.
            for a in body_el.css(LINKS):
                if a != body_el and f'/comments/{post_id}' in (a.attributes['href'] or ''):
                    a.unwrap()
            inner = sanitize_reddit_html(body_el.inner_html.strip())
            if inner:
                selftext_html = inner
                selftext = text_of(body_el, separator=' ').strip()

    preview_img = None
    if post_type == 'image' and content_href:
        preview_img = proxy_if_reddit_preview(content_href)

    if not preview_img and post_type == 'link':
        thumb_div = _first(el, 'div[slot="thumbnail"]')
        thumb_img = _first(thumb_div, 'img') if thumb_div else None
        thumb_src = _attr(thumb_img, 'src') if thumb_img else ''
        if thumb_src:
            preview_img = proxy_if_reddit_preview(thumb_src)

    is_gallery_url = content_href and '/gallery/' in content_href
    gallery = []
    if post_type == 'gallery' or is_gallery_url:
        # Each slide is a <li slot="page-N"> containing three <img>s: a blurred
        # background decoration, a low-res visible preview, and a full-res copy
        # hidden in .lightboxed-content for the zoom viewer — all three carry
        # different exact src URLs, so collecting every <img> under the post
        # doubles (or triples) each slide. Pick one image per slot instead,
        # preferring the hidden full-res copy.
        for li in el.css('li[slot^="page-"]'):
            if not _PAGE_SLOT.match(_attr(li, 'slot')):
                continue
            lightboxed = _first(li, '.lightboxed-content')
            img = _first(lightboxed, 'img') if lightboxed else None
            if not img:
                fig = _first(li, 'figure')
                img = (_first(fig, 'img') if fig else None) or _first(li, 'img')
            if not img:
                continue
            src = _img_src(img)
            if not src:
                continue
            h = urlparse(src).hostname or ''
            if h not in ('preview.redd.it', 'external-preview.redd.it', 'i.redd.it'):
                continue
            proxied = proxy_if_reddit_preview(src)
            fig = img.parent
            while fig is not None and fig.tag != 'figure':
                fig = fig.parent
            cap_el = _first(fig, 'figcaption') if fig else None
            w = _int(_attr(img, 'width') or 0)
            h_val = _int(_attr(img, 'height') or 0)
            gallery.append({'url': proxied, 'width': w, 'height': h_val,
                            'caption': text_of(cap_el).strip() if cap_el else ''})
        if gallery and not preview_img:
            preview_img = gallery[0]['url']

    is_video = post_type in ('video', 'gif') and bool(content_href) and 'v.redd.it' in content_href
    video_url = hls_url = audio_url = None
    if is_video:
        m = VREDDDIT_RE.match(content_href)
        base = m.group(1) if m else None
        if base:
            urls = build_reddit_video_urls(base, cmaf='/DASH_' not in content_href)
            video_url = content_href if '/DASH_' in content_href else urls['video_url']
            hls_url, audio_url = proxy_hls(urls['hls_url']), urls['audio_url']
        else:
            is_video = False

    redgifs_id = extract_redgifs_id(url)
    yt = YOUTUBE_RE.search(url); youtube_id = yt.group(1) if yt else None
    sm = STREAMABLE_RE.search(url); streamable_id = sm.group(1) if sm else None

    gif_url = None
    gif_is_video = False
    if not is_video and not redgifs_id and not youtube_id and not streamable_id:
        lower_url = url.lower().split('?')[0]
        if lower_url.endswith('.gif'):
            gif_url = url
        elif lower_url.endswith('.gifv'):
            gif_url = GIFV_RE.sub('.mp4', url)
            gif_is_video = True
        elif post_type == 'gif' and content_href:
            lower_href = content_href.lower().split('?')[0]
            if lower_href.endswith('.gif'):
                gif_url = content_href
            elif lower_href.endswith('.gifv'):
                gif_url = GIFV_RE.sub('.mp4', content_href)
                gif_is_video = True
            else:
                gif_url = content_href
                gif_is_video = True
        gif_url = https_url(gif_url)

    is_devvit = post_type == 'custom'
    devvit_url = (f'https://sh.reddit.com/r/{_attr(el, "subreddit-name")}/comments/{post_id}'
                  if is_devvit else None)

    linked_post = None
    if not is_self and not is_crosspost:
        lm = LINK_POST_RE.match(url)
        if lm:
            linked_post = {
                'subreddit': lm.group(1),
                'id':        lm.group(2),
                'title':     lm.group(3).replace('_', ' ').strip() if lm.group(3) else '',
            }

    awards = []
    icon = _attr(el, 'award-icon-url')
    if icon:
        cnt = _int(_attr(el, 'award-count', 1), 1)
        awards = [{'name': '', 'count': cnt, 'icon': icon}]

    crosspost_from = _parse_shreddit_crosspost(el) if is_crosspost else None

    return {
        'id': post_id, 'title': _attr(el, 'post-title'),
        'author': _attr(el, 'author', '[deleted]'),
        'subreddit': _attr(el, 'subreddit-name'),
        'score': score, 'upvote_ratio': upvote_ratio,
        'num_comments': num_comments, 'created_utc': created_utc,
        'url': url, 'permalink': f'https://www.reddit.com{permalink}',
        'is_self': is_self, 'selftext': selftext, 'selftext_html': selftext_html,
        # selftext here is the card's flattened text, not markdown: render selftext_html
        'selftext_plain': bool(selftext_html),
        'preview_img': preview_img, 'gallery': gallery,
        'is_video': is_video, 'video_url': video_url,
        'hls_url': hls_url, 'audio_url': audio_url,
        'youtube_id': youtube_id, 'tiktok_id': None,
        'streamable_id': streamable_id, 'embed_url': None,
        'redgifs_id': redgifs_id, 'gif_url': gif_url, 'gif_is_video': gif_is_video,
        'imgur_album_id': None, 'post_hint': post_type,
        'is_devvit': is_devvit, 'devvit_url': devvit_url,
        'over_18': _is_nsfw(el),
        'flair': '', 'flair_richtext': [], 'flair_type': 'text',
        'flair_bg': '', 'flair_tc': 'dark',
        'domain': domain_str, 'poll': None,
        'crosspost_from': crosspost_from, 'linked_post': linked_post, 'is_stickied': False,
        'is_oc': False, 'is_spoiler': _has(el, 'is-spoiler') or _has(el, 'spoiler'), 'locked': False,
        'edited_utc': None, 'awards': awards,
        'recommendation_source': _attr(el, 'recommendation-source'),
        'feed_label': None,
    }
