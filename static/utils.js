import { settings } from './settings.js';

export const SKELETON_COUNT        = 5;
export const ANIM_DELAY_STEP       = 40;
export const ANIM_DELAY_MAX        = 400;
export const AUTOCOMPLETE_DEBOUNCE = 280;
export const TOUCH_MOVE_THRESHOLD  = 10;
export const GALLERY_SWIPE_MIN     = 40;

// URL prefix when served under a subpath (<meta name="rdvwr-base">, e.g. "/rdvwr"), else "".
// Routes, data-nav and the router all use unprefixed app paths; BASE is added only where a
// path reaches the browser (fetch, pushState, href/src, window.open).
export const BASE = (document.querySelector('meta[name="rdvwr-base"]')?.content || '').replace(/\/$/, '');
export function appPath(p) { return BASE && typeof p === 'string' && p.startsWith('/') && !p.startsWith('//') ? BASE + p : p; }
export function stripBase(p) {
  if (!BASE) return p;
  if (p === BASE) return '/';
  return p.startsWith(BASE + '/') ? p.slice(BASE.length) : p;
}

// Opens a real reddit.com URL in a new tab. Tags the URL so the rdvwr browser
// extension's redirect-to-rdvwr logic (background.js) knows not to bounce
// this navigation straight back — otherwise clicking "open in reddit" from
// inside the app would just redirect back to the app. Uses a URL fragment
// (not a query param) so the tag stays client-side and is never sent to Reddit.
export function openOnReddit(href) {
  let target = href;
  try {
    const u = new URL(href);
    u.hash = 'rdvwr_bypass';
    target = u.toString();
  } catch {}
  window.open(target, '_blank', 'noopener');
}

