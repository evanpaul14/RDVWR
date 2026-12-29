import { observeMedia, unobserveMedia } from './media-lifecycle.js';
import { state } from './state.js';
import { settings } from './settings.js';
import { userLink, escHtml, fmtNum, fmtDate, timeAgo, timeTag, setActiveButton, renderFlair, renderAwards, renderAuthorFlair, renderDistinguished, errState, openOnReddit, veilWrap, realMediaUrl, BASE } from './utils.js';
import { initMedia, initGifVideos, initGifImages, mediaHtmlFull, linksOutMedia, mediaLinkHref, galleryMini } from './media.js';
import { rememberPost, saveBtnHtml } from './saved.js';
import { accountActive, voteCtlHtml } from './vote.js';
import { commentFormHtml } from './comment.js';
import { translateBtnHtml } from './translate.js';
import { showToast } from './toast.js';
import { goBack } from './nav.js';
import { scrollRow } from './scroll-row.js';
import { originalBtnHtml } from './original.js';
import { DL_ICON, SHARE_ICON, SPINNER_ICON, DUPES_ICON, TRANSLATE_ICON, EXT_ICON, closeIcon } from './icons.js';
import { renderCommentTree, renderMd, renderCrosspostFull, renderLinkedPostFull, waitForMdLibs } from './render.js';

// ── Download button ───────────────────────────────────────────────────────────
const _PV_DL_HOSTS = new Set(['v.redd.it','i.redd.it','preview.redd.it','external-preview.redd.it','i.imgur.com']);
function _pvDlOk(url) {
  if (!url) return false;
  try { return _PV_DL_HOSTS.has(new URL(realMediaUrl(url)).hostname); } catch { return false; }
}
function _pvDlExt(url) {
  const ext = url.split('?')[0].split('.').pop().toLowerCase();
  return ['jpg','jpeg','png','gif','webp'].includes(ext) ? ext : 'jpg';
}

function buildDownloadBtn(p) {
  if (window.__DISABLE_DOWNLOADS__) return '';
  // Redgifs: placeholder replaced by initRedgifs once video URL is resolved
  if (p.redgifs_id) {
    return `<span class="share-btn pv-dl-placeholder" data-rg-dl="${escHtml(p.redgifs_id)}" title="Download (loading…)" aria-label="Download (loading…)">${DL_ICON}<span class="pv-lbl">download</span></span>`;
  }
  // Gallery: opens selection popup
  if (p.gallery?.length) {
    if (!p.gallery.some(g => _pvDlOk(g.url))) return '';
    return `<button class="share-btn pv-gallery-dl-btn" title="Download images" aria-label="Download images">${DL_ICON}<span class="pv-lbl">download</span></button>`;
  }
  // Imgur album: placeholder replaced by initImgurAlbums once images are loaded
  if (p.imgur_album_id) {
    return `<span class="share-btn pv-dl-placeholder" data-imgur-dl="${escHtml(p.imgur_album_id)}" title="Download (loading…)" aria-label="Download (loading…)">${DL_ICON}<span class="pv-lbl">download</span></span>`;
  }
  let url = '', filename = '';
  if (p.is_video && p.video_url) {
    if (p.hls_url) {
      const href = `${BASE}/api/download/reddit-video?hls=${encodeURIComponent(realMediaUrl(p.hls_url))}&filename=${encodeURIComponent(p.id + '.mp4')}`;
      return `<a class="share-btn pv-dl-video" href="${escHtml(href)}" download="${escHtml(p.id + '.mp4')}" title="Download video" aria-label="Download video">${DL_ICON}<span class="pv-lbl">download</span></a>`;
    }
    url = p.video_url; filename = `${p.id}.mp4`;
  } else if (p.gif_url) {
    url = p.gif_file || p.gif_url; filename = `${p.id}.${p.gif_is_video && !p.gif_file ? 'mp4' : 'gif'}`;
  } else if (!p.youtube_id && !p.tiktok_id && !p.streamable_id && !p.embed_url && !p.is_self && p.preview_img) {
    const rawImg = realMediaUrl(p.preview_img);
    url = rawImg; filename = `${p.id}.${_pvDlExt(rawImg)}`;
  }
  if (!url || !_pvDlOk(url)) return '';
  const href = `${BASE}/api/download?url=${encodeURIComponent(realMediaUrl(url))}&filename=${encodeURIComponent(filename)}`;
  return `<a class="share-btn" href="${escHtml(href)}" download="${escHtml(filename)}" title="Download media" aria-label="Download media">${DL_ICON}<span class="pv-lbl">download</span></a>`;
}

