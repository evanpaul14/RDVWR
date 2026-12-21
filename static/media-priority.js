// Decides which heavy media starts downloading, and when, so what the reader is looking at
// or about to scroll to wins bandwidth over everything else. Browsers fetch lazy images by
// a fixed distance and start every gif video's download as soon as it plays, with no
// notion of "on screen first", "ahead of where I'm scrolling" or "I'm just flinging past".
//
// A job is an element plus a `start(done)` function that begins its download and calls
// `done` once it has settled. Jobs start in this order:
//   1. on screen: immediately (unless the page is being flung past, then once it settles)
//   2. just ahead of the scroll direction, nearest first, only a couple at a time and only
//      while nothing on screen is still loading; behind the reader counts as far away
//   3. low-priority jobs (gallery gif previews): only when everything above is idle
import { pickStarts, screenDistance } from './priority-policy.js';
import { observeMedia, unobserveMedia, mediaDisposed, mediaSleeping } from './media-lifecycle.js';

const FAST_SCROLL   = 2.5;    // px/ms; faster than this the page is being flung past
const SETTLE_MS     = 120;    // scroll quiet time before held jobs start
const POLL_MS       = 250;    // re-check while jobs wait on in-flight loads
const FAILSAFE_MS   = 12000;  // a job that never reports done stops holding a slot

// ── DOM side ───────────────────────────────────────────────────────────────
const pending = new Map();    // el -> { start, low, since } waiting near the screen
const inflight = new Map();   // el -> { low } started, not yet done
let lastY = 0, down = true, lastScrollAt = 0, fast = false, fastEvents = 0;
const settledCallbacks = [];
let pumpTimer = 0, settleTimer = 0;

const lightboxOpen = () => !!document.getElementById('lightbox')?.classList.contains('open');
const saveData = () => !!navigator.connection?.saveData;

// On-screen images and videos that haven't finished loading: reading-order media comes first.
function onScreenBusy() {
  const vh = window.innerHeight;
  for (const el of document.querySelectorAll('img:not(.gallery-thumb):not([data-gif-img-obs]), video')) {
    const busy = el.tagName === 'IMG' ? !el.complete : (el.readyState < 3 && !el.paused && el.networkState === 2);
    if (!busy) continue;
    if (inflight.has(el)) continue;
    const r = el.getBoundingClientRect();
    if (r.width && r.bottom > 0 && r.top < vh) return true;
  }
  return false;
}

const _jobs = new WeakMap();
const _observer = new IntersectionObserver(entries => {
  for (const { target, isIntersecting } of entries) {
    const job = _jobs.get(target);
    if (!job || job.started) continue;
    if (isIntersecting) { if (!pending.has(target)) pending.set(target, { ...job, since: performance.now() }); }
    else pending.delete(target);
  }
  schedulePump(0);
}, { rootMargin: '2000px 0px' });

function schedulePump(ms) {
  if (pumpTimer && ms > 0) return;
  clearTimeout(pumpTimer);
  pumpTimer = setTimeout(pump, ms);
}

function pump() {
  pumpTimer = 0;
  if (!pending.size) return;
  const vh = window.innerHeight, now = performance.now();
  const jobs = [];
  for (const [el, j] of pending) {
    if (!el.isConnected || mediaDisposed(el) || mediaSleeping(el)) { pending.delete(el); continue; }
    const rect = el.getBoundingClientRect();
    if (!rect.width && !rect.height) continue;   // hidden (another view is showing)
    jobs.push({ el, low: j.low, dist: screenDistance(rect, vh, down), waited: now - j.since });
  }
  let nHigh = 0, nLow = 0;
  for (const j of inflight.values()) j.low ? nLow++ : nHigh++;
  const { start, blocked } = pickStarts(jobs, {
    inflight: inflight.size, inflightHigh: nHigh, inflightLow: nLow,
    busy: onScreenBusy(), fast, paused: lightboxOpen(), saveData: saveData(), range: vh * 1.25,
  });
  for (const { el } of start) runJob(el);
  if (blocked && !fast) schedulePump(POLL_MS);
}

function runJob(el) {
  const job = pending.get(el);
  pending.delete(el);
  if (!job) return;
  job.started = true;
  _jobs.get(el).started = true;
  unobserveMedia(_observer, el);
  inflight.set(el, { low: job.low });
  let finished = false;
  const done = () => {
    if (finished) return;
    finished = true;
    clearTimeout(fail);
    inflight.delete(el);
    schedulePump(0);
  };
  const fail = setTimeout(done, FAILSAFE_MS);
  try { job.start(done); } catch { done(); }
}

window.addEventListener('scroll', () => {
  const now = performance.now(), y = window.scrollY, dt = Math.max(now - lastScrollAt, 1);
  if (y !== lastY) down = y > lastY;
  // One big jump (j/k, a scrollbar click) is not a fling; it takes two fast events in a row.
  fastEvents = Math.abs(y - lastY) / dt > FAST_SCROLL && dt < 100 ? fastEvents + 1 : 0;
  fast = fastEvents >= 2;
  lastY = y; lastScrollAt = now;
  clearTimeout(settleTimer);
  settleTimer = setTimeout(() => { fast = false; fastEvents = 0; schedulePump(0); settledCallbacks.splice(0).forEach(fn => fn()); }, SETTLE_MS);
  if (!fast) schedulePump(POLL_MS / 2);
}, { passive: true });

// The lightbox gets the bandwidth; held jobs resume when it closes.
const _lb = document.getElementById('lightbox');
if (_lb) new MutationObserver(() => { if (!lightboxOpen()) schedulePump(0); })
  .observe(_lb, { attributes: true, attributeFilter: ['class'] });

/**
 * Queue `start(done)` for `el`. It runs when `el` is on screen or soon to be, per the order
 * above. `low` jobs wait for everything else. Safe to call again for the same element.
 */
export function scheduleLoad(el, start, { low = false } = {}) {
  if (_jobs.get(el)?.started) return;
  _jobs.set(el, { start, low, started: false });
  observeMedia(_observer, el);
}

/** Drop a queued job (the element no longer needs its load). */
export function cancelLoad(el) {
  _jobs.delete(el);
  pending.delete(el);
  unobserveMedia(_observer, el);
}

/** Run `fn` now, or once the page stops being flung past. */
export function whenSettled(fn) {
  if (!fast) fn(); else settledCallbacks.push(fn);
}

/** Speculative loads (prefetching what the reader may open next) must respect these. */
export const prefetchAllowed = () => !saveData() && !lightboxOpen() && !fast;
