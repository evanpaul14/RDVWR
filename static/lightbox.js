import { setupHls } from './media-video.js';
import { resolveRedgifs } from './media-loaders.js';
import { playFile, startSource } from './media-progressive.js';
import { disposeMedia } from './media-lifecycle.js';

const lightbox        = document.getElementById('lightbox');
const lightboxImg     = document.getElementById('lightbox-img');
const lightboxPrev    = document.getElementById('lightbox-prev');
const lightboxNext    = document.getElementById('lightbox-next');
const lightboxCounter = document.getElementById('lightbox-counter');

let _lbScale = 1, _lbX = 0, _lbY = 0;
let _lbDragging = false, _lbDragX = 0, _lbDragY = 0;
let _lbPinchDist = 0, _lbPinchScale = 1;
let _lbTouchX = 0, _lbTouchY = 0, _lbTouchInitX = 0, _lbTouchInitY = 0;
let _lbGallery = null, _lbAlts = [], _lbIndex = 0;
let _lbPrevFocus = null;

function _lbApply() {
  lightboxImg.style.transform = _lbScale === 1 ? '' : `translate(${_lbX}px,${_lbY}px) scale(${_lbScale})`;
  lightboxImg.style.cursor = _lbScale > 1 ? (_lbDragging ? 'grabbing' : 'grab') : 'zoom-in';
}
function _lbReset() {
  _lbScale = 1; _lbX = 0; _lbY = 0; _lbDragging = false;
  lightboxImg.style.transform = ''; lightboxImg.style.cursor = '';
}
function _lbShowIndex(i) {
  _lbIndex = i;
  // Hide the previous image and show a spinner until the new one has loaded,
  // so a slow image doesn't look like the click did nothing.
  lightbox.classList.remove('lb-loading');
  lightboxImg.src = _lbGallery[i];
  if (!lightboxImg.complete) lightbox.classList.add('lb-loading');
  for (const n of [i - 1, i + 1]) if (_lbGallery[n]) new Image().src = _lbGallery[n];
  lightboxImg.alt = _lbAlts[i] || '';
  lightboxCounter.textContent = `${i + 1} / ${_lbGallery.length}`;
  lightboxPrev.disabled = i === 0;
  lightboxNext.disabled = i === _lbGallery.length - 1;
  _lbReset();
}

// src can be a single image URL, or an array of URLs for a gallery (with index
// picking the starting image) — the gallery gets prev/next nav controls.
// alt is the image's alt text, or an array of them matching a gallery's URLs.
export function openLightbox(src, index = 0, alt = '') {
  if (Array.isArray(src)) {
    _lbGallery = src;
    _lbAlts = Array.isArray(alt) ? alt : [];
    lightbox.classList.add('gallery-mode');
    _lbShowIndex(index);
  } else {
    _lbGallery = null;
    lightbox.classList.remove('gallery-mode');
    lightboxImg.src = src; lightboxImg.alt = alt || ''; _lbReset();
  }
  lightbox.classList.add('open');
  _lbPrevFocus = document.activeElement;
  document.getElementById('lightbox-close').focus();
}
let _lbVideo = null;
function _lbDropVideo() {
  if (!_lbVideo) return;
  _lbVideo.pause();
  disposeMedia(_lbVideo);
  _lbVideo.removeAttribute('src'); _lbVideo.load();
  _lbVideo.remove();
  _lbVideo = null;
}

// Plays a feed video ({hls, src, audio}) in the lightbox, with native controls.
export function openLightboxVideo({ hls = '', src = '', audio = '', rgid = '' }) {
  _lbDropVideo();
  _lbGallery = null;
  lightbox.classList.remove('gallery-mode', 'lb-loading');
  lightbox.classList.add('open', 'lb-video');
  const v = _lbVideo = document.createElement('video');
  v.id = 'lightbox-video';
  v.controls = true; v.playsInline = true; v.autoplay = true;
  v.addEventListener('click', e => e.stopPropagation());
  lightbox.insertBefore(v, lightboxImg);
  if (rgid) {
    // RedGifs: resolve the playable URL first, else Reddit's mirrored copy if it has one.
    lightbox.classList.add('lb-loading');
    resolveRedgifs(rgid).then(data => {
      lightbox.classList.remove('lb-loading');
      if (_lbVideo !== v) return;
      const url = data && startSource(data);
      if (url) playFile(v, url, { lower: data.sd });
      else if (hls || src) { setupHls(v, hls, src, '').then(() => { if (_lbVideo === v) { v.pause(); v.play().catch(() => {}); } }); return; }
      else return;
      v.play().catch(() => {});
    });
    _lbPrevFocus = document.activeElement;
    document.getElementById('lightbox-close').focus();
    return;
  }
  if (hls || audio) {
    // setupHls attaches its play/pause listeners asynchronously, so replay once it
    // is ready: otherwise its 'play' event has already fired and HLS never starts loading.
    setupHls(v, hls, src, audio).then(() => { if (_lbVideo === v) { v.pause(); v.play().catch(() => {}); } });
  } else { playFile(v, src); v.play().catch(() => {}); }
  _lbPrevFocus = document.activeElement;
  document.getElementById('lightbox-close').focus();
}
export function closeLightbox() {
  _lbDropVideo();
  lightbox.classList.remove('open', 'lb-loading', 'lb-video');
  lightboxImg.src = ''; lightboxImg.alt = ''; _lbReset();
  _lbGallery = null; _lbAlts = [];
  if (_lbPrevFocus?.isConnected) _lbPrevFocus.focus();
  _lbPrevFocus = null;
}