// ── Meta row fit ──────────────────────────────────────────────────────────────
// The meta row shows labels ("% upvoted"…) and poster flair while it fits on one
// line; once it would wrap, .pv-meta-compact drops them. The action words are kept:
// on desktop the actions move under the post instead if the row still wraps.
function _wraps(el) {
  // On desktop the action line sits in the row as display:contents, so its links count as the row's own.
  const kids = [...el.children].flatMap(k => k.classList.contains('pv-actions') ? [...k.children] : [k])
    .filter(k => k.offsetParent !== null);
  if (kids.length < 2) return false;
  const first = kids[0].getBoundingClientRect();
  return kids.some(k => k.getBoundingClientRect().top >= first.bottom);
}

function _fit(el) {
  placePvActions();
  el.classList.remove('pv-meta-compact');
  if (!_wraps(el)) return;
  el.classList.add('pv-meta-compact');
  // Compact keeps the action words; if the row still can't hold them on one line,
  // desktop puts the actions under the post as phones do, rather than dropping the words.
  if (!_phoneMq.matches && _wraps(el)) placePvActions(true);
}

let _metaObserver = null;
function fitPvMeta(el) {
  _metaObserver?.disconnect();
  if (!el) return;
  _fit(el);
  if (typeof ResizeObserver === 'undefined') return;
  // Re-fit on width changes and on content swaps (download placeholders, save
  // toggles). _fit settles in one pass, so the class flip doesn't loop.
  _metaObserver = new ResizeObserver(() => {
    if (!el.isConnected) { _metaObserver.disconnect(); return; }
    _fit(el);
  });
  _metaObserver.observe(el);
  // _fit moves the action line in and out of the row; drop those records so it doesn't re-trigger itself.
  new MutationObserver((_, mo) => { if (!el.isConnected) mo.disconnect(); else { _fit(el); mo.takeRecords(); } })
    .observe(el, { childList: true, subtree: true, characterData: true });
}

// ── DOM refs ──────────────────────────────────────────────────────────────────
const postView    = document.getElementById('post-view');
const pvContent   = document.getElementById('pv-content');

// ── Action line placement ─────────────────────────────────────────────────────
// Desktop keeps the post's actions in the meta row while they fit there with their
// words (_fit passes under=true when they don't); phones show them on their own
// line under the post. One element is moved rather than two rendered, so download
// placeholders (found by querySelector) and save state stay single.
const _phoneMq = matchMedia('(max-width:680px)');
function placePvActions(under = false) {
  const actions = pvContent.querySelector('.pv-actions');
  const slot = pvContent.querySelector(under || _phoneMq.matches ? '.pv-slot-under' : '.pv-slot-meta');
  if (actions && slot && actions.nextElementSibling !== slot) slot.before(actions);
}
_phoneMq.addEventListener?.('change', placePvActions);
const pvScroll    = document.getElementById('pv-scroll');
const pvOpen      = document.getElementById('pv-open');
const pvBreadcrumb = document.getElementById('pv-breadcrumb');

// ── Private state ─────────────────────────────────────────────────────────────
let _pvPrevFocus = null;

const COMMENT_SORTS = [
  {value:'confidence',    label:'Best'},
  {value:'top',           label:'Top'},
  {value:'new',           label:'New'},
  {value:'controversial', label:'Controversial'},
  {value:'old',           label:'Old'},
  {value:'qa',            label:'Q&A'},
];

// ── Lazy / prefetched comment avatars ────────────────────────────────────────
// Server embeds the first AVATAR_EMBED_LIMIT commenters' pictures inline with
// the comment payload (no pop-in), and ships an `avatar_prefetch` name->fullname
// map for the next AVATAR_PREFETCH_LIMIT commenters. We fire a single request
// for that whole map right away — before the user has scrolled anywhere near
// them — through the fast bulk-lookup endpoint. One unchunked request beats
// splitting into several: Reddit's bulk endpoint has a ~100-130ms fixed
// per-request floor that dominates small batches, so batching more into one
// call is strictly faster than paying that floor multiple times (measured:
// ~0.22s for 100 users, ~0.64s for 450 in one call vs. 8x ~1s for 48 users
// done one-by-one). Anyone beyond EMBED+PREFETCH still resolves the old way —
// one Reddit request per user — so that fallback stays gated behind
// IntersectionObserver rather than firing for everyone on thread load: on a
// large thread (220+ unique commenters) that fallback can mean hundreds of
// individual per-user requests, and firing them all at once was enough to
// trip Reddit's rate limiting.
// A session-wide icon cache also short-circuits repeat commenters across
// different threads viewed in the same session.
const _avatarIconCache = new Map();   // author -> url|null, resolved this session
const _avatarPending    = new Set();  // author currently in flight (prefetch or scroll path)
let _avatarQueue = new Set();
let _avatarTimer = null;

