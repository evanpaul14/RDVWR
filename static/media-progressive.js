// Plain-file (mp4) playback that survives a bad connection: a failed download is retried
// from where it stopped, and one that keeps stalling moves to a smaller file if there is one.
import { ownMedia, mediaDisposed } from './media-lifecycle.js';
import { isSlow, noteStall } from './net-speed.js';

const MAX_RETRIES = 4;
const STALL_MS = 4000;

/** Put a video on `src`, continuing at `time` seconds. */
function load(video, src, time, playing) {
  video.src = src;
  if (time > 0) video.addEventListener('loadedmetadata', () => { video.currentTime = time; }, { once: true });
  if (playing) video.play().catch(() => {});
}

/** `sources` ordered best quality first; the one to start with depends on the connection. */
export const startSource = ({ hd, sd }) => (isSlow() && sd) || hd || sd;

/**
 * Play `src` in `video`. `lower` is a smaller file to use when `src` stalls or fails.
 * `time` and `playing` carry over from whatever the video was playing before.
 */
export function playFile(video, src, { lower = null, time = 0, playing = false } = {}) {
  let retries = 0, retryTimer = 0, stallTimer = 0, resumeAt = time, wantPlaying = playing;
  if (lower === src) lower = null;
  const clear = () => {
    clearTimeout(retryTimer); clearTimeout(stallTimer);
    retryTimer = stallTimer = 0;
    globalThis.removeEventListener?.('online', retry);
  };
  const reload = () => { clear(); if (!mediaDisposed(video)) load(video, src, resumeAt, wantPlaying); };
  function retry() { reload(); }
  const useLower = () => { src = lower; lower = null; };

  video.addEventListener('error', () => {
    if (retryTimer || mediaDisposed(video) || retries >= MAX_RETRIES) return;
    // A reload that fails before seeking reports 0: keep the position it was resuming from.
    resumeAt = video.currentTime || resumeAt;
    wantPlaying = !video.paused || wantPlaying;
    if (lower) useLower();
    retryTimer = setTimeout(retry, 1000 * 2 ** retries++);
    // Back online: no need to sit out the rest of the delay.
    globalThis.addEventListener?.('online', retry);
  });
  video.addEventListener('waiting', () => {
    clearTimeout(stallTimer);
    if (!lower) return;
    stallTimer = setTimeout(() => {
      if (!lower || video.paused || video.seeking || video.readyState >= 3 || mediaDisposed(video)) return;
      noteStall();
      resumeAt = video.currentTime || resumeAt;
      wantPlaying = true;
      useLower();
      reload();
    }, STALL_MS);
  });
  video.addEventListener('playing', () => { clearTimeout(stallTimer); wantPlaying = false; });
  video.addEventListener('pause', () => { clearTimeout(stallTimer); if (!retryTimer) wantPlaying = false; });
  ownMedia(video, { suspend: () => clearTimeout(stallTimer), dispose: clear });
  load(video, src, time, playing);
}
