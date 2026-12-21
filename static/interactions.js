import { state } from './state.js';
import { openLightbox, openLightboxVideo } from './lightbox.js';
import { cardContent } from './hibernate.js';
import { toggleSaved, saveBtnLabel } from './saved.js';
import { CHECK_ICON } from './icons.js';
import { navigate, navigateOrOpen, goBack } from './nav.js';
import { retryFeedLoad } from './refresh.js';
import { loadSubFeed } from './feed.js';
import { loadPostView, changeCommentSort, loadMoreComments, stepViewFullThread } from './postview.js';

const feed      = document.getElementById('feed');
const pvContent = document.getElementById('pv-content');

// Header / bottom-nav shortcuts
document.getElementById('logo-btn').addEventListener('click', () => navigate('/'));
document.getElementById('bn-home').addEventListener('click', () => navigate('/'));
document.getElementById('bn-saved').addEventListener('click', () => navigate('/saved'));


// pv-back / pv-home buttons
document.getElementById('pv-back').addEventListener('click', goBack);
document.getElementById('pv-home').addEventListener('click', () => {
  navigate('/home');
});

// Comment collapse
document.getElementById('post-view').addEventListener('click', e => {
  const header = e.target.closest('.comment-header');
  if (!header || e.target.tagName==='A') return;
  const comment   = header.closest('.comment');
  const collapsed = comment.classList.toggle('collapsed');
  const btn = comment.querySelector(':scope > .comment-header > .comment-collapse');
  if (btn) {
    btn.textContent = collapsed ? '+' : '−';
    btn.setAttribute('aria-label', `${collapsed ? 'Expand' : 'Collapse'} comment`);
    btn.setAttribute('aria-expanded', String(!collapsed));
  }
});

// pvContent: comment sort, load more, retry, user nav
pvContent.addEventListener('click', e => {
  if (handleFlairClick(e)) return;
  const threadNavBtn = e.target.closest('[data-thread-nav]');
  if (threadNavBtn) { e.preventDefault(); stepViewFullThread(); return; }
  const retryBtn = e.target.closest('.state-retry-btn[data-retry]');
  if (retryBtn) {
    const t = retryBtn.dataset.retry;
    if (t === 'post') loadPostView(state._pvSub, state._pvPostId, state._pvCommentId);
    else if (t === 'comments') changeCommentSort(state.currentCommentSort);
    return;
  }
  const csort = e.target.closest('[data-csort]');
  if (csort) { e.preventDefault(); changeCommentSort(csort.dataset.csort); return; }
  const moreBtn = e.target.closest('.load-more-btn');
  if (moreBtn) { e.preventDefault(); loadMoreComments(moreBtn); return; }
});

// Feed clicks: retry
feed.addEventListener('click', e => {
  if (e.defaultPrevented) return;
  const retryBtn = e.target.closest('.state-retry-btn[data-retry]');
  if (retryBtn) { retryFeedLoad(); return; }
  const continueBtn = e.target.closest('.state-continue-btn[data-sub]');
  if (continueBtn) {
    const { sub, sort, time } = continueBtn.dataset;
    loadSubFeed(sub, sort, time, null, false, true);
    return;
  }
});

// Spoiler reveal — delegated so it works in feed excerpts, post view body, and comments
document.addEventListener('click', e => {
  const spoiler = e.target.closest('.spoiler');
  if (!spoiler) return;
  if (e.target.closest('a')) return; // let a click on a revealed link's <a> navigate instead of re-hiding
  e.stopPropagation();
  spoiler.classList.toggle('revealed');
});
document.addEventListener('keydown', e => {
  if (e.key !== 'Enter' && e.key !== ' ') return;
  const spoiler = e.target.closest('.spoiler');
  if (!spoiler) return;
  e.preventDefault();
  spoiler.classList.toggle('revealed');
});

// Flair / community / user card clicks
function handleFlairClick(e) {
  const flairEl = e.target.closest('.flair.flair-clickable[data-flair]');
  if (!flairEl) return false;
  e.stopPropagation();
  const sub   = flairEl.dataset.sub;
  const flair = flairEl.dataset.flair;
  if (sub && flair) {
    const query = 'flair:"'+flair+'"';
    const titleHtml = flairEl.outerHTML
      .replace(' flair-clickable', '')
      .replace(/ data-flair="[^"]*"/, '')
      .replace(/ data-sub="[^"]*"/, '');
    state.searchFlairNav = { query, html: titleHtml };
    navigateOrOpen(`/search?q=${encodeURIComponent(query)}&sub=${encodeURIComponent(sub)}&sort=new`, e);
  }
  return true;
}
feed.addEventListener('click', e => {
  if (handleFlairClick(e)) return;
  const card = e.target.closest('.community-card[data-nav]');
  if (card) { navigateOrOpen(card.dataset.nav, e); return; }
  const commentCard = e.target.closest('.user-comment-card[data-nav]');
  if (commentCard && !e.target.closest('a')) { navigateOrOpen(commentCard.dataset.nav, e); return; }
});
feed.addEventListener('keydown', e => {
  if (e.key !== 'Enter' && e.key !== ' ') return;
  const card = e.target.closest('.community-card[data-nav]');
  if (card) { e.preventDefault(); navigateOrOpen(card.dataset.nav, e); return; }
  const commentCard = e.target.closest('.user-comment-card[data-nav]');
  if (commentCard) { e.preventDefault(); navigateOrOpen(commentCard.dataset.nav, e); }
});