function _applyAvatarResults(map) {
  document.querySelectorAll('.comment-avatar-lazy').forEach(img => {
    const author = img.dataset.author;
    if (!(author in map)) return;
    const url = map[author];
    unobserveMedia(_avatarObserver, img);
    if (url) { img.src = url; img.classList.remove('comment-avatar-lazy'); }
    else img.remove();
  });
}

function _flushAvatarQueue() {
  const names = [..._avatarQueue];
  _avatarQueue.clear();
  _avatarTimer = null;
  if (!names.length) return;
  fetch(`/api/user/avatars?names=${encodeURIComponent(names.join(','))}`)
    .then(res => res.ok ? res.json() : {})
    .then(map => {
      names.forEach(n => _avatarIconCache.set(n, map[n] ?? null));
      _applyAvatarResults(map);
    })
    .catch(() => {});
}

function _prefetchAvatars(pairs) {
  const entries = Object.entries(pairs).filter(([a]) => !_avatarPending.has(a) && !_avatarIconCache.has(a));
  if (!entries.length) return;
  entries.forEach(([a]) => _avatarPending.add(a));
  const param = entries.map(([a, f]) => `${a}:${f}`).join(',');
  fetch(`/api/user/avatars?pairs=${encodeURIComponent(param)}`)
    .then(res => res.ok ? res.json() : {})
    .then(map => {
      entries.forEach(([a]) => _avatarIconCache.set(a, map[a] ?? null));
      _applyAvatarResults(map);
    })
    .catch(() => {});
}

const _avatarObserver = new IntersectionObserver(entries => {
  entries.forEach(entry => {
    if (!entry.isIntersecting) return;
    const author = entry.target.dataset.author;
    if (_avatarIconCache.has(author)) {
      const url = _avatarIconCache.get(author);
      unobserveMedia(_avatarObserver, entry.target);
      if (url) { entry.target.src = url; entry.target.classList.remove('comment-avatar-lazy'); }
      else entry.target.remove();
      return;
    }
    if (_avatarPending.has(author)) return;
    _avatarPending.add(author);
    _avatarQueue.add(author);
    if (!_avatarTimer) _avatarTimer = setTimeout(_flushAvatarQueue, 80);
  });
}, { rootMargin: '200px' });

function initCommentAvatars(container, avatarPrefetch) {
  // Fire the fast fullname-batched prefetch first so it claims those authors'
  // pending slots before the slow per-name fallback below sees them.
  if (avatarPrefetch && Object.keys(avatarPrefetch).length) _prefetchAvatars(avatarPrefetch);
  container?.querySelectorAll('.comment-avatar-lazy').forEach(img => {
    const cached = _avatarIconCache.get(img.dataset.author);
    if (cached === undefined) return;
    if (cached) { img.src = cached; img.classList.remove('comment-avatar-lazy'); }
    else img.remove();
  });
  // Anyone left (not resolved by the prefetch map above) falls back to the
  // slow one-request-per-user path — keep that gated behind scroll-into-view.
  container?.querySelectorAll('.comment-avatar-lazy').forEach(img => observeMedia(_avatarObserver, img));
}

// ── Private helpers ───────────────────────────────────────────────────────────
function findComment(comments, id) {
  for (const c of comments) {
    if (c.id === id) return c;
    if (c.replies?.length) {
      const found = findComment(c.replies, id);
      if (found) return found;
    }
  }
  return null;
}

function buildCommentSortBar(active) {
  return `<div class="comment-sort-bar">${COMMENT_SORTS.map(s =>
    `<button class="sort-btn${s.value===active?' active':''}" data-csort="${s.value}">${s.label}</button>`
  ).join('')}</div>`;
}

// Comments render in isolation: a failed or malformed tree shows a retry state in
// the comments area instead of taking the post down with it.
function commentsAreaHtml(data, commentId) {
  if (data.comments_error) return commentsErrState(data.comments_error);
  try { return buildCommentsHtml(data, commentId); }
  catch (e) { return errState('Failed to display comments', 'comments', escHtml(e?.message || '')); }
}

const commentsErrState = reason => errState("Couldn't load comments", 'comments', escHtml(reason));

// The server's reason for a failed /api response, else its status.
async function apiError(res) {
  try { return (await res.json()).error || `Server returned ${res.status}`; }
  catch { return `Server returned ${res.status}`; }
}

const fetchErrReason = e => e?.name === 'TimeoutError' ? 'The server took too long to answer'
  : `Couldn't reach the server${e?.message ? ` (${e.message})` : ''}`;