function _lbGoPrev(e) { e.stopPropagation(); if (_lbGallery && _lbIndex > 0) _lbShowIndex(_lbIndex - 1); }
function _lbGoNext(e) { e.stopPropagation(); if (_lbGallery && _lbIndex < _lbGallery.length - 1) _lbShowIndex(_lbIndex + 1); }
lightboxPrev.addEventListener('click', _lbGoPrev);
lightboxNext.addEventListener('click', _lbGoNext);
// Keep Tab inside the open lightbox: it's modal, so focus shouldn't wander to the page behind.
document.addEventListener('keydown', e => {
  if (e.key !== 'Tab' || !lightbox.classList.contains('open')) return;
  const btns = [...lightbox.querySelectorAll('button')].filter(b => !b.disabled && b.offsetParent !== null);
  if (!btns.length) return;
  const i = btns.indexOf(document.activeElement);
  const next = e.shiftKey ? (i <= 0 ? btns.length - 1 : i - 1) : (i === -1 || i === btns.length - 1 ? 0 : i + 1);
  e.preventDefault();
  btns[next].focus();
});
document.addEventListener('keydown', e => {
  if (!lightbox.classList.contains('open') || !_lbGallery) return;
  if (e.key === 'ArrowLeft') _lbGoPrev(e);
  else if (e.key === 'ArrowRight') _lbGoNext(e);
});

lightbox.addEventListener('click', () => { if (!_lbDragging) closeLightbox(); });
lightboxImg.addEventListener('click', e => e.stopPropagation());
for (const ev of ['load', 'error']) lightboxImg.addEventListener(ev, () => lightbox.classList.remove('lb-loading'));
document.getElementById('lightbox-close').addEventListener('click', e => { e.stopPropagation(); closeLightbox(); });

lightboxImg.addEventListener('wheel', e => {
  if (!lightbox.classList.contains('open')) return;
  e.preventDefault();
  const factor = e.deltaY < 0 ? 1.15 : 1 / 1.15;
  const newScale = Math.max(1, Math.min(8, _lbScale * factor));
  const rect = lightboxImg.getBoundingClientRect();
  const ox = e.clientX - (rect.left + rect.width / 2);
  const oy = e.clientY - (rect.top + rect.height / 2);
  _lbX = (_lbX - ox) * (newScale / _lbScale) + ox;
  _lbY = (_lbY - oy) * (newScale / _lbScale) + oy;
  _lbScale = newScale;
  if (_lbScale === 1) { _lbX = 0; _lbY = 0; }
  _lbApply();
}, { passive: false });

lightboxImg.addEventListener('dblclick', e => {
  e.stopPropagation();
  if (_lbScale > 1) { _lbScale = 1; _lbX = 0; _lbY = 0; }
  else {
    _lbScale = 2.5;
    const rect = lightboxImg.getBoundingClientRect();
    const ox = e.clientX - (rect.left + rect.width / 2);
    const oy = e.clientY - (rect.top + rect.height / 2);
    _lbX = -ox * (_lbScale - 1);
    _lbY = -oy * (_lbScale - 1);
  }
  _lbApply();
});

lightboxImg.addEventListener('mousedown', e => {
  if (_lbScale <= 1) return;
  e.preventDefault();
  _lbDragging = true; _lbDragX = e.clientX - _lbX; _lbDragY = e.clientY - _lbY;
  _lbApply();
});
document.addEventListener('mousemove', e => {
  if (!_lbDragging) return;
  _lbX = e.clientX - _lbDragX; _lbY = e.clientY - _lbDragY;
  _lbApply();
});
document.addEventListener('mouseup', () => { if (_lbDragging) { _lbDragging = false; _lbApply(); } });

lightboxImg.addEventListener('touchstart', e => {
  if (e.touches.length === 2) {
    _lbPinchDist = Math.hypot(e.touches[0].clientX - e.touches[1].clientX, e.touches[0].clientY - e.touches[1].clientY);
    _lbPinchScale = _lbScale;
  } else if (e.touches.length === 1 && _lbScale > 1) {
    _lbTouchX = e.touches[0].clientX; _lbTouchY = e.touches[0].clientY;
    _lbTouchInitX = _lbX; _lbTouchInitY = _lbY;
  }
}, { passive: true });
lightboxImg.addEventListener('touchmove', e => {
  if (e.touches.length === 2) {
    e.preventDefault();
    const d = Math.hypot(e.touches[0].clientX - e.touches[1].clientX, e.touches[0].clientY - e.touches[1].clientY);
    _lbScale = Math.max(1, Math.min(8, _lbPinchScale * (d / _lbPinchDist)));
    if (_lbScale === 1) { _lbX = 0; _lbY = 0; }
    _lbApply();
  } else if (e.touches.length === 1 && _lbScale > 1) {
    e.preventDefault();
    _lbX = _lbTouchInitX + (e.touches[0].clientX - _lbTouchX);
    _lbY = _lbTouchInitY + (e.touches[0].clientY - _lbTouchY);
    _lbApply();
  }
}, { passive: false });
