// Galleries: markup, prev/next/thumbnail navigation and swipe.
import { escHtml, GALLERY_SWIPE_MIN } from './utils.js';
import { chevronLeft, chevronRight } from './icons.js';
import { scheduleLoad, cancelLoad, prefetchAllowed } from './media-priority.js';
import { dlOk, dlHref, dlFilenamePos } from './media-download.js';

// Post-view images open the lightbox on click; these make them reachable and
// operable from the keyboard too (interactions.js turns Enter/Space into a click).
// The label names the image (its alt text), since it replaces the alt for screen readers.
export function zoomAttrs(alt = '') {
  return ` tabindex="0" role="button" aria-label="${escHtml(zoomLabel(alt))}"`;
}
const zoomLabel = alt => alt ? `${alt} (view full size)` : 'View image full size';

// Gallery items carry downscaled `thumb` (≥640px, for feed cards) and `mini` (strip
// thumbnails) renditions; Imgur albums and older payloads only have `url`. A gif with no
// still has `mini_gif` instead: Reddit's smallest animated copy.
export const galleryThumb = g => g.thumb || g.url;
export const galleryMini  = g => g.mini || g.mini_gif || g.thumb || g.url;

// `full` (post view) shows originals on the stage; feed cards show the card rendition.
// data-full always holds the original, for the lightbox and downloads.
// `title` (the post title) names images without a caption in the post view.
export function renderGallery(images, full = true, title = '') {
  if (!images?.length) return '';
  const stageSrc = img => full ? img.url : galleryThumb(img);
  const n = images.length;
  const altFor = (img, i) => img.caption || (full && title ? (n > 1 ? `${title}, image ${i+1} of ${n}` : title) : '');
  // A gif with no still gets a text tile; when the gif has a small animated copy
  // (mini_gif), initGifPreviews swaps that in once everything else has loaded.
  const thumbsHtml = images.map((img,i) => {
    const label = `Image ${i+1} of ${n}${img.animated ? ' (GIF)' : ''}`;
    const attrs = `tabindex="0" role="button" aria-label="${label}"${i===0?' aria-current="true"':''} data-main="${escHtml(stageSrc(img))}" data-full="${escHtml(img.url)}" data-idx="${i}" data-caption="${escHtml(img.caption||'')}" data-w="${img.width||''}" data-h="${img.height||''}" data-alt="${escHtml(altFor(img, i))}"`;
    const cls = `gallery-thumb${i===0?' active':''}`;
    return img.animated && !img.mini
      ? `<span class="${cls} gallery-thumb-gif" ${attrs}${img.mini_gif ? ` data-gif="${escHtml(img.mini_gif)}"` : ''}>GIF</span>`
      : `<img class="${cls}" ${attrs} src="${escHtml(galleryMini(img))}" loading="lazy" alt="${escHtml(altFor(img, i))}">`;
  }).join('');
  return `
    <div class="gallery">
      <div class="gallery-stage">
        <img class="gallery-main-img"${full ? zoomAttrs(altFor(images[0], 0)) : ' loading="lazy"'} src="${escHtml(stageSrc(images[0]))}" data-full="${escHtml(images[0].url)}" alt="${escHtml(altFor(images[0], 0))}"${images[0].width ? ` width="${images[0].width}" height="${images[0].height}"` : ''}>
        ${images.length > 1 ? `
          <div class="gallery-nav">
            <button class="gallery-btn gallery-prev" aria-label="Previous image" disabled>${chevronLeft()}</button>
            <span class="gallery-counter" aria-live="polite">1 / ${images.length}</span>
            <button class="gallery-btn gallery-next" aria-label="Next image">${chevronRight()}</button>
          </div>` : ''}
      </div>
      ${images[0].caption ? `<div class="gallery-caption">${escHtml(images[0].caption)}</div>` : ''}
      ${images.length > 1 ? `<div class="gallery-thumbs">${thumbsHtml}</div>` : ''}
    </div>`;
}

// ── Deferred gif previews in gallery strips ─────────────────────────────────
// Even Reddit's smallest animated copy of a gif can weigh megabytes, so these are the
// lowest-priority loads on the page (media-priority.js): they start only when their tile is
// near the screen and nothing else near it is still loading. The tile stays until its gif loads.
function _loadGifPreview(tile, done) {
  if (!tile.isConnected || !tile.dataset.gif) { done(); return; }
  const img = new Image();
  img.fetchPriority = 'low';
  img.decoding = 'async';
  img.onload = () => { if (tile.isConnected) _swapTile(tile, img); done(); };
  img.onerror = () => { delete tile.dataset.gif; done(); };   // keep the tile
  img.src = tile.dataset.gif;
}

// Replace a gif's tile with `img` (already loaded), keeping the tile's data and state.
function _swapTile(tile, img) {
  cancelLoad(tile);
  for (const a of tile.attributes) if (a.name !== 'data-gif') img.setAttribute(a.name, a.value);
  img.classList.remove('gallery-thumb-gif');
  img.alt = tile.dataset.alt || '';
  tile.replaceWith(img);
}