function buildCommentsHtml(data, commentId) {
  const p = data.post;
  const showContext = state._pvShowingContext;
  let threadBanner = '';
  if (commentId) {
    const isTopLevel = data.comments.some(c => c.id === commentId);
    const navType = (!showContext && !isTopLevel) ? 'context' : 'full';
    threadBanner = `<div class="thread-banner"><a href="javascript:;" data-thread-nav="${navType}">← View full thread</a></div>`;
  }
  let rootComments = data.comments;
  if (commentId && !showContext) {
    const target = findComment(data.comments, commentId);
    if (target) rootComments = [target];
  }
  const box = accountActive() && !commentId ? commentFormHtml('t3_' + p.id) : '';
  if (!rootComments.length) return box + '<div class="state" style="padding:40px 0"><div class="state-icon">∅</div><div class="state-title">No comments yet</div></div>';
  return `${box}<div class="pv-comments">${threadBanner}${renderCommentTree(rootComments, 0, p.subreddit, p.id, p.author)}</div>`;
}

// ── Exports ───────────────────────────────────────────────────────────────────
function openPostView(skipAnim=false) {
  document.getElementById('feed')?.querySelectorAll('video').forEach(v => { if (!v.paused) v.pause(); });
  _pvPrevFocus = document.activeElement;
  if (skipAnim) {
    postView.style.transition = 'none';
    postView.classList.add('open');
    postView.offsetHeight; // force reflow before restoring the transition
    postView.style.transition = '';
  } else {
    postView.classList.add('open');
  }
  const focusEl = document.getElementById('pv-back');
  if (focusEl) focusEl.focus();
}

// The post still rendered in the closed post view, so history can reopen it as it was left:
// scroll position, expanded and collapsed comments, comment sort.
let _rendered = null;
const _here = () => location.pathname + location.search;

export function reopenPostView() {
  // A changed setting (layout, avatars, …) needs a fresh render.
  if (_rendered?.url !== _here() || _rendered.settings !== JSON.stringify(settings)) return false;
  swapFrames('data-parked-src', 'src');
  document.title = _rendered.title;
  openPostView();
  pvScroll.scrollTop = _rendered.scrollTop;
  return true;
}

// Stops embedded players when history leaves the post. Each iframe is replaced rather than
// re-pointed: changing a loaded iframe's src adds a history entry, which drops Forward.
export function parkPostFrames() { swapFrames('src', 'data-parked-src'); }

function swapFrames(from, to) {
  pvContent.querySelectorAll(`iframe[${from}]`).forEach(frame => {
    const copy = frame.cloneNode(false);
    copy.setAttribute(to, frame.getAttribute(from));
    copy.removeAttribute(from);
    frame.replaceWith(copy);
  });
}

export function closePostView() {
  if (_rendered && postView.classList.contains('open')) _rendered.scrollTop = pvScroll.scrollTop;
  postView.classList.remove('open');
  postView.style.transform = '';
  postView.style.transition = '';
  if (_pvPrevFocus) { _pvPrevFocus.focus(); _pvPrevFocus = null; }
}

// ── Swipe-to-dismiss ──────────────────────────────────────────────────────────
let _pvSwipeStartY = 0;
let _pvSwipeArmed = false;
let _pvSwipeDy = 0;

postView.addEventListener('touchstart', e => {
  _pvSwipeArmed = false;
  _pvSwipeDy = 0;
  if (pvScroll.scrollTop > 8) return;
  if (e.target.closest('video, button, a, input, select, .gallery-stage')) return;
  _pvSwipeStartY = e.touches[0].clientY;
}, { passive: true });

postView.addEventListener('touchmove', e => {
  if (!_pvSwipeStartY) return;
  if (pvScroll.scrollTop > 8) { _pvSwipeStartY = 0; return; }
  const dy = e.touches[0].clientY - _pvSwipeStartY;
  if (dy <= 0) { _pvSwipeArmed = false; return; }
  _pvSwipeArmed = true;
  _pvSwipeDy = dy;
  e.preventDefault();
  postView.classList.add('pv-dragging');
  postView.style.transform = `translateY(${Math.round(dy * 0.55)}px)`;
}, { passive: false });

postView.addEventListener('touchend', () => {
  postView.classList.remove('pv-dragging');
  if (!_pvSwipeArmed) { _pvSwipeStartY = 0; return; }
  const dy = _pvSwipeDy;
  _pvSwipeArmed = false;
  _pvSwipeStartY = 0;
  _pvSwipeDy = 0;

  if (dy >= 130) {
    postView.style.transition = 'transform .2s ease-in';
    postView.style.transform = `translateY(${dy}px)`;
    requestAnimationFrame(() => requestAnimationFrame(() => {
      postView.style.transform = 'translateY(105vh)';
    }));
    postView.addEventListener('transitionend', function handler() {
      postView.removeEventListener('transitionend', handler);
      closePostView();
      goBack();
    }, { once: true });
  } else {
    postView.style.transition = 'transform .25s cubic-bezier(.4,0,.2,1)';
    postView.style.transform = 'translateY(0)';
    setTimeout(() => { postView.style.transition = ''; postView.style.transform = ''; }, 280);
  }
}, { passive: true });

