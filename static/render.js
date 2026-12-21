import { userLink, escHtml, veilWrap, fmtNum, fmtDate, fmtDateTime, timeAgo, timeTag, setActiveButton, renderFlair, renderAwards, renderAuthorFlair, renderDistinguished, ANIM_DELAY_STEP, ANIM_DELAY_MAX, proxyMedia, proxyHls, realMediaUrl, isLocalUrl, BASE, shortDomain, domainName } from './utils.js';
import { mediaHtmlCard, mediaHtmlFull, linksOutMedia, mediaLinkHref, mediaLinkDomain, galleryMini } from './media.js';
import { isVisited } from './visited.js';
import { rememberPost, saveBtnHtml } from './saved.js';
import { settings } from './settings.js';
import { isFiltered } from './filters.js';
import { votingEnabled, voteCtlHtml } from './vote.js';
import { commentActionsHtml } from './comment.js';
import { translateBtnHtml } from './translate.js';
import { restoreBtnHtml, ARCHIVED_MARK, withRestored } from './restore.js';
import { originalBtnHtml } from './original.js';
import { SHARE_ICON } from './icons.js';
import { marked } from './marked.min.js';
import DOMPurify from './purify.min.js';

const THREAD_MAX_DEPTH = 4;

// ── Markdown libs (marked + DOMPurify) ───────────────────────────────────────
// Bundled rather than loaded as separate <script>s: every page renders markdown, so
// fetching them after the bundle ran only added two requests and a waterfall.