// PROXY_MEDIA=1 on the server adds this meta tag; media URLs the frontend builds itself
// (markdown images, comment gifs/videos) then go through /api/m/ like the API's do.
const _PROXY_MEDIA = document.querySelector('meta[name="rdvwr-proxy-media"]')?.content === '1';
// Keep in sync with MEDIA_PROXY_HOSTS in routes/mediaproxy.py.
const _PROXY_HOSTS = new Set([
  'i.redd.it', 'v.redd.it', 'preview.redd.it', 'cf.preview.redd.it', 'external-preview.redd.it',
  'a.thumbs.redditmedia.com', 'b.thumbs.redditmedia.com', 'c.thumbs.redditmedia.com',
  'd.thumbs.redditmedia.com', 'e.thumbs.redditmedia.com',
  'styles.redditmedia.com', 'emoji.redditmedia.com', 'www.redditstatic.com',
  'i.reddituploads.com', 'reddit-uploaded-media.s3-accelerate.amazonaws.com',
  'i.imgur.com',
  'media.giphy.com', 'media0.giphy.com', 'media1.giphy.com', 'media2.giphy.com',
  'media3.giphy.com', 'media4.giphy.com', 'i.giphy.com',
]);
export function proxyMedia(url) {
  if (!_PROXY_MEDIA || !url) return url;
  try {
    const u = new URL(url);
    if (u.protocol === 'https:' && _PROXY_HOSTS.has(u.hostname)) return `${BASE}/api/m/${u.hostname}${u.pathname}${u.search}`;
  } catch {}
  return url;
}
// hls.js fetches playlists/segments via XHR, which the CSP's connect-src 'self' blocks
// for a direct cross-origin v.redd.it URL (unlike a plain <video src>, which only needs
// media-src) — so HLS URLs we build ourselves (comment-embedded reddit videos) must
// always go through /api/m/, unlike proxyMedia() above which is opt-in via PROXY_MEDIA.
// Mirrors proxy_hls() in media_detection.py, which the API's own hls_url fields go through.
const HLS_SUBS_QUERY = '?f=hd%2CsubsAll';
export function proxyHls(url) {
  if (!url) return url;
  try {
    const u = new URL(url);
    if (u.protocol === 'https:' && u.hostname === 'v.redd.it') {
      // Same as parsing/media_detection.proxy_hls: the master playlist asks for subtitles.
      const search = u.pathname.endsWith('/HLSPlaylist.m3u8') ? HLS_SUBS_QUERY : u.search;
      return `${BASE}/api/m/${u.hostname}${u.pathname}${search}`;
    }
  } catch {}
  return url;
}
// DIRECT_VIDEO=1 on the server adds this meta tag: video segments may then be fetched from
// v.redd.it itself. Playlists stay on /api/m/ (see proxy_hls). Returns null when not allowed,
// which includes visitors who asked for no third-party contact (`linkExternalMedia`).
const _DIRECT_VIDEO = document.querySelector('meta[name="rdvwr-direct-video"]')?.content === '1';
const _DIRECT_RE = /\/api\/m\/(v\.redd\.it\/[^?#]+\.(?:ts|mp4|m4s|aac))(?:[?#]|$)/;
export function directVideoUrl(url) {
  if (!_DIRECT_VIDEO || settings.linkExternalMedia) return null;
  const m = _DIRECT_RE.exec(url || '');
  return m && `https://${m[1]}`;
}
// Same-origin (proxied or local) URL — loading it never contacts a third party.
export function isLocalUrl(url) {
  return typeof url === 'string' && url.startsWith('/') && !url.startsWith('//');
}
// Inverse of the /api/img and /api/m/ proxies — the upstream URL, for host checks,
// filenames and the download endpoints. Accepts relative or absolute (img.src) forms.
export function realMediaUrl(url) {
  if (!url) return url;
  const path = stripBase(url.startsWith(location.origin + '/') ? url.slice(location.origin.length) : url);
  if (path.startsWith('/api/img?url=')) return decodeURIComponent(path.slice('/api/img?url='.length));
  const m = path.match(/^\/api\/m\/([^/]+)(\/.*)?$/);
  return m ? `https://${m[1]}${m[2] || '/'}` : url;
}

export function fmtNum(n) {
  if (n >= 1e6) return (n/1e6).toFixed(1)+'M';
  if (n >= 1e3) return (n/1e3).toFixed(1)+'K';
  return String(n);
}
export function timeAgo(utc) {
  const s = Math.round(Date.now()/1000 - utc);
  if (s < 60)       return `${s}s`;
  if (s < 3600)     return `${Math.floor(s/60)}m`;
  if (s < 86400)    return `${Math.floor(s/3600)}h`;
  if (s < 2592000)  return `${Math.floor(s/86400)}d`;
  if (s < 31536000) return `${Math.floor(s/2592000)}mo`;
  return `${Math.floor(s/31536000)}y`;
}
// A link to a user's profile; "[deleted]" has none, so it's plain text.
export function userLink(name, cls, prefix = '') {
  const n = escHtml(name);
  if (name === '[deleted]') return `<span class="${cls}">${prefix}${n}</span>`;
  return `<a class="${cls}" href="${BASE}/user/${n}" data-user="${n}" data-nav="/user/${n}">${prefix}${n}</a>`;
}
export function escHtml(s) {
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

// Delegated fallback handling for broken <img> loads, driven by a data-onerror
// attribute instead of an inline onerror="..." attribute — the CSP's script-src
// has no 'unsafe-inline', which blocks inline event-handler attributes outright.
// The 'error' event doesn't bubble, so this has to listen on the capture phase.
document.addEventListener('error', (e) => {
  const img = e.target;
  // Reddit's video copy of a gif didn't load: show the gif itself.
  if (img instanceof HTMLVideoElement && img.dataset.gifFile) {
    const gif = new Image();
    gif.alt = '';
    gif.dataset.onerror = 'no-media';
    gif.src = img.dataset.gifFile;
    img.parentElement?.classList.replace('post-video', 'post-media');
    img.replaceWith(gif);
    return;
  }
  if (!(img instanceof HTMLImageElement) || !img.dataset.onerror) return;
  switch (img.dataset.onerror) {
    case 'hide':          img.style.display = 'none'; break;
    case 'remove-parent': img.parentElement?.remove(); break;
    case 'no-media':      img.parentElement?.classList.add('no-media'); break;
    case 'fallback-letter': img.outerHTML = `<span>${img.dataset.fallback || '?'}</span>`; break;
  }
}, true);
export function fmtDate(utc) {
  return new Date(utc*1000).toLocaleDateString(undefined, {year:'numeric',month:'short',day:'numeric'});
}
export function fmtDateTime(utc) {
  return new Date(utc*1000).toLocaleString(undefined, {year:'numeric',month:'short',day:'numeric',hour:'numeric',minute:'2-digit'});
}
/** A <time> element for a post/comment timestamp: machine-readable date in the markup,
 *  full date as a tooltip, `text` (default: relative age) as its content. */
export function timeTag(utc, text = timeAgo(utc), cls = '') {
  const d = new Date(utc * 1000);
  const iso = Number.isNaN(d.getTime()) ? '' : d.toISOString();
  return `<time${cls ? ` class="${cls}"` : ''} datetime="${iso}" title="${fmtDateTime(utc)}">${text}</time>`;
}
export function setActiveButton(container, dataAttr, activeVal) {
  container.querySelectorAll(`[data-${dataAttr}]`).forEach(b =>
    b.classList.toggle('active', b.dataset[dataAttr] === activeVal)
  );
}

function isUsableBg(hex) {
  if (!hex || hex === 'transparent') return false;
  const m = hex.match(/^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i);
  if (!m) return false;
  const lum = 0.299*parseInt(m[1],16) + 0.587*parseInt(m[2],16) + 0.114*parseInt(m[3],16);
  return lum < 180;
}

export function renderFlair(p, clickable=false) {
  if (!p.flair && !p.flair_richtext?.length) return '';
  let inner = '';
  if (p.flair_type === 'richtext' && p.flair_richtext?.length) {
    inner = p.flair_richtext.map(part => {
      if (part.e === 'text')  return escHtml(part.t || '');
      if (part.e === 'emoji') return `<img class="flair-emoji" src="${escHtml(part.u)}" alt="${escHtml(part.a||'')}" loading="lazy">`;
      return '';
    }).join('');
  } else {
    inner = escHtml(p.flair);
  }
  const bg = isUsableBg(p.flair_bg) ? p.flair_bg : '';
  const style = bg ? ` style="background:${escHtml(bg)};color:${p.flair_tc==='light'?'#fff':'#1a1a1a'}"` : '';
  const cls = clickable && p.flair ? ' flair-clickable' : '';
  const dataAttr = clickable && p.flair ? ` data-flair="${escHtml(p.flair)}" data-sub="${escHtml(p.subreddit)}"` : '';
  return `<span class="flair${cls}"${style}${dataAttr}>${inner}</span>`;
}

export function renderAwards(awards) {
  if (!awards?.length || !settings.showAwards) return '';
  if (settings.layout === 'minimal') {
    const total = awards.reduce((n, a) => n + (a.count > 1 ? a.count : 1), 0);
    return `<span class="awards" title="${awards.map(a => escHtml(a.name)).join(', ')}">🏅${total}</span>`;
  }
  return `<span class="awards">${awards.map(a =>
    `<span class="award-item" title="${escHtml(a.name)}${a.count > 1 ? ' ×'+a.count : ''}">` +
    `<img src="${escHtml(a.icon)}" alt="${escHtml(a.name)}" loading="lazy" width="16" height="16">` +
    (a.count > 1 ? `<span class="award-count">${a.count}</span>` : '') +
    `</span>`
  ).join('')}</span>`;
}

// Reddit can supply dark text even for near-black author flair backgrounds.
// Keep its preferred color when readable, otherwise use the higher-contrast one.
function authorFlairColor(bg, preference) {
  const channels = bg.slice(1).match(/../g).map(h => {
    const v = parseInt(h, 16) / 255;
    return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  });
  const luminance = channels.reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
  const dark = (luminance + 0.05) / (0.010329823 + 0.05); // #1a1a1a
  const light = 1.05 / (luminance + 0.05);
  if (preference === 'light' && light >= 4.5) return '#fff';
  if (preference !== 'light' && dark >= 4.5) return '#1a1a1a';
  return light >= dark ? '#fff' : '#1a1a1a';
}

// MOD / ADMIN chip for a distinguished post or comment.
export function renderDistinguished(x) {
  if (x.distinguished === 'moderator') return '<span class="comment-mod">MOD</span>';
  if (x.distinguished === 'admin') return '<span class="comment-admin">ADMIN</span>';
  return '';
}

export function renderAuthorFlair(c) {
  const hasRichtext = c.author_flair_type === 'richtext' && c.author_flair_richtext?.length;
  if (!hasRichtext && !c.author_flair_text) return '';
  let inner = '';
  if (hasRichtext) {
    inner = c.author_flair_richtext.map(part => {
      if (part.e === 'text')  return escHtml(part.t || '');
      if (part.e === 'emoji') return `<img class="author-flair-emoji" src="${escHtml(part.u)}" alt="${escHtml(part.a||'')}" loading="lazy">`;
      return '';
    }).join('');
  } else {
    inner = escHtml(c.author_flair_text);
  }
  if (!inner.trim() && !c.author_flair_richtext?.some(p => p.e === 'emoji')) return '';
  const bg = isUsableBg(c.author_flair_bg) ? c.author_flair_bg : '';
  const style = bg ? ` style="background:${escHtml(bg)};color:${authorFlairColor(bg, c.author_flair_tc)}"` : '';
  // Hover shows the full text (cards truncate it); richtext's emoji codes (":georgia:") are left out.
  const titleText = (hasRichtext
    ? c.author_flair_richtext.filter(p => p.e === 'text').map(p => p.t || '').join('')
    : c.author_flair_text || '').replace(/\s+/g, ' ').trim();
  const title = titleText ? ` title="${escHtml(titleText)}"` : '';
  return `<span class="author-flair"${title}${style}>${inner}</span>`;
}

// Click-to-reveal overlay for spoiler/nsfw content. Reveal is handled by a delegated
// listener in app.js. variant 'thumb'/'text' adds a compact modifier class + short label.
export function veilWrap(kind, html, variant = '') {
  const wrapCls = variant ? `${kind}-media-wrap ${kind}-${variant}-wrap` : `${kind}-media-wrap`;
  const label   = variant ? kind : `${kind} — click to reveal`;
  return `<div class="${wrapCls}"><div class="${kind}-veil" role="button" tabindex="0"><span class="${kind}-veil-label">${label}</span></div><div class="${kind}-content">${html}</div></div>`;
}

export function emptyState(title, sub='') {
  return `<div class="state"><div class="state-icon">∅</div><div class="state-title">${title}</div>${sub ? `<div class="state-sub">${sub}</div>` : ''}</div>`;
}

export function errState(msg, retryTarget, sub='') {
  const subHtml = sub ? `<div class="state-sub">${sub}</div>` : '';
  return `<div class="state"><div class="state-icon">⚠</div><div class="state-title">${msg}</div>${subHtml}<button class="state-retry-btn" data-retry="${retryTarget}">Try again</button></div>`;
}

export function buildTimeFilterHtml(selected) {
  return `<div class="time-filter-wrap"><select class="time-filter" id="time-filter">
    <option value="all"${selected==='all'?' selected':''}>All time</option>
    <option value="year"${selected==='year'?' selected':''}>Past year</option>
    <option value="month"${selected==='month'?' selected':''}>Past month</option>
    <option value="week"${selected==='week'?' selected':''}>Past week</option>
    <option value="day"${selected==='day'?' selected':''}>Today</option>
  </select></div>`;
}

export function evictMap(map, max) {
  if (map.size < max) return;
  const n = Math.ceil(max / 5);
  const it = map.keys();
  for (let i = 0; i < n; i++) {
    const { value, done } = it.next();
    if (done) break;
    map.delete(value);
  }
}

export function renderPoll(poll) {
  if (!poll?.options?.length) return '';
  const total = poll.total_votes || 0;
  const status = poll.closed ? 'Poll closed' : 'Poll open';
  const optionsHtml = poll.options.map(opt => {
    const count = opt.vote_count ?? null;
    const pct = (count !== null && total > 0) ? Math.round(count / total * 100) : null;
    const barHtml = pct !== null
      ? `<div class="poll-bar"><div class="poll-bar-fill" style="width:${pct}%"></div></div><span class="poll-pct">${pct}%</span>`
      : `<div class="poll-bar poll-bar-hidden"></div>`;
    return `<div class="poll-option">
      <span class="poll-option-text">${escHtml(opt.text)}</span>
      ${barHtml}
    </div>`;
  }).join('');
  return `<div class="poll-widget">
    <div class="poll-options">${optionsHtml}</div>
    <div class="poll-meta">
      <span class="poll-status${poll.closed ? ' poll-closed' : ' poll-open'}">${status}</span>
      <span class="poll-total">${fmtNum(total)} vote${total !== 1 ? 's' : ''}</span>
    </div>
  </div>`;
}

// Visitors who ask the OS for less motion get instant scrolling and no autoplaying gifs.
const prefersReducedMotion = () => !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
export const scrollBehavior = () => (prefersReducedMotion() ? 'auto' : 'smooth');

// A link domain without its subdomains: blog.example.com -> example.com.
export function domainName(domain) {
  const parts = String(domain || '').replace(/^www\./, '').split('.');
  // bbc.co.uk, abc.net.au: the suffix is two labels
  const twoPart = parts.length > 2 && parts.at(-1).length === 2 && /^(co|com|net|org|gov|edu|ac)$/.test(parts.at(-2));
  return parts.slice(twoPart ? -3 : -2).join('.');
}

// Where there is no measuring (minimal rows), long domains are cut by length
// (core/template_helpers.py short_domain).
export function shortDomain(domain) {
  const host = String(domain || '').replace(/^www\./, '');
  return host.length <= 24 ? host : domainName(host);
}