export async function changeCommentSort(sort) {
  state.currentCommentSort = sort;
  setActiveButton(pvContent, 'csort', sort);
  const area = pvContent.querySelector('.pv-comments-area');
  if (!area) return;
  area.innerHTML = '<div class="state" style="padding:30px 0"><div class="state-icon">⌗</div><div class="state-title">Loading…</div></div>';
  try {
    const apiUrl = `/api/r/${encodeURIComponent(state._pvSub)}/comments/${encodeURIComponent(state._pvPostId)}?sort=${sort}${settings.showAvatars && settings.layout !== 'minimal' ? '&avatars=1' : ''}${state._pvCommentId ? `&comment=${encodeURIComponent(state._pvCommentId)}` : ''}`;
    let res;
    try { res = await fetch(apiUrl, { signal: AbortSignal.timeout(30000) }); }
    catch (e) { area.innerHTML = commentsErrState(fetchErrReason(e)); return; }
    if (!res.ok) { area.innerHTML = commentsErrState(await apiError(res)); return; }
    const data = await res.json();
    state._pvData = data;
    area.innerHTML = commentsAreaHtml(data, state._pvCommentId);
    initMedia(area);
    initGifVideos(area);
    initGifImages(area);
    initCommentAvatars(area, data.avatar_prefetch);
  } catch (e) {
    area.innerHTML = commentsErrState(e?.message || 'Unknown error');
  }
}