// Reddit's image viewer link (reddit.com/media?url=<image>) -> the image URL itself.
function unwrapRedditMedia(href) {
  try {
    const u = new URL(href);
    if (/^(?:www\.|old\.|new\.)?reddit\.com$/i.test(u.hostname) && u.pathname.replace(/\/$/, '') === '/media') {
      const inner = u.searchParams.get('url');
      if (inner && /^https:\/\//i.test(inner)) return inner;
    }
  } catch (_) {}
  return href;
}

// Reddit's preview of a GIF re-encoded as video (…/x.gif?format=mp4&s=…): the URL is
// signed, so it can't be swapped for a still format — it has to play as a <video>.
function isMp4Preview(href) {
  try {
    const u = new URL(href);
    return /^(?:cf\.|external-)?preview\.redd\.it$/i.test(u.hostname) && u.searchParams.get('format') === 'mp4';
  } catch (_) { return false; }
}
const _gifVideo = src => `<video class="md-gif-video" src="${src}" autoplay loop muted playsinline preload="none"></video>`;

let _markedReady = false;
function _isImagePath(href) {
  let path;
  try { path = new URL(href, 'http://x').pathname; } catch (_) { return false; }
  return /\.(jpe?g|gif|png|webp|avif)$/i.test(path);
}

function _initMarked() {
  if (_markedReady) return;
  _markedReady = true;
  const r = new marked.Renderer();
  const _img  = r.image.bind(r);
  const _link = r.link.bind(r);
  // "Link instead of embedding" setting: unproxied inline media becomes a plain link.
  const _asLink = (url, label) => (settings.linkExternalMedia && !isLocalUrl(url))
    ? `<a class="md-media-link" href="${escHtml(realMediaUrl(url))}" target="_blank" rel="noopener noreferrer">${label} ↗</a>` : null;
  r.image = (href, title, text) => {
    if (href?.startsWith('giphy|')) {
      const src = proxyMedia(`https://media.giphy.com/media/${href.slice(6).split('|')[0]}/giphy.gif`);
      return _asLink(src, 'gif') ?? `<img class="gif-anim-img" src="${src}" alt="${text||'gif'}" loading="lazy">`;
    }
    if (href?.startsWith('redgifs|')) return `<div class="md-gif-embed redgifs-wrap" data-rgid="${href.slice(8)}"><div class="rg-loading"></div></div>`;
    if (href?.startsWith('redditvid|')) {
      const rawBase = `https://v.redd.it/${href.slice(10)}`;
      const base = proxyMedia(rawBase);
      const link = _asLink(base, 'video');
      if (link) return link;
      const hls = proxyHls(`${rawBase}/HLSPlaylist.m3u8`);
      return `<div class="md-video-embed post-video" data-hls="${hls}" data-src="${base}/DASH_480.mp4" data-audio="${base}/DASH_audio.mp4"><video controls preload="metadata" playsinline muted></video></div>`;
    }
    href = unwrapRedditMedia(href);
    const mp4 = isMp4Preview(href);
    try {
      const h = new URL(href).hostname;
      if (h === 'preview.redd.it' || h === 'cf.preview.redd.it' || h === 'external-preview.redd.it')
        href = `${BASE}/api/img?url=${encodeURIComponent(href)}`;
      else
        href = proxyMedia(href);
    } catch (_) {}
    return _asLink(href, escHtml(text || 'image')) ?? (mp4 ? _gifVideo(href) : _img(href, title, text));
  };
  r.link = (href, title, text) => {
    href = href && unwrapRedditMedia(href);
    const decodedText = text ? text.replace(/&amp;/g, '&') : text;
    const proxied = href && ((href.includes('preview.redd.it') || href.includes('external-preview.redd.it'))
      ? `${BASE}/api/img?url=${encodeURIComponent(href)}` : proxyMedia(href));
    // Unproxied image links stay plain links under the "link instead of embedding" setting.
    // Only the path counts: a search link like "?url=https://i.redd.it/x.jpeg" is not an image.
    if (href && _isImagePath(href) && !(settings.linkExternalMedia && !isLocalUrl(proxied))) {
      const img = isMp4Preview(href) ? _gifVideo(proxied)
        : `<a href="${proxied}" target="_blank" rel="noopener"><img src="${proxied}" alt="" loading="lazy"></a>`;
      if (decodedText && decodedText !== href)
        return `<span class="md-img-block">${img}<span class="md-img-caption">${text}</span></span>`;
      return img;
    }
    const base = _link(href, title, text) || '';
    // Relative links and reddit.com links are intercepted by the SPA router — no _blank
    if (!href || !/^https?:\/\//i.test(href) || /reddit\.com\//i.test(href))
      return base;
    return base.replace('<a ', '<a target="_blank" rel="noopener" ');
  };
  marked.use({ renderer: r, breaks: true, gfm: true });
}

// Comments often just paste reddit's video player URL as plain text (no real embed
// metadata is exposed for comments, unlike posts) — rewrite it into a video embed.
function embedRedditCommentVideos(text) {
  return text.replace(
    /(`[^`]*`|\[[^\]]*\]\([^)]*\))|https?:\/\/(?:www\.)?reddit\.com\/link\/[A-Za-z0-9_]+\/video\/([A-Za-z0-9_]+)\/?(?:player)?\/?/gi,
    (m, skip, vid) => skip ? skip : `![](redditvid|${vid})`);
}

// Names may carry Reddit's escaped underscores ("u/foo\_bar"); match them and drop the backslashes.
function linkifyReddit(text) {
  const plain = s => s.replace(/\\_/g, '_');
  return text
    .replace(/(`[^`]*`|\[[^\]]*\]\([^\)]*\))|(?<![\w/])(\/?)r\/((?:[A-Za-z0-9_]|\\_)+(?:\/comments\/[A-Za-z0-9_]+)?)/g,
      (m, skip, slash, sub) => skip ? skip : `[r/${plain(sub)}](${BASE}/r/${plain(sub)})`)
    .replace(/(`[^`]*`|\[[^\]]*\]\([^\)]*\))|(?<![\w/])(\/?)u\/((?:[A-Za-z0-9_-]|\\_)+)/g,
      (m, skip, slash, user) => skip ? skip : `[u/${plain(user)}](${BASE}/user/${plain(user)})`);
}

// Kept so callers' await points (and their stale-navigation checks) stay as they were.
export function waitForMdLibs() { return Promise.resolve(); }

// Nests chained bare-caret superscripts (^a^b^c -> a<sup>b<sup>c</sup></sup>), matching Reddit's scoping.
function _nestSup(chain) {
  const parts = chain.split('^');
  let html = parts[parts.length - 1];
  for (let i = parts.length - 2; i >= 0; i--) html = `${parts[i]}<sup>${html}</sup>`;
  return html;
}

const _CODE_SKIP = '```[\\s\\S]*?```|`[^`]*`';

// Reddit escapes underscores in raw markdown (e.g. "foo\_bar") to stop them
// triggering italics. Marked unescapes this within [text](url) links, but not
// inside bare autolinked URLs — so bare-URL underscores stay literally
// backslash-escaped in the output. Strip those escapes before parsing.
function unescapeBareUrlUnderscores(text) {
  return text.replace(new RegExp(`(${_CODE_SKIP})|(https?:\\/\\/\\S+)`, 'g'),
    (m, skip, url) => skip ? skip : url.replace(/\\_/g, '_'));
}

// Reddit's rich-text editor escapes a ">" typed at the start of a line, so a
// quote the author meant ("\>text") shows on Reddit as a literal ">". Render it
// as the quote it was meant to be; "\>!" stays literal (it isn't a spoiler).
function unescapeLineQuotes(text) {
  // Reddit ends such a quote at the line break; markdown would otherwise pull the
  // following lines in as lazy continuation, so close it with a blank line.
  return text.replace(new RegExp(`(${_CODE_SKIP})|^( {0,3})\\\\>(?!!)([^\\n]*)(\\n(?![ \\t]*(?:\\n|$)| {0,3}\\\\?>))?`, 'gm'),
    (m, skip, indent, rest, nl) => skip ? skip : `${indent}>${rest}${nl ? '\n\n' : ''}`);
}

export function renderMd(text) {
  if (!text) return '';
  _initMarked();
  // An escaped "\>!" is literal text on Reddit, not a spoiler opener.
  const processed = embedRedditCommentVideos(linkifyReddit(unescapeLineQuotes(unescapeBareUrlUnderscores(text))))
    .replace(new RegExp(`(${_CODE_SKIP})|(?<!\\\\)>!([\\s\\S]*?)(?:!<|$)`, 'g'), (m, skip, inner) =>
      skip ? skip : `<span class="spoiler" role="button" tabindex="0">${inner}</span>`)
    // Backslash-escaped carets (e.g. "\^\^") are left alone so marked's own escape
    // handling renders them as literal "^" instead of us mangling them into broken tags.
    .replace(new RegExp(`(${_CODE_SKIP})|(?<!\\\\)\\^\\(([^)]*)\\)`, 'g'), (m, skip, inner) => skip ? skip : `<sup>${inner}</sup>`)
    .replace(new RegExp(`(${_CODE_SKIP})|(?<!\\\\)\\^(\\S+)`, 'g'), (m, skip, inner) => {
      if (skip) return skip;
      // Bare carets with nothing to superscript (e.g. trailing "^^") render literally, matching Reddit.
      if (/^\^*$/.test(inner)) return m;
      return `<sup>${_nestSup(inner)}</sup>`;
    });
  return DOMPurify.sanitize(marked.parse(processed), { ADD_TAGS: ['span'], ADD_ATTR: ['class', 'tabindex', 'role'] });
}

// ── Crosspost embed ───────────────────────────────────────────────────────────
function renderCrosspostEmbed(orig, full=false, headerHtml=null) {
  const sub  = escHtml(orig.subreddit || '');
  const id   = escHtml(orig.id || '');
  const nav  = `/r/${sub}/comments/${id}`;
  const mediaHtml = orig.id ? (full ? mediaHtmlFull(orig) : mediaHtmlCard(orig)) : '';
  const excerptHtml = orig.selftext?.trim()
    ? `<div class="xp-excerpt md${full ? ' xp-excerpt-full' : ''}">${renderMd(orig.selftext)}</div>` : '';
  const header = headerHtml || `↪ crossposted from <a href="${BASE}/r/${sub}" data-nav="/r/${sub}">r/${sub}</a>`;
  const title  = orig.title || (headerHtml ? 'View post' : '');
  return `<div class="crosspost-embed${full ? ' crosspost-embed-full' : ''}">
    <div class="crosspost-embed-header">${header}</div>
    <a class="crosspost-embed-title" href="${escHtml(nav)}" data-nav="${escHtml(nav)}">${escHtml(title)}</a>
    ${mediaHtml}${excerptHtml}
  </div>`;
}

export function renderCrosspostFull(orig) { return renderCrosspostEmbed(orig, true); }

// ── Link-to-post embed (plain link posts pointing at another Reddit post) ──────
function renderLinkedPostEmbed(linked, full=false) {
  const sub    = escHtml(linked.subreddit || '');
  const header = `↪ links to a post in <a href="${BASE}/r/${sub}" data-nav="/r/${sub}">r/${sub}</a>`;
  return renderCrosspostEmbed(linked, full, header);
}

export function renderLinkedPostFull(linked) { return renderLinkedPostEmbed(linked, true); }

// Video posts get a play badge on their compact/minimal thumbnail, like the gallery count badge.
function _isVideoPost(m) {
  return !!(m.is_video || m.youtube_id || m.tiktok_id || m.redgifs_id || m.streamable_id || (m.gif_url && m.gif_is_video));
}
const VIDEO_BADGE = '<span class="gallery-badge video-badge" aria-label="video"><svg width="12" height="12" viewBox="0 0 16 16" fill="#fff" aria-hidden="true"><path d="M4 2.5v11l9-5.5z"/></svg>video</span>';

// ── Compact mode row ─────────────────────────────────────────────────────────
function _compactThumbSrc(m) {
  const src = (m.gallery?.[0] && galleryMini(m.gallery[0])) ?? m.thumb_url ?? m.preview_img ?? null;
  // Under "link instead of embedding", fall back to a proxied thumbnail or none.
  if (src && settings.linkExternalMedia && !isLocalUrl(src))
    return [m.thumb_url, m.preview_img].find(isLocalUrl) ?? null;
  return src;
}

function _compactHasMedia(m) {
  const isImageDomain = m.domain && (m.domain === 'i.redd.it' || m.domain === 'i.imgur.com' || /^i\.\w/.test(m.domain));
  return !m.is_self && (m.is_video || m.youtube_id || m.tiktok_id || m.redgifs_id || m.imgur_album_id || m.streamable_id || m.embed_url || m.gif_url || m.gallery?.length > 0 || isImageDomain);
}

// In minimal mode only show thumbnails for posts whose content IS an image/gallery.
// Videos, embeds, and link posts skip the thumb entirely.
function _isNativeImage(m) {
  const isImageDomain = m.domain && (m.domain === 'i.redd.it' || m.domain === 'i.imgur.com' || /^i\.\w/.test(m.domain));
  return !!(m.gallery?.length > 0 || isImageDomain || (m.gif_url && !m.gif_is_video));
}


// A thumb qualifies for opening straight into the lightbox (rather than
// navigating to postview) only when it's a single static image — multi-image
// galleries and video/embeds need the postview UI to actually view them.
function _isSingleStaticImage(m) {
  if (m.is_video || m.youtube_id || m.tiktok_id || m.redgifs_id || m.imgur_album_id || m.streamable_id || m.embed_url) return false;
  if (m.gif_url && m.gif_is_video) return false;
  if (m.gallery?.length > 1) return false;
  const isImageDomain = m.domain && (m.domain === 'i.redd.it' || m.domain === 'i.imgur.com' || /^i\.\w/.test(m.domain));
  return !!(m.gallery?.length === 1 || isImageDomain || (m.gif_url && !m.gif_is_video));
}

// Under "link instead of embedding", only open the lightbox when every image in it is proxied.
function _lightboxOk(m) {
  if (!settings.linkExternalMedia) return true;
  return m.gallery?.length > 1 ? m.gallery.every(g => isLocalUrl(g.url)) : isLocalUrl(_fullImgSrc(m));
}

// A video thumb opens in the lightbox when the file plays directly: Reddit's own
// video (HLS plus separate audio) or a gif served as a video file.
function _videoLightbox(m) {
  let v = null;
  if (m.is_video && (m.hls_url || m.video_url)) v = { hls: m.hls_url || '', src: m.video_url || '', audio: m.audio_url || '' };
  else if (m.redgifs_id) v = { rgid: m.redgifs_id, hls: m.redgifs_fallback_hls || '', src: m.redgifs_fallback_url || '' };
  else if (m.gif_url && m.gif_is_video) v = { src: m.gif_url };
  if (!v || (settings.linkExternalMedia && ![v.hls, v.src].filter(Boolean).every(isLocalUrl))) return null;
  return escHtml(JSON.stringify(v));
}

function _fullImgSrc(m) {
  if (m.gallery?.length === 1) return m.gallery[0].url;
  if (m.gif_url && !m.gif_is_video) return m.gif_url;
  return m.url || _compactThumbSrc(m);
}

// Reddit galleries only ever contain static images (see media_detection.py),
// so any multi-image gallery can open straight into the lightbox too.
function _galleryUrls(m) {
  return m.gallery.map(g => g.url);
}

function _isVReddIt(url) {
  try { return new URL(realMediaUrl(url)).hostname === 'v.redd.it'; } catch { return false; }
}

// A compact thumbnail's image, behind spoiler/NSFW veils when the post has them.
function _veiledThumb(p, imgSrc) {
  let html = `<img src="${escHtml(imgSrc)}" loading="lazy" alt="" data-onerror="remove-parent">`;
  if (p.is_spoiler) html = veilWrap('spoiler', html, 'thumb');
  if (p.over_18) html = veilWrap('nsfw', html, 'thumb');
  return html;
}

// Link-post thumbnail slot that media-loaders fills with the page's og:image.
const _ogPlaceholder = (url, nsfw) =>
  `<a class="post-compact-thumb og-placeholder" href="${escHtml(url)}" target="_blank" rel="noopener" data-og-url="${escHtml(url)}" data-og-nsfw="${nsfw ? '1' : ''}"></a>`;

function _compactShell({ id, delay, visitedClass, nsfwAttr, metaTop, titleLink, footer }, thumbHtml) {
  return `
    <div class="post post-compact${visitedClass}"${nsfwAttr} data-post-id="${id}" style="animation-delay:${delay}ms">
      <div class="post-compact-left">
        <div class="post-header">
          ${metaTop}
          ${titleLink}
        </div>
        ${footer}
      </div>
      ${thumbHtml}
    </div>`;
}

function renderCompactRow(p, { sub, id, delay, visitedClass, nsfwAttr, metaTop, titleLink, footer }) {
  const mediaSrc = p.crosspost_from || p;
  const galleryCount = mediaSrc.gallery?.length > 1 ? mediaSrc.gallery.length : 0;
  const imgSrc = settings.layout === 'minimal' ? (_isNativeImage(mediaSrc) || _videoLightbox(mediaSrc) ? _compactThumbSrc(mediaSrc) : null) : _compactThumbSrc(mediaSrc);
  const postNav = `/r/${sub}/comments/${id}`;
  let thumbHtml = '';
  if (imgSrc) {
    const thumbContent = _veiledThumb(p, imgSrc);
    const galleryBadge = (galleryCount ? `<span class="gallery-badge"><svg width="14" height="14" viewBox="0 0 16 16" fill="none"><rect x="4.5" y="4.5" width="9" height="9" rx="1.3" stroke="#fff" stroke-width="1.3"/><path d="M2.5 11.5v-7a2 2 0 0 1 2-2h7" stroke="#fff" stroke-width="1.3" stroke-linecap="round"/></svg>${galleryCount}</span>` : '') + (_isVideoPost(mediaSrc) ? VIDEO_BADGE : '');
    if (_isSingleStaticImage(mediaSrc) && _lightboxOk(mediaSrc)) {
      thumbHtml = `<a class="post-compact-thumb thumb-lightbox" href="${postNav}" data-nav="${postNav}" data-lightbox="${escHtml(_fullImgSrc(mediaSrc))}">${thumbContent}</a>`;
    } else if (_videoLightbox(mediaSrc)) {
      thumbHtml = `<a class="post-compact-thumb thumb-lightbox" href="${postNav}" data-nav="${postNav}" data-video="${_videoLightbox(mediaSrc)}">${thumbContent}${galleryBadge}</a>`;
    } else if (mediaSrc.gallery?.length > 1 && _lightboxOk(mediaSrc)) {
      thumbHtml = `<a class="post-compact-thumb thumb-lightbox" href="${postNav}" data-nav="${postNav}" data-lightbox="${escHtml(mediaSrc.gallery[0].url)}" data-gallery="${escHtml(JSON.stringify(_galleryUrls(mediaSrc)))}">${thumbContent}${galleryBadge}</a>`;
    } else {
      thumbHtml = _compactHasMedia(mediaSrc) && !linksOutMedia(mediaSrc)
        ? `<a class="post-compact-thumb" href="${postNav}" data-nav="${postNav}">${thumbContent}${galleryBadge}</a>`
        : `<a class="post-compact-thumb" href="${escHtml(linksOutMedia(mediaSrc) ? mediaLinkHref(mediaSrc) : mediaSrc.url)}" target="_blank" rel="noopener">${thumbContent}${galleryBadge}</a>`;
    }
  } else if (!mediaSrc.is_self && mediaSrc.url && /^https?:\/\//.test(mediaSrc.url) && settings.layout !== 'minimal' && !_isVReddIt(mediaSrc.url)) {
    thumbHtml = _ogPlaceholder(mediaSrc.url, p.over_18);
  }
  return _compactShell({ id, delay, visitedClass, nsfwAttr, metaTop, titleLink, footer }, thumbHtml);
}

// ── Minimal mode row (old-reddit style flat list) ─────────────────────────────
function renderMinimalRow(p, { sub, id, visitedClass, nsfwAttr, showSub }) {
  const mediaSrc = p.crosspost_from || p;
  const postNav  = `/r/${sub}/comments/${id}`;
  const author   = escHtml(p.author);

  let thumbHtml = '';
  if (_isNativeImage(mediaSrc) || _videoLightbox(mediaSrc)) {
    const imgSrc = _compactThumbSrc(mediaSrc);
    if (imgSrc) {
      const galleryCount = mediaSrc.gallery?.length > 1 ? mediaSrc.gallery.length : 0;
      let thumbContent = `<img src="${escHtml(imgSrc)}" loading="lazy" alt="" data-onerror="remove-parent">`;
      if (p.is_spoiler) thumbContent = veilWrap('spoiler', thumbContent, 'thumb');
      if (p.over_18)    thumbContent = veilWrap('nsfw', thumbContent, 'thumb');
      const galleryBadge = (galleryCount ? `<span class="gallery-badge"><svg width="14" height="14" viewBox="0 0 16 16" fill="none"><rect x="4.5" y="4.5" width="9" height="9" rx="1.3" stroke="#fff" stroke-width="1.3"/><path d="M2.5 11.5v-7a2 2 0 0 1 2-2h7" stroke="#fff" stroke-width="1.3" stroke-linecap="round"/></svg>${galleryCount}</span>` : '') + (_isVideoPost(mediaSrc) ? VIDEO_BADGE : '');
      thumbHtml = _videoLightbox(mediaSrc)
        ? `<a class="min-thumb thumb-lightbox" href="${postNav}" data-nav="${postNav}" data-video="${_videoLightbox(mediaSrc)}">${thumbContent}${galleryBadge}</a>`
        : _isSingleStaticImage(mediaSrc) && _lightboxOk(mediaSrc)
        ? `<a class="min-thumb thumb-lightbox" href="${postNav}" data-nav="${postNav}" data-lightbox="${escHtml(_fullImgSrc(mediaSrc))}">${thumbContent}</a>`
        : mediaSrc.gallery?.length > 1 && _lightboxOk(mediaSrc)
        ? `<a class="min-thumb thumb-lightbox" href="${postNav}" data-nav="${postNav}" data-lightbox="${escHtml(mediaSrc.gallery[0].url)}" data-gallery="${escHtml(JSON.stringify(_galleryUrls(mediaSrc)))}">${thumbContent}${galleryBadge}</a>`
        : `<a class="min-thumb" href="${postNav}" data-nav="${postNav}">${thumbContent}${galleryBadge}</a>`;
    }
  }

  let badges = '';
  if (p.is_stickied) badges += `<span class="badge badge-sticky">📌</span>`;
  if (p.over_18)     badges += `<span class="nsfw-tag">nsfw</span>`;
  if (p.is_spoiler)  badges += `<span class="badge badge-spoiler">spoiler</span>`;
  if (p.locked)      badges += `<span class="badge badge-locked">locked</span>`;
  if (p.is_oc)       badges += `<span class="badge badge-oc">oc</span>`;
  if (p.poll)        badges += `<span class="badge badge-poll">poll</span>`;
  const flairHtml  = renderFlair(p, true);
  const titleExtra = (p.is_self ? ' min-title-self' : '');
  const domainHtml = linksOutMedia(p) ? `<span class="min-domain">(${escHtml(shortDomain(mediaLinkDomain(p)))})</span>`
    : !p.is_self && p.domain && !p.domain.startsWith('self.') && !p.domain.endsWith('redd.it')
    ? `<span class="min-domain">(${escHtml(shortDomain(p.domain))})</span>` : '';
  const editedHtml = p.edited_utc ? ` <span class="edited-mark" title="edited ${fmtDate(p.edited_utc)}">*edited</span>` : '';
  const subLink    = showSub ? `<a class="min-sub" href="${BASE}/r/${sub}" data-nav="/r/${sub}">r/${sub}</a> · ` : '';

  return `
    <div class="post post-minimal${visitedClass}"${nsfwAttr} data-post-id="${id}">
      <div class="min-score"><svg width="8" height="6" viewBox="0 0 10 7" fill="none" aria-hidden="true"><path d="M5 1L9 6H1L5 1Z" style="fill:var(--up)"/></svg>${fmtNum(p.score)}</div>
      <div class="min-body">
        <div class="min-title-row">${badges}<a class="min-title${titleExtra}" href="${postNav}" data-nav="${postNav}">${escHtml(p.title)}</a>${domainHtml ? ' '+domainHtml : ''}${flairHtml ? ' '+flairHtml : ''}</div>
        <div class="min-meta">${subLink}${userLink(p.author, 'min-author', 'u/')}${renderDistinguished(p) ? ' ' + renderDistinguished(p) : ''} · ${timeTag(p.created_utc)}${editedHtml}${renderAwards(p.awards)} · <a class="min-comments" href="${postNav}" data-nav="${postNav}">${fmtNum(p.num_comments)} comments</a> · <button class="share-btn" data-share="${postNav}" title="Copy link">share</button> · ${saveBtnHtml(p, { minimal: true })}</div>
      </div>
      ${thumbHtml}
    </div>`;
}

// ── Post card ─────────────────────────────────────────────────────────────────
export function renderPost(p, idx, showSub=false) {
  if (isFiltered(p)) return '';
  rememberPost(p);
  const sub    = escHtml(p.subreddit);
  const author = escHtml(p.author);
  const id     = escHtml(p.id);
  const delay  = Math.min(idx*ANIM_DELAY_STEP, ANIM_DELAY_MAX);
  let tags = '';
  if (p.is_stickied) tags += `<span class="badge badge-sticky">📌 pinned</span>`;
  if (p.over_18)     tags += `<span class="nsfw-tag">nsfw</span>`;
  if (p.is_spoiler)  tags += `<span class="badge badge-spoiler">spoiler</span>`;
  if (p.locked)      tags += `<span class="badge badge-locked">locked</span>`;
  if (p.is_oc)       tags += `<span class="badge badge-oc">oc</span>`;
  if (p.poll)        tags += `<span class="badge badge-poll">poll</span>`;
  tags += renderFlair(p, true);
  const titleClass = 'post-title'+(p.is_self?' is-italic':'');
  const isGalleryUrl = p.url && p.url.includes('/gallery/');
  // Media the "don't embed" setting links out is presented like an article link.
  const linksOut = linksOutMedia(p);
  const extHref = linksOut ? mediaLinkHref(p) : p.url;
  const extDomain = linksOut ? mediaLinkDomain(p) : p.domain;
  const domainHtml = linksOut || (!p.is_self && p.domain && !p.domain.startsWith('self.') && !p.domain.endsWith('redd.it') && !_isVReddIt(p.url) && !isGalleryUrl) ? `<a class="ext-link" href="${escHtml(extHref)}" target="_blank" rel="noopener" title="${escHtml(extDomain)}"><svg width="9" height="9" viewBox="0 0 12 12" fill="none"><path d="M7 1h4m0 0v4m0-4L5.5 6.5M1 3h3.5M1 9h10M1 6h1.5" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/></svg><span data-short="${escHtml(domainName(extDomain))}">${escHtml(extDomain)}</span></a>` : '';
  const subHtml = showSub ? `<a class="post-sub-link" href="${BASE}/r/${sub}" data-nav="/r/${sub}">r/${sub}</a>` : '';
  const metaTop = (subHtml || tags) ? `<div class="post-meta-top">${subHtml}${tags}</div>` : '';
  const titleLink = `<a class="${titleClass}" href="${BASE}/r/${sub}/comments/${id}" data-nav="/r/${sub}/comments/${id}">${escHtml(p.title)}</a>`;
  const editedHtml = p.edited_utc ? `<span class="edited-mark" title="edited ${fmtDate(p.edited_utc)}">*edited</span>` : '';
  const footer = `
      <div class="post-footer">
        <div class="footer-left">
          <div class="score-block">
            ${votingEnabled()
              ? voteCtlHtml('t3_' + id, p.likes, p.score, `<span class="score-num vote-score">${fmtNum(p.score)}</span>`)
              : `<svg width="11" height="11" viewBox="0 0 12 12" fill="none" aria-hidden="true"><path d="M6 1L9 5H3L6 1Z" style="fill:var(--up)"/></svg>
            <span class="score-num">${fmtNum(p.score)}</span>`}
            <div class="ratio-bar" role="img" aria-label="${p.upvote_ratio}% upvoted" title="${p.upvote_ratio}% upvoted"><div class="ratio-fill" style="width:${p.upvote_ratio}%"></div></div>
          </div>
          ${userLink(p.author, 'post-author', 'u/')}${renderDistinguished(p)}
          <span class="meta-item">${timeTag(p.created_utc)}${editedHtml ? ' '+editedHtml : ''}</span>
          ${renderAwards(p.awards)}
        </div>
        <div class="footer-right">
          ${domainHtml}
          <a class="comments-link" href="${BASE}/r/${sub}/comments/${id}" data-nav="/r/${sub}/comments/${id}">
            <svg width="11" height="11" viewBox="0 0 16 16" fill="none"><path d="M14 8c0 3.314-2.686 6-6 6a6.03 6.03 0 0 1-2.83-.706L2 14l.706-3.17A6.03 6.03 0 0 1 2 8c0-3.314 2.686-6 6-6s6 2.686 6 6Z" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/></svg>
            ${fmtNum(p.num_comments)} comments
          </a>
          <button class="share-btn" data-share="/r/${sub}/comments/${id}" title="Copy link" aria-label="Copy link">
            ${SHARE_ICON}
          </button>
          ${saveBtnHtml(p)}
        </div>
      </div>`;

  const nsfwAttr = p.over_18 ? ' data-nsfw="1"' : '';
  const visitedClass = isVisited(p.id) ? ' post-visited' : '';

  if (settings.layout === 'minimal') {
    return renderMinimalRow(p, { sub, id, visitedClass, nsfwAttr, showSub });
  }

  if (settings.layout === 'compact') {
    return renderCompactRow(p, { sub, id, delay, visitedClass, nsfwAttr, metaTop, titleLink, footer });
  }

  if (p.crosspost_from || p.linked_post) {
    return `
    <div class="post${visitedClass}"${nsfwAttr} data-post-id="${id}" style="animation-delay:${delay}ms">
      <div class="post-header">
        ${metaTop}
        ${titleLink}
      </div>
      ${p.crosspost_from ? renderCrosspostEmbed(p.crosspost_from) : renderLinkedPostEmbed(p.linked_post)}
      ${footer}
    </div>`;
  }

  const isImageDomain = p.domain && (p.domain === 'i.redd.it' || p.domain === 'i.imgur.com' || /^i\.\w/.test(p.domain));
  const isCompact = linksOut || (!p.is_self && !p.is_video && !p.youtube_id && !p.tiktok_id && !p.redgifs_id && !p.imgur_album_id && !p.streamable_id && !p.embed_url && !p.gif_url && !(p.gallery?.length > 1) && !isImageDomain);
  if (isCompact) {
    const imgSrc = linksOut ? _compactThumbSrc(p) : ((p.gallery?.[0] && galleryMini(p.gallery[0])) ?? p.thumb_url ?? p.preview_img ?? null);
    let thumbHtml = '';
    if (imgSrc) {
      thumbHtml = `<a class="post-compact-thumb" href="${escHtml(extHref)}" target="_blank" rel="noopener">${_veiledThumb(p, imgSrc)}</a>`;
    } else if (!linksOut && p.url && /^https?:\/\//.test(p.url) && settings.layout !== 'minimal' && !_isVReddIt(p.url)) {
      thumbHtml = _ogPlaceholder(p.url, p.over_18);
    }
    return _compactShell({ id, delay, visitedClass, nsfwAttr, metaTop, titleLink, footer }, thumbHtml);
  }

  // Render the markdown exactly as the post view does; selftext_html is only used when
  // selftext is flattened card text rather than markdown (home feed's shreddit HTML).
  const excerptContent = p.selftext_plain && p.selftext_html
    ? DOMPurify.sanitize(p.selftext_html, { ADD_TAGS: ['span'], ADD_ATTR: ['class', 'tabindex', 'role'] })
    : p.selftext?.trim() ? renderMd(p.selftext) : '';
  const excerptInner = excerptContent ? `<div class="post-excerpt"><div class="md">${excerptContent}</div></div>` : '';
  let excerptHtml = excerptInner;
  if (excerptContent && p.is_spoiler) excerptHtml = veilWrap('spoiler', excerptHtml);
  if (excerptContent && p.over_18) excerptHtml = veilWrap('nsfw', excerptHtml, 'text');
  return `
    <div class="post${visitedClass}"${nsfwAttr} data-post-id="${id}" style="animation-delay:${delay}ms">
      <div class="post-header">
        ${metaTop}
        ${titleLink}
      </div>
      ${mediaHtmlCard(p)}
      ${excerptHtml}
      ${footer}
    </div>`;
}

// ── Comment tree ─────────────────────────────────────────────────────────────
export function renderCommentTree(comments, depth=0, sub='', postId='', postAuthor='') {
  return comments.map(c => {
    c = withRestored(c);
    if (c.kind === 'more') {
      if (!c.children?.length) return '';
      const ids = c.children.slice(0, 100).join(',');
      const label = c.count > 0 ? `Load ${c.count} more comment${c.count !== 1 ? 's' : ''}` : 'Load more comments';
      return `<div class="more-comments-wrap" data-depth="${depth}">
        <button class="load-more-btn" data-sub="${escHtml(sub)}" data-post="${escHtml(postId)}" data-ids="${escHtml(ids)}" data-depth="${depth}">${label}</button>
      </div>`;
    }

    const isDeleted = !c.body || c.body==='[deleted]' || c.body==='[removed]';
    const isStickied = c.stickied;
    const isOP    = postAuthor && postAuthor !== '[deleted]' && (!isDeleted || c.restored) && c.author === postAuthor;
    const isMod   = c.distinguished === 'moderator';
    const permalinkHref = `/r/${escHtml(sub)}/comments/${escHtml(postId)}/_/${escHtml(c.id)}`;

    let repliesHtml = '';
    if (c.replies?.length) {
      if (depth >= THREAD_MAX_DEPTH) {
        const href = `/r/${escHtml(sub)}/comments/${escHtml(postId)}/_/${escHtml(c.id)}`;
        repliesHtml = `<div class="comment-replies"><a class="continue-thread" href="${href}" data-nav="${href}">Continue thread →</a></div>`;
      } else {
        repliesHtml = `<div class="comment-replies">${renderCommentTree(c.replies, depth+1, sub, postId, postAuthor)}</div>`;
      }
    }

    return `<div class="comment${isDeleted?' comment-deleted':''}${c.restored?' comment-restored':''}${c.is_bot?' collapsed':''}${isStickied?' comment-stickied':''}" data-depth="${depth}">
      <div class="comment-header">
        <button class="comment-collapse" aria-label="${c.is_bot?'Expand':'Collapse'} comment" aria-expanded="${!c.is_bot}">${c.is_bot?'+':'−'}</button>
        ${!isDeleted && settings.showAvatars && settings.layout !== 'minimal' ? (
          'author_icon' in c
            ? (c.author_icon ? `<img class="comment-avatar" src="${escHtml(c.author_icon)}" alt="" loading="lazy">` : '')
            : `<img class="comment-avatar comment-avatar-lazy" data-author="${escHtml(c.author)}" alt="">`
        ) : ''}
        ${userLink(c.author, `comment-author${isMod?' is-mod':''}`)}
        ${renderDistinguished(c)}
        ${c.is_app ? '<span class="comment-bot">BOT</span>'       : ''}
        ${isOP       ? '<span class="comment-op">OP</span>'         : ''}
        ${isStickied ? '<span class="badge badge-sticky">📌 stickied</span>' : ''}
        ${renderAuthorFlair(c)}
        ${votingEnabled()
          ? voteCtlHtml('t1_' + c.id, c.likes, c.score, c.score_hidden ? '' : `<span class="vote-score">${fmtNum(c.score)}</span>`, 'comment-score')
          : c.score_hidden ? '' : `<span class="comment-score">▲ ${fmtNum(c.score)}</span>`}
        <a class="comment-time" href="${permalinkHref}" data-nav="${permalinkHref}" >${timeTag(c.created_utc)}</a>${c.edited_utc ? ' <span class="edited-mark">*edited</span>' + (isDeleted ? '' : originalBtnHtml('comment', c.id, c.body)) : ''}
        ${isDeleted ? '' : translateBtnHtml(c.lang)}
        ${isDeleted || c.author === '[deleted]' ? restoreBtnHtml(c.id) : ''}
        ${c.restored ? ARCHIVED_MARK : ''}
        ${renderAwards(c.awards)}
        ${depth ? '' : `<a class="comment-reddit" href="https://www.reddit.com${permalinkHref}" target="_blank" rel="noopener" title="Open thread on Reddit">↗ reddit</a>`}
      </div>
      <div class="comment-body md">${isDeleted?'<em>[deleted]</em>':renderMd(c.body)}</div>
      ${isDeleted ? '' : commentActionsHtml(c.id)}
      ${repliesHtml}
    </div>`;
  }).join('');
}

// ── User / community / user cards ────────────────────────────────────────────
export function renderUserCommentCard(c, idx) {
  const delay = Math.min(idx*ANIM_DELAY_STEP, ANIM_DELAY_MAX);
  const postPath = `/r/${escHtml(c.subreddit)}/comments/${escHtml(c.link_id)}`;
  const commentPath = `${postPath}/_/${escHtml(c.id)}`;
  return `<div class="user-comment-card" tabindex="0" role="button" data-nav="${commentPath}" style="animation-delay:${delay}ms">
    <div class="ucc-context">
      <span>in <a href="${BASE}/r/${escHtml(c.subreddit)}" data-nav="/r/${escHtml(c.subreddit)}">r/${escHtml(c.subreddit)}</a></span>
      <span>·</span>
      <a href="${postPath}" data-nav="${postPath}" style="max-width:300px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${escHtml(c.link_title)}</a>
    </div>
    <div class="ucc-body md">${renderMd(c.body)}</div>
    <div class="ucc-footer">
      <span class="ucc-score">▲ ${fmtNum(c.score)}</span>
      ${timeTag(c.created_utc)}
    </div>
  </div>`;
}

export function renderCommunityCard(c, idx) {
  const delay = Math.min(idx*ANIM_DELAY_STEP, ANIM_DELAY_MAX);
  const letter = escHtml((c.name||'?')[0].toUpperCase());
  const iconHtml = c.icon
    ? `<img src="${escHtml(c.icon)}" alt="" data-onerror="fallback-letter" data-fallback="${letter}">`
    : `<span>${letter}</span>`;
  return `<div class="community-card" tabindex="0" role="button" style="animation-delay:${delay}ms" data-nav="/r/${escHtml(c.name)}">
    <div class="community-card-icon">${iconHtml}</div>
    <div class="community-card-body">
      <div class="community-card-name">r/${escHtml(c.name)}</div>
      ${c.title ? `<div class="community-card-title">${escHtml(c.title)}</div>` : ''}
      ${c.description ? `<div class="community-card-desc">${escHtml(c.description)}</div>` : ''}
      <div class="community-card-stats"><span>${fmtNum(c.subscribers||0)}</span> members${c.over_18 ? ' · <span style="color:#ff5050">nsfw</span>' : ''}</div>
    </div>
  </div>`;
}

export function renderUserCard(u, idx) {
  const delay = Math.min(idx*ANIM_DELAY_STEP, ANIM_DELAY_MAX);
  const letter = escHtml((u.name||'?')[0].toUpperCase());
  const iconHtml = u.icon
    ? `<img src="${escHtml(u.icon)}" alt="" data-onerror="fallback-letter" data-fallback="${letter}">`
    : `<span>${letter}</span>`;
  return `<a class="user-card" style="animation-delay:${delay}ms" href="${BASE}/user/${escHtml(u.name)}" data-nav="/user/${escHtml(u.name)}">
    <div class="user-card-icon">${iconHtml}</div>
    <div class="user-card-body">
      <div class="user-card-name">u/${escHtml(u.name)}</div>
      <div class="user-card-stats">
        ${u.karma_total != null ? `<span>${fmtNum(u.karma_total)}</span> karma` : `<span>${fmtNum(u.karma_post||0)}</span> post karma · <span>${fmtNum(u.karma_comment||0)}</span> comment karma`}
        ${u.created_utc ? ` · joined ${fmtDate(u.created_utc)}` : ''}
      </div>
    </div>
  </a>`;
}

export function renderLiveUpdate(u, isNew=false) {
  const body = u.body?.trim()
    ? `<div class="live-update-body md${u.stricken ? ' live-update-body-stricken' : ''}">${renderMd(u.body)}</div>`
    : '';
  return `<div class="live-update${u.stricken ? ' live-update-stricken' : ''}${isNew ? ' live-update-new' : ''}">
    <div class="live-update-meta">
      <span class="live-update-time" title="${new Date(u.created_utc * 1000).toISOString()}">${timeAgo(u.created_utc)}</span>
      <a class="live-update-author" href="${BASE}/user/${escHtml(u.author)}" data-user="${escHtml(u.author)}" data-nav="/user/${escHtml(u.author)}">u/${escHtml(u.author)}</a>
      ${u.stricken ? '<span class="live-update-retracted">retracted</span>' : ''}
    </div>
    ${body}
  </div>`;
}