// The next slide is what a viewer asks for next: once the one on screen has loaded, fetch it
// quietly so "next" is instant. Only for galleries being looked at, not every card in a feed.
const _prefetched = new Set();
function _prefetchNext(gallery) {
  if (!gallery || !prefetchAllowed()) return;
  // The post view's slides are originals, often megabytes: wait until the reader has
  // actually moved through the gallery before spending that on the next one.
  if (gallery.closest('.pv-media') && !gallery.dataset.navigated) return;
  const r = gallery.getBoundingClientRect();
  if (r.bottom < 0 || r.top > window.innerHeight) return;
  const thumbs = gallery.querySelectorAll('.gallery-thumb');
  const cur = [...thumbs].findIndex(t => t.classList.contains('active'));
  const src = thumbs[cur + 1]?.dataset.main;
  if (!src || _prefetched.has(src)) return;
  _prefetched.add(src);
  if (_prefetched.size > 200) _prefetched.delete(_prefetched.values().next().value);
  const img = new Image();
  img.fetchPriority = 'low';
  img.src = src;
}

// Once the stage has loaded a gif whose strip thumbnail is still a tile (its preview
// is over the size cap, or hasn't loaded yet), the tile shows that same image: it's
// already downloaded. 'load' doesn't bubble, hence the capture phase.
document.addEventListener('load', e => {
  const stage = e.target;
  if (!(stage instanceof HTMLImageElement) || !stage.classList.contains('gallery-main-img')) return;
  _prefetchNext(stage.closest('.gallery'));
  const tile = stage.closest('.gallery')?.querySelector('.gallery-thumb-gif.active');
  if (!tile || new URL(tile.dataset.main || '', location.href).href !== stage.src) return;
  const img = new Image();
  img.src = stage.currentSrc || stage.src;
  _swapTile(tile, img);
}, true);

export function initGifPreviews(container) {
  container.querySelectorAll('.gallery-thumb-gif[data-gif]:not([data-gif-queued])').forEach(t => {
    t.dataset.gifQueued = '1';
    scheduleLoad(t, done => _loadGifPreview(t, done), { low: true });
  });
}

// ── Gallery event delegation ─────────────────────────────────────────────────
document.addEventListener('click', e => {
  const prev  = e.target.closest('.gallery-prev');
  const next  = e.target.closest('.gallery-next');
  const thumb = e.target.closest('.gallery-thumb');
  const target = prev || next || thumb;
  if (!target) return;
  e.stopPropagation();

  const gallery  = target.closest('.gallery');
  gallery.dataset.navigated = '1';
  const thumbs   = [...gallery.querySelectorAll('.gallery-thumb')];
  const mainImg  = gallery.querySelector('.gallery-main-img');
  const counter  = gallery.querySelector('.gallery-counter');
  const prevBtn  = gallery.querySelector('.gallery-prev');
  const nextBtn  = gallery.querySelector('.gallery-next');
  const caption  = gallery.querySelector('.gallery-caption');
  let cur = thumbs.findIndex(t => t.classList.contains('active'));
  if (cur === -1) cur = 0;

  let idx = cur;
  if (prev)  idx = Math.max(0, cur - 1);
  if (next)  idx = Math.min(thumbs.length - 1, cur + 1);
  if (thumb) idx = parseInt(thumb.dataset.idx);

  const t = thumbs[idx];
  const alt = t.dataset.alt ?? t.alt ?? '';
  mainImg.src = t.dataset.main || t.src; mainImg.alt = alt;
  if (mainImg.hasAttribute('aria-label')) mainImg.setAttribute('aria-label', zoomLabel(alt));
  mainImg.dataset.full = t.dataset.full || t.src;
  if (t.dataset.w) { mainImg.width = t.dataset.w; mainImg.height = t.dataset.h; }
  else { mainImg.removeAttribute('width'); mainImg.removeAttribute('height'); }
  if (counter) counter.textContent = `${idx+1} / ${thumbs.length}`;
  if (prevBtn) prevBtn.disabled = idx === 0;
  if (nextBtn) nextBtn.disabled = idx === thumbs.length - 1;
  if (caption) { caption.textContent = t.dataset.caption; caption.style.display = t.dataset.caption ? '' : 'none'; }
  thumbs.forEach((t,i) => {
    t.classList.toggle('active', i === idx);
    if (i === idx) t.setAttribute('aria-current', 'true'); else t.removeAttribute('aria-current');
  });
  // Update pv-meta gallery download button if present
  const pvDlGallery = document.querySelector('.pv-dl-gallery');
  const fullSrc = mainImg.dataset.full;
  if (pvDlGallery && dlOk(fullSrc)) {
    const fn = dlFilenamePos(fullSrc, idx + 1);
    pvDlGallery.href = dlHref(fullSrc, fn);
    pvDlGallery.download = fn;
  }
});

let _galleryTouchX = 0;
document.addEventListener('touchstart', e => {
  if (e.target.closest('.gallery-stage')) _galleryTouchX = e.touches[0].clientX;
}, { passive: true });
document.addEventListener('touchend', e => {
  const stage = e.target.closest('.gallery-stage');
  if (!stage || _galleryTouchX === 0) return;
  const dx = e.changedTouches[0].clientX - _galleryTouchX;
  _galleryTouchX = 0;
  if (Math.abs(dx) < GALLERY_SWIPE_MIN) return;
  const btn = stage.querySelector(dx < 0 ? '.gallery-next' : '.gallery-prev');
  if (btn && !btn.disabled) btn.click();
}, { passive: true });