export async function loadPostView(sub, postId, commentId='', restorePvScroll=0, skipAnim=false) {
  state._pvSub = sub; state._pvPostId = postId; state._pvCommentId = commentId; state._pvShowingContext = false;
  state.currentCommentSort = settings.commentSort;
  const url = _here();
  _rendered = null;
  pvContent.innerHTML = '<div class="pv-loader"></div>';
  document.dispatchEvent(new CustomEvent('pv-load'));
  pvScroll.scrollTop = 0;
  openPostView(skipAnim);

  pvBreadcrumb.innerHTML = `<a href="${BASE}/r/${escHtml(sub)}" data-nav="/r/${escHtml(sub)}">r/${escHtml(sub)}</a>`;
  pvOpen.href = '#';

  try {
    let data;
    const inj = window.__INITIAL_POST__;
    if (inj && inj._sub === sub.toLowerCase() && inj._post_id === postId && state.currentCommentSort === 'confidence' && inj._comment_id === (commentId || '')) {
      window.__INITIAL_POST__ = null;
      data = inj;
    } else {
      const apiUrl = `/api/r/${encodeURIComponent(sub)}/comments/${encodeURIComponent(postId)}?sort=${state.currentCommentSort}` + (settings.showAvatars && settings.layout !== 'minimal' ? '&avatars=1' : '') + (commentId ? `&comment=${encodeURIComponent(commentId)}` : '');
      let res;
      try { res = await fetch(apiUrl, { signal: AbortSignal.timeout(30000) }); }
      catch (e) { pvContent.innerHTML = errState('Failed to load post', 'post', escHtml(fetchErrReason(e))); return; }
      if (!res.ok) { pvContent.innerHTML = errState(escHtml(await apiError(res)), 'post'); return; }
      data = await res.json();
    }
    await waitForMdLibs();
    state._pvData = data;

    const p = data.post;
    rememberPost(p);
    setPvOpenHref();
    pvBreadcrumb.innerHTML = `<a href="${BASE}/r/${escHtml(p.subreddit)}" data-nav="/r/${escHtml(p.subreddit)}">r/${escHtml(p.subreddit)}</a>`;
    document.title = p.title + ' — RDVWR';

    const titleClass = 'pv-title'+(p.is_self?' is-italic':'');
    const pvBadges = [
      p.is_stickied ? '<span class="badge badge-sticky">📌 pinned</span>' : '',
      p.over_18     ? '<span class="nsfw-tag">nsfw</span>' : '',
      p.is_spoiler  ? '<span class="badge badge-spoiler">spoiler</span>' : '',
      p.locked      ? '<span class="badge badge-locked">locked</span>' : '',
      p.removed_by  ? `<span class="badge badge-archived" title="Removed on Reddit; this copy comes from an archive">Removed by ${p.removed_by === 'Reddit' ? 'Reddit' : 'moderator'}</span>`
        : p.archived ? '<span class="badge badge-archived" title="Reddit no longer has this post; this copy comes from an archive">archived</span>' : '',
      p.is_oc       ? '<span class="badge badge-oc">oc</span>' : '',
      renderFlair(p, true),
    ].filter(Boolean).join('');
    const pvEditedHtml = p.edited_utc ? `<span class="edited-mark" title="edited ${fmtDate(p.edited_utc)}">*edited ${timeAgo(p.edited_utc)}</span>${p.is_self && !p.archived ? originalBtnHtml('post', p.id, p.selftext) : ''}` : '';
    const bodyInner = p.selftext?.trim() ? `<div class="pv-body md">${renderMd(p.selftext)}</div>` : '';
    const bodyHtml = (bodyInner && p.over_18)
      ? veilWrap('nsfw', bodyInner, 'text')
      : bodyInner;
    const crosspostHtml = p.crosspost_from ? renderCrosspostFull(p.crosspost_from) : (p.linked_post ? renderLinkedPostFull(p.linked_post) : '');
    // Article box: real link posts, plus media the "don't embed" setting links out.
    const isArticle = !p.is_self && !p.crosspost_from && !p.linked_post && p.url && p.domain && !p.domain.startsWith('self.') && !p.domain.endsWith('redd.it') && !p.url.includes('reddit.com/gallery') && !p.is_video && !p.youtube_id && !p.tiktok_id && !p.redgifs_id && !p.streamable_id && !p.embed_url && !(p.gif_url && p.gif_is_video);
    const linksOut = !p.crosspost_from && !p.linked_post && linksOutMedia(p, true);
    const articleUrl = settings.layout === 'minimal' ? '' : linksOut ? mediaLinkHref(p) : isArticle ? p.url : '';

    // What you can do with the post, each action an icon and a word (placePvActions puts
    // the line in the meta row on desktop, under the post on phones): minimal keeps its shorter set (no duplicates or download).
    const minimal = settings.layout === 'minimal';
    const sharePath = `/r/${escHtml(p.subreddit)}/comments/${escHtml(p.id)}`;
    const dupesPath = `/r/${escHtml(p.subreddit)}/duplicates/${escHtml(p.id)}`;
    const actionsHtml = `<div class="pv-actions">
        <button class="share-btn" data-share="${sharePath}" title="Copy link" aria-label="Copy link">${SHARE_ICON}<span class="pv-lbl">share</span></button>
        ${saveBtnHtml(p, { labeled: true })}
        ${!minimal && !p.is_self && !p.crosspost_from && !p.linked_post ? `<a class="share-btn" href="${BASE}${dupesPath}" data-nav="${dupesPath}">${DUPES_ICON}<span class="pv-lbl">duplicates</span></a>` : ''}
        ${minimal ? '' : buildDownloadBtn(p)}
        ${translateBtnHtml(p.lang, 'share-btn translate-btn', TRANSLATE_ICON)}
        <a class="share-btn pv-act-reddit" href="#" target="_blank" rel="noopener">${EXT_ICON}<span class="pv-lbl">reddit</span></a>
      </div>`;

    pvContent.innerHTML = `
      <a class="pv-sub-link" href="${BASE}/r/${escHtml(p.subreddit)}" data-nav="/r/${escHtml(p.subreddit)}">r/${escHtml(p.subreddit)}</a>
      ${pvBadges ? `<div class="post-meta-top" style="margin-bottom:10px">${pvBadges}</div>` : ''}
      <h1 class="${titleClass}">${escHtml(p.title)}</h1>
      ${settings.layout === 'minimal' ? `
      <div class="pv-meta">
        <span class="up">▲ ${fmtNum(p.score)}</span>
        ${userLink(p.author, 'meta-item link', 'u/')}${renderDistinguished(p)}${renderAuthorFlair(p)}
        <span>${timeTag(p.created_utc)}${pvEditedHtml ? ' '+pvEditedHtml : ''}</span>
        <span>${fmtNum(p.num_comments)} comments</span>
        <span class="pv-slot-meta" hidden></span>
        ${renderAwards(p.awards)}
      </div>` : `
      <div class="pv-meta">
        ${accountActive()
          ? voteCtlHtml('t3_' + p.id, p.likes, p.score, `<span class="up vote-score">${fmtNum(p.score)}</span>`)
          : `<span class="up">▲ ${fmtNum(p.score)}</span>`}
        <span title="${p.upvote_ratio}% upvoted">${p.upvote_ratio}%<span class="pv-lbl"> upvoted</span></span>
        ${userLink(p.author, 'meta-item link', 'u/')}${renderDistinguished(p)}${renderAuthorFlair(p)}
        <span>${timeTag(p.created_utc)}${pvEditedHtml ? ' '+pvEditedHtml : ''}</span>
        <span>${fmtNum(p.num_comments)} comments</span>
        <span class="pv-slot-meta" hidden></span>
        ${renderAwards(p.awards)}
      </div>`}
      ${crosspostHtml}
      ${p.crosspost_from || p.linked_post ? '' : mediaHtmlFull(p)}
      ${articleUrl ? `<div class="pv-article-box"><a class="pv-article-link" href="${escHtml(articleUrl)}" target="_blank" rel="noopener"><svg width="13" height="13" viewBox="0 0 12 12" fill="none"><path d="M7 1h4m0 0v4m0-4L5.5 6.5M1 3h3.5M1 9h10M1 6h1.5" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/></svg><span>${escHtml(articleUrl)}</span></a><div class="pv-article-desc" data-og-url="${escHtml(articleUrl)}"></div></div>` : ''}
      ${bodyHtml}
      ${actionsHtml}
      <span class="pv-slot-under" hidden></span>
      <div class="pv-divider">
        <div class="pv-divider-line"></div>
      </div>
      ${buildCommentSortBar(state.currentCommentSort)}
      <div class="pv-comments-area">
        ${commentsAreaHtml(data, commentId)}
      </div>`;

    setPvOpenHref();
    scrollRow(pvContent.querySelector('.comment-sort-bar'));
    placePvActions();
    fitPvMeta(pvContent.querySelector('.pv-meta'));
    initMedia(pvContent);
    initGifVideos(pvContent);
    initGifImages(pvContent);
    try { initCommentAvatars(pvContent, data.avatar_prefetch); } catch {}
    if (restorePvScroll) pvScroll.scrollTop = restorePvScroll;
    _rendered = { url, title: document.title, settings: JSON.stringify(settings), scrollTop: pvScroll.scrollTop };
  } catch (e) {
    pvContent.innerHTML = errState('Failed to load post', 'post', escHtml(e?.message || 'Unknown error'));
  }
}