// Save / unsave (local)
function _setSaveBtn(btn, saved) {
  btn.classList.toggle('is-saved', saved);
  btn.setAttribute('aria-pressed', String(saved));
  btn.title = saved ? 'Remove from saved' : 'Save post';
  btn.setAttribute('aria-label', btn.title);
  btn.innerHTML = saveBtnLabel(saved, btn.dataset.saveStyle);
}

document.addEventListener('click', e => {
  const btn = e.target.closest('.save-btn[data-save]');
  if (!btn) return;
  e.stopPropagation();
  const id = btn.dataset.save;
  const saved = toggleSaved(id);
  if (saved === null) {
    btn.title = 'Could not save (storage full or unavailable)';
    return;
  }
  const sel = `.save-btn[data-save="${CSS.escape(id)}"]`;
  document.querySelectorAll(sel).forEach(b => _setSaveBtn(b, saved));
  // A hibernated feed card holds its buttons outside the document.
  const card = feed.querySelector(`[data-post-id="${CSS.escape(id)}"]`);
  if (card) cardContent(card).querySelectorAll(sel).forEach(b => _setSaveBtn(b, saved));
});

// Share / copy link
document.addEventListener('click', e => {
  const btn = e.target.closest('.share-btn[data-share]');
  if (!btn) return;
  e.stopPropagation();
  const url = 'https://www.reddit.com' + btn.dataset.share;
  // Keep the button's shape while it confirms: icon-only shows a check, icon + text
  // swaps both, text-only (minimal layout, which hides icons) swaps the word.
  const flash = () => {
    if (btn.classList.contains('share-copied')) return;
    const prev = btn.innerHTML;
    const hasIcon = !!btn.querySelector('svg') && !btn.closest('.post-minimal');
    const hasText = btn.textContent.trim() !== '';
    btn.innerHTML = btn.querySelector('.pv-lbl') ? CHECK_ICON + '<span class="pv-lbl">copied</span>'
      : hasIcon ? CHECK_ICON + (hasText ? ' copied' : '') : '✓ copied';
    btn.classList.add('share-copied');
    setTimeout(() => { btn.innerHTML = prev; btn.classList.remove('share-copied'); }, 1500);
  };
  if (navigator.clipboard) {
    navigator.clipboard.writeText(url).then(flash).catch(() => {});
  } else {
    const ta = Object.assign(document.createElement('textarea'), { value: url });
    ta.style.cssText = 'position:fixed;opacity:0;pointer-events:none';
    document.body.appendChild(ta);
    ta.focus(); ta.select();
    try { document.execCommand('copy'); flash(); } catch {}
    ta.remove();
  }
});


// Skip link: move focus straight to the content. Following the #fragment would fire
// popstate, which the router treats as a navigation.
document.addEventListener('click', e => {
  const link = e.target.closest('.skip-link');
  if (!link) return;
  e.preventDefault();
  const target = document.getElementById('post-view')?.classList.contains('open')
    ? document.getElementById('pv-scroll')
    : document.getElementById('main-content');
  if (target && !target.hasAttribute('tabindex')) target.setAttribute('tabindex', '-1');
  target?.focus();
});

// Images given role="button" (gallery thumbnails, post-view images that open the
// lightbox) act like buttons from the keyboard.
document.addEventListener('keydown', e => {
  if (e.key !== 'Enter' && e.key !== ' ') return;
  const el = e.target;
  if (!(el instanceof HTMLImageElement) || el.getAttribute('role') !== 'button') return;
  e.preventDefault();
  e.stopPropagation();
  el.click();
});

document.addEventListener('click', e => {
  const img = e.target.closest('.post-media img, .pv-media img, .md img, .gallery-main-img');
  if (!img) return;
  e.preventDefault();
  e.stopPropagation();
  // An image that belongs to a gallery opens the whole gallery, at that image,
  // so the lightbox shows prev/next arrows.
  const gallery = img.classList.contains('gallery-main-img') && img.closest('.gallery');
  if (gallery) {
    const thumbs = [...gallery.querySelectorAll('.gallery-thumb')];
    if (thumbs.length > 1) {
      const idx = Math.max(0, thumbs.findIndex(t => t.classList.contains('active')));
      openLightbox(thumbs.map(t => t.dataset.full || t.src), idx, thumbs.map(t => t.dataset.alt ?? t.alt ?? ''));
      return;
    }
  }
  const stack = img.closest('.minimal-gallery-stack');
  if (stack) {
    const imgs = [...stack.querySelectorAll('img')];
    openLightbox(imgs.map(i => i.dataset.full || i.src), imgs.indexOf(img), imgs.map(i => i.alt));
    return;
  }
  openLightbox(img.dataset.full || img.src, 0, img.alt);
});

document.addEventListener('click', e => {
  if (e.target.closest('.spoiler-veil, .nsfw-veil')) return;
  const thumb = e.target.closest('.thumb-lightbox[data-lightbox], .thumb-lightbox[data-video]');
  if (!thumb) return;
  if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  e.stopPropagation();
  if (thumb.dataset.video) {
    try { openLightboxVideo(JSON.parse(thumb.dataset.video)); return; } catch {}
  }
  if (thumb.dataset.gallery) {
    try { openLightbox(JSON.parse(thumb.dataset.gallery), 0); return; } catch {}
  }
  openLightbox(thumb.dataset.lightbox);
});