// "↗ reddit" points at the focused comment on a comment permalink, else at the post.
// Phones show it as "reddit" in the post's action line instead of the bar.
function setPvOpenHref() {
  const permalink = state._pvData?.post?.permalink;
  const cid = state._pvCommentId;
  const href = !permalink ? '#' : cid ? permalink.replace(/\/?$/, '/') + encodeURIComponent(cid) + '/' : permalink;
  pvOpen.href = href;
  const inline = pvContent.querySelector('.pv-act-reddit');
  if (inline) inline.href = href;
}

export async function stepViewFullThread() {
  const area = pvContent.querySelector('.pv-comments-area');
  if (!area || !state._pvCommentId || !state._pvData) return;
  if (!state._pvShowingContext && !state._pvData.comments.some(c => c.id === state._pvCommentId)) {
    state._pvShowingContext = true;
    area.innerHTML = buildCommentsHtml(state._pvData, state._pvCommentId);
    initMedia(area);
    initGifVideos(area);
    initGifImages(area);
    initCommentAvatars(area, state._pvData.avatar_prefetch);
  } else {
    state._pvShowingContext = false;
    state._pvCommentId = '';
    setPvOpenHref();
    await changeCommentSort(state.currentCommentSort);
  }
}

export async function loadMoreComments(btn) {
  const sub    = btn.dataset.sub;
  const postId = btn.dataset.post;
  const ids    = btn.dataset.ids;
  const depth  = parseInt(btn.dataset.depth, 10) || 0;
  const wrap   = btn.closest('.more-comments-wrap');
  if (!wrap) return;
  btn.disabled = true;
  btn.textContent = 'Loading…';
  try {
    const url = `/api/r/${encodeURIComponent(sub)}/morechildren/${encodeURIComponent(postId)}?children=${encodeURIComponent(ids)}&sort=${state.currentCommentSort}${settings.showAvatars && settings.layout !== 'minimal' ? '&avatars=1' : ''}`;
    const res  = await fetch(url, { signal: AbortSignal.timeout(20000) });
    const data = await res.json();
    if (!res.ok) { btn.textContent = 'Failed to load, click to retry'; btn.disabled = false; return; }
    if (!data.comments?.length) { wrap.remove(); return; }
    const html = renderCommentTree(data.comments, depth, sub, postId, state._pvData?.post?.author || '');
    wrap.insertAdjacentHTML('afterend', html);
    initMedia(wrap.parentElement);
    initGifVideos(wrap.parentElement);
    initGifImages(wrap.parentElement);
    initCommentAvatars(wrap.parentElement, data.avatar_prefetch);
    wrap.remove();
  } catch (e) {
    btn.textContent = e?.name === 'TimeoutError' ? 'Timed out, click to retry' : 'Failed to load, click to retry';
    btn.disabled = false;
  }
}

// ── Gallery download modal ────────────────────────────────────────────────────

function _showGalleryDlModal(gallery, postId) {
  document.getElementById('gallery-dl-modal')?.remove();

  const eligible = gallery.filter(g => _pvDlOk(g.url));
  if (!eligible.length) return;

  const itemsHtml = eligible.map((img, i) => `
    <label class="gdl-item">
      <input type="checkbox" class="gdl-check" checked data-url="${escHtml(realMediaUrl(img.url))}">
      <div class="gdl-thumb"><img src="${escHtml(galleryMini(img))}" alt="${escHtml(img.caption || '')}" loading="lazy"></div>
      ${img.caption ? `<span class="gdl-caption">${escHtml(img.caption)}</span>` : `<span class="gdl-caption">${i + 1}</span>`}
    </label>`).join('');

  const modal = document.createElement('div');
  modal.id = 'gallery-dl-modal';
  modal.innerHTML = `
    <div class="gdl-box">
      <div class="gdl-header">
        <span class="gdl-title">Download images</span>
        <button class="gdl-close" aria-label="Close">${closeIcon()}</button>
      </div>
      <div class="gdl-grid">${itemsHtml}</div>
      <div class="gdl-footer">
        <button class="gdl-sel-toggle">Unselect all</button>
        <span class="gdl-count">${eligible.length} / ${eligible.length}</span>
        <button class="gdl-download-btn">Download</button>
      </div>
    </div>`;

  const toggleBtn = modal.querySelector('.gdl-sel-toggle');
  const countEl   = modal.querySelector('.gdl-count');

  function _updateState() {
    const checks = [...modal.querySelectorAll('.gdl-check')];
    const n = checks.filter(c => c.checked).length;
    const dlBtn = modal.querySelector('.gdl-download-btn');
    dlBtn.disabled = n === 0;
    countEl.textContent = `${n} / ${checks.length}`;
    toggleBtn.textContent = n === checks.length ? 'Unselect all' : 'Select all';
  }

  modal.addEventListener('change', e => { if (e.target.classList.contains('gdl-check')) _updateState(); });
  modal.querySelector('.gdl-close').addEventListener('click', () => modal.remove());
  toggleBtn.addEventListener('click', () => {
    const checks = [...modal.querySelectorAll('.gdl-check')];
    const allChecked = checks.every(c => c.checked);
    checks.forEach(c => c.checked = !allChecked);
    _updateState();
  });
  modal.querySelector('.gdl-download-btn').addEventListener('click', () => {
    const urls = [...modal.querySelectorAll('.gdl-check:checked')].map(c => c.dataset.url).join(',');
    if (!urls) return;
    window.location.href = `${BASE}/api/download/gallery?urls=${encodeURIComponent(urls)}&name=${encodeURIComponent(postId)}`;
  });
  modal.addEventListener('click', e => { if (e.target === modal) modal.remove(); });

  document.body.appendChild(modal);
}

// Reddit videos are merged server-side before download, which takes a few seconds and
// can be refused while the server is busy. Fetch the file here so the button can show
// progress and a refusal shows a message instead of a broken download.
document.addEventListener('click', async e => {
  const link = e.target.closest('a.pv-dl-video');
  if (!link || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  if (link.dataset.busy) return;
  link.dataset.busy = '1';
  const label = link.innerHTML, title = link.title;
  link.innerHTML = SPINNER_ICON;
  link.title = 'Preparing video…';
  link.setAttribute('aria-busy', 'true');
  try {
    const res = await fetch(link.href);
    if (res.status === 503 || res.status === 429) {
      showToast('Too many video downloads right now. Try again in a moment.');
      return;
    }
    if (!res.ok) { showToast('Video download failed.'); return; }
    const url = URL.createObjectURL(await res.blob());
    const a = document.createElement('a');
    a.href = url;
    a.download = link.getAttribute('download') || 'video.mp4';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
  } catch {
    showToast('Video download failed.');
  } finally {
    delete link.dataset.busy;
    link.removeAttribute('aria-busy');
    link.innerHTML = label;
    link.title = title;
  }
});

document.addEventListener('click', e => {
  const btn = e.target.closest('.pv-gallery-dl-btn');
  if (!btn) return;
  const gallery = state._pvData?.post?.gallery;
  if (!gallery?.length) return;
  const dlName = state._pvData?.post?.title || state._pvPostId || 'gallery';
  _showGalleryDlModal(gallery, dlName);
});

document.addEventListener('click', e => {
  const link = e.target.closest('#pv-open, .pv-act-reddit, .comment-reddit');
  if (!link) return;
  const href = link.getAttribute('href');
  if (!href || href === '#') { e.preventDefault(); return; }
  e.preventDefault();
  openOnReddit(href);
});
