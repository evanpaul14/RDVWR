// Video playback: HLS players (loaded lazily) with a quality menu, separate Reddit
// audio tracks kept in sync, the shared mute/volume preference, and pausing or
// unloading animated media that scrolls out of view.
import { ownMedia, observeMedia, unobserveMedia, mediaDisposed, mediaSleeping } from './media-lifecycle.js';
import { scheduleLoad, whenSettled } from './media-priority.js';
import { state, setMutePref, setVolumePref } from './state.js';
import { BASE, directVideoUrl } from './utils.js';
import { bandwidthEstimate, recordBandwidth, pickStartLevel, saveData } from './net-speed.js';
import { playFile } from './media-progressive.js';

export function trackVideoMute(v) {
  if (v.dataset.muteTracked) return;
  v.dataset.muteTracked = '1';
  ownMedia(v, {
    suspend: () => v.pause(),
    dispose: () => { v.pause(); v.removeAttribute('src'); v.load(); },
  });
  v.volume = state.userVolume;
  v.muted = state.userPrefersMuted;
  v.addEventListener('volumechange', () => {
    if (v.volume !== state.userVolume) {
      setVolumePref(v.volume);
      document.querySelectorAll('video[data-mute-tracked]').forEach(other => {
        if (other !== v) other.volume = v.volume;
      });
    }
    const nowMuted = v.muted || v.volume === 0;
    if (nowMuted !== state.userPrefersMuted) {
      setMutePref(nowMuted);
      document.querySelectorAll('video[data-mute-tracked]').forEach(other => {
        if (other !== v) other.muted = nowMuted;
      });
    }
  });
}

const MAX_AUDIO_DRIFT = 0.3;  // seconds

export function syncAudio(videoEl, audioSrc) {
  const audio = new Audio(audioSrc);
  audio.preload = 'none';
  audio.volume = videoEl.volume;
  audio.muted = videoEl.muted;
  ownMedia(videoEl, {
    suspend: () => audio.pause(),
    dispose: () => { audio.pause(); audio.removeAttribute('src'); audio.load(); },
  });
  const follow = () => {
    // Seeking drops the audio's buffer, so only do it when the two have really drifted apart.
    if (Math.abs(audio.currentTime - videoEl.currentTime) > MAX_AUDIO_DRIFT) audio.currentTime = videoEl.currentTime;
  };
  const play = () => { follow(); audio.play().catch(() => {}); };
  videoEl.addEventListener('play', play);
  // A video that runs out of data stalls without pausing: hold the audio until it resumes.
  videoEl.addEventListener('waiting', () => audio.pause());
  videoEl.addEventListener('playing', play);
  videoEl.addEventListener('pause', () => audio.pause());
  videoEl.addEventListener('seeked', () => { audio.currentTime = videoEl.currentTime; });
  videoEl.addEventListener('timeupdate', () => { if (!audio.paused && !audio.seeking && audio.readyState >= 3) follow(); });
  videoEl.addEventListener('ratechange', () => { audio.playbackRate = videoEl.playbackRate; });
  videoEl.addEventListener('volumechange', () => { audio.volume = videoEl.volume; audio.muted = videoEl.muted; });
}

let _hlsPromise = null;
function _ensureHls() {
  if (typeof Hls !== 'undefined') return Promise.resolve();
  if (_hlsPromise) return _hlsPromise;
  const load = () => new Promise((resolve, reject) => {
    const s = document.createElement('script');
    // Cache-busted via mtime so a deploy that changes hls.min.js (e.g. swapping the
    // vendored build) doesn't keep serving stale bytes to browsers that already
    // cached this URL under the 1-week static max-age.
    const v = window.__HLS_JS_V__;
    s.src = v ? `${BASE}/static/hls.min.js?v=${encodeURIComponent(v)}` : `${BASE}/static/hls.min.js`;
    s.onload = resolve;
    s.onerror = () => { s.remove(); reject(new Error('hls.js failed to load')); };
    document.head.appendChild(s);
  });
  // One dropped request must not leave every later video without a player.
  _hlsPromise = load().catch(() => new Promise(r => setTimeout(r, 1000)).then(load))
    .catch(e => { _hlsPromise = null; throw e; });
  return _hlsPromise;
}

const MAX_NETWORK_RETRIES = 5;    // per outage; loading a segment resets the count
const MAX_MANIFEST_RETRIES = 2;   // then the mp4, which may come from another host
const MAX_MEDIA_RECOVERIES = 2;
const DIRECT_RETRY_MS = 5 * 60 * 1000;
let _directFailedAt = -Infinity;  // when Reddit's CDN last couldn't be reached directly

const _bufferingPaused = new Map();  // video -> stop(), players still downloading while paused
const _pausedObserver = new IntersectionObserver(entries => {
  // Paused and scrolled away (or its view was hidden): stop spending bandwidth on it.
  entries.forEach(e => { if (!e.isIntersecting && e.target.paused) _bufferingPaused.get(e.target)?.(); });
}, { rootMargin: '1000px 0px' });

const directSource = url => performance.now() - _directFailedAt > DIRECT_RETRY_MS ? directVideoUrl(url) : null;

function hlsConfig() {
  return {
    autoStartLoad: false,
    // hls.js keeps everything already played by default, so a long video would hold its
    // whole decoded-so-far length in memory.
    backBufferLength: 30,
    // The start level is set from this (see pickStartLevel), so skip hls.js's own test, which
    // downloads the first segment twice.
    testBandwidth: false,
    abrEwmaDefaultEstimate: bandwidthEstimate(),
    // As hls.js's defaults, but patient with the first byte: aborting a request that was
    // only queued behind others on a slow or relayed link makes the congestion worse.
    fragLoadPolicy: { default: {
      maxTimeToFirstByteMs: 20000, maxLoadTimeMs: 120000,
      timeoutRetry: { maxNumRetry: 4, retryDelayMs: 0, maxRetryDelayMs: 0 },
      errorRetry: { maxNumRetry: 6, retryDelayMs: 1000, maxRetryDelayMs: 8000 },
    } },
    // With DIRECT_VIDEO=1, segments come straight from Reddit's CDN instead of crossing the
    // link to this server, unless that has just failed.
    xhrSetup: (xhr, url) => {
      const direct = directSource(url);
      if (direct) xhr.open('GET', direct, true);
    },
  };
}

export async function setupHls(videoEl, hlsUrl, fallback, audioSrc) {
  if (hlsUrl) {
    try { await _ensureHls(); } catch { /* native HLS or the mp4 below */ }
  }
  if (mediaDisposed(videoEl)) return;
  const playFallback = (time, playing) => {
    playFile(videoEl, fallback, { time, playing });
    if (audioSrc) syncAudio(videoEl, audioSrc);
  };
  if (hlsUrl && typeof Hls !== 'undefined' && Hls.isSupported()) {
    const hls = new Hls(hlsConfig());
    let active = true, loading = false, manifestFailed = false;
    let networkRetries = 0, mediaRecoveries = 0, retryTimer = 0;
    const clearRetry = () => {
      clearTimeout(retryTimer); retryTimer = 0;
      globalThis.removeEventListener?.('online', retry);
    };
    const load = () => {
      clearRetry();
      if (manifestFailed) { manifestFailed = false; hls.loadSource(hlsUrl); }
      loading = true;
      hls.startLoad();
    };
    function retry() {
      if (!active || mediaSleeping(videoEl)) return;
      if (loading) load();
      else if (manifestFailed) { clearRetry(); manifestFailed = false; hls.loadSource(hlsUrl); }
    }
    const start = () => {
      if (!active || mediaSleeping(videoEl)) return;
      // The video being watched gets the bandwidth, not ones left paused.
      for (const [v, stopOther] of [..._bufferingPaused]) if (v !== videoEl) stopOther();
      _bufferingPaused.delete(videoEl);
      // Restarting a running load would throw away the segment being downloaded.
      if (!loading || retryTimer) load();
    };
    const stop = () => {
      if (!active) return;
      _bufferingPaused.delete(videoEl);
      loading = false;
      clearRetry();
      hls.stopLoad();
    };
    // Pausing to let a video buffer is how people cope with a slow connection, so keep going.
    const onPause = () => {
      if (!active || !loading) return;
      if (saveData()) stop(); else _bufferingPaused.set(videoEl, stop);
    };
    const destroy = () => {
      if (!active) return;
      stop();
      active = false;
      unobserveMedia(_pausedObserver, videoEl);
      videoEl.removeEventListener('play', start);
      videoEl.removeEventListener('pause', onPause);
      hls.destroy();
    };
    videoEl.addEventListener('play', start);
    videoEl.addEventListener('pause', onPause);
    observeMedia(_pausedObserver, videoEl);
    ownMedia(videoEl, {
      suspend: stop,
      dispose: destroy,
    });
    hls.loadSource(hlsUrl); hls.attachMedia(videoEl);
    hls.on(Hls.Events.FRAG_BUFFERED, () => {
      networkRetries = 0;
      recordBandwidth(hls.bandwidthEstimate);
    });
    // True when the player can carry on; false when only the mp4 is left.
    const recover = (data, wasDirect) => {
      if (data.type === Hls.ErrorTypes.MEDIA_ERROR && hls.levels.length && mediaRecoveries < MAX_MEDIA_RECOVERIES) {
        mediaRecoveries++;
        const playing = !videoEl.paused;   // recovering re-attaches the video, which pauses it
        hls.recoverMediaError();
        if (playing) videoEl.play().catch(() => {});
        return true;
      }
      if (data.type !== Hls.ErrorTypes.NETWORK_ERROR) return false;
      const code = data.response?.code;
      if (!wasDirect && code >= 400 && code < 500 && code !== 408 && code !== 429) return false;   // it's gone
      manifestFailed = !hls.levels.length;
      const offline = globalThis.navigator?.onLine === false;
      if (!offline && networkRetries >= (manifestFailed ? MAX_MANIFEST_RETRIES : MAX_NETWORK_RETRIES)) return false;
      clearRetry();
      retryTimer = setTimeout(retry, Math.min(1000 * 2 ** networkRetries, 15000));
      if (!offline) networkRetries++;
      globalThis.addEventListener?.('online', retry);
      return true;
    };
    hls.on(Hls.Events.ERROR, (_ev, data) => {
      const wasDirect = data.type === Hls.ErrorTypes.NETWORK_ERROR && !!data.frag && !!directSource(data.frag.url);
      // Being offline says nothing about the CDN; otherwise the retry goes through this server.
      if (wasDirect && globalThis.navigator?.onLine !== false) _directFailedAt = performance.now();
      if (!data.fatal || recover(data, wasDirect)) return;
      // Destroying the player resets the video, so note where it was first.
      const time = videoEl.currentTime, playing = !videoEl.paused;
      destroy();
      if (fallback) {
        const wrap = videoEl.closest('[data-hls]');
        if (wrap) wrap.querySelectorAll('.hls-quality-btn, .hls-quality-menu').forEach(el => el.remove());
        playFallback(time, playing);
      }
    });
    hls.on(Hls.Events.MANIFEST_PARSED, (_ev, data) => {
      hls.startLevel = pickStartLevel(data.levels, saveData() ? 0 : bandwidthEstimate());
    });
    hls.on(Hls.Events.MANIFEST_PARSED, (_ev, data) => {
      if (data.levels.length < 2) return;
      const wrap = videoEl.closest('[data-hls]');
      if (!wrap) return;
      const seen = new Map();
      data.levels.forEach((l, i) => {
        const key = l.height || `${Math.round(l.bitrate / 1000)}k`;
        const prev = seen.get(key);
        if (!prev || l.bitrate > prev.bitrate) seen.set(key, { idx: i, bitrate: l.bitrate, height: l.height });
      });
      const levels = [...seen.values()].map(l => ({
        idx: l.idx,
        label: l.height ? `${l.height}p` : `${Math.round(l.bitrate / 1000)}k`,
      }));
      const labelByIdx = new Map(levels.map(l => [l.idx, l.label]));
      const btn = document.createElement('button');
      btn.className = 'hls-quality-btn';
      btn.textContent = 'auto';
      btn.title = 'Video quality';
      const menu = document.createElement('div');
      menu.className = 'hls-quality-menu';
      menu.innerHTML = `<button class="hls-ql active" data-level="-1">Auto</button>` +
        levels.map(l => `<button class="hls-ql" data-level="${l.idx}">${l.label}</button>`).join('');
      wrap.append(btn, menu);
      const hideBtn = () => { if (!menu.classList.contains('open')) btn.style.opacity = ''; };
      wrap.addEventListener('mouseenter', () => { btn.style.opacity = '1'; }, { passive: true });
      wrap.addEventListener('mouseleave', hideBtn, { passive: true });
      btn.addEventListener('click', e => { e.stopPropagation(); menu.classList.toggle('open'); });
      const onDocClick = () => {
        if (!document.body.contains(menu)) { document.removeEventListener('click', onDocClick); return; }
        menu.classList.remove('open');
        hideBtn();
      };
      document.addEventListener('click', onDocClick, { passive: true });
      menu.addEventListener('click', e => {
        const ql = e.target.closest('.hls-ql');
        if (!ql) return;
        const lvl = parseInt(ql.dataset.level, 10);
        // Back to auto: keep what is already buffered instead of downloading it again.
        if (lvl === -1) hls.loadLevel = -1; else hls.currentLevel = lvl;
        menu.querySelectorAll('.hls-ql').forEach(b => b.classList.toggle('active', b === ql));
        btn.textContent = lvl === -1 ? 'auto' : (labelByIdx.get(lvl) ?? 'auto');
        menu.classList.remove('open');
        hideBtn();
      });
      hls.on(Hls.Events.LEVEL_SWITCHED, (_ev2, d) => {
        if (hls.autoLevelEnabled) btn.textContent = `auto (${labelByIdx.get(d.level) ?? ''})`;
      });
    });
  } else if (hlsUrl && videoEl.canPlayType('application/vnd.apple.mpegurl')) {
    if (fallback) {
      videoEl.addEventListener('error', () => {
        if (!mediaDisposed(videoEl)) playFallback(videoEl.currentTime, !videoEl.paused);
      }, { once: true });
    }
    videoEl.src = hlsUrl;
  } else if (fallback) {
    playFallback(0, !videoEl.paused);
  }
}

// play() starts a download by itself, so it waits out a fling like the queued loads do.
const _gifInView = new WeakSet();
const _gifObserver = new IntersectionObserver((entries) => {
  entries.forEach(entry => {
    const v = entry.target;
    if (mediaDisposed(v) || mediaSleeping(v)) return;
    if (entry.isIntersecting) {
      _gifInView.add(v);
      whenSettled(() => {
        if (_gifInView.has(v) && !mediaDisposed(v) && !mediaSleeping(v) && !_reduceMotion()) v.play().catch(() => {});
      });
    } else {
      _gifInView.delete(v);
      v.pause();
    }
  });
}, { threshold: 0.1 });

// Reduced motion: gif videos stay paused (they keep their controls) instead of autoplaying.
function _reduceMotion() {
  return !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
}

// Animated <img> gifs (giphy embeds in comments) have no play/pause API and decode
// every frame forever once loaded, even off-screen — a thread with many gif reactions
// tanks scroll performance. Drop the src when scrolled away and restore it on return.
// These <img> tags have no reserved size, so dropping the src would collapse them —
// the rendered size is pinned first, and the unload is delayed (cancelled if the gif
// re-enters view first) so a quick scroll pass doesn't reflow the thread.
const _imgGifUnloadTimers = new WeakMap();
const _IMG_GIF_UNLOAD_DELAY = 1500;
const _imgGifObserver = new IntersectionObserver((entries) => {
  entries.forEach(entry => {
    const img = entry.target;
    if (mediaDisposed(img) || mediaSleeping(img)) return;
    if (entry.isIntersecting) {
      const t = _imgGifUnloadTimers.get(img);
      if (t) { clearTimeout(t); _imgGifUnloadTimers.delete(img); }
      if (!img.src && img.dataset.gifSrc) {
        // Keep the pinned size until the gif has decoded, so it doesn't collapse mid-reload.
        img.addEventListener('load', () => { img.style.width = img.style.height = ''; }, { once: true });
        img.src = img.dataset.gifSrc;
      }
    } else if (img.src && !_imgGifUnloadTimers.has(img)) {
      _imgGifUnloadTimers.set(img, setTimeout(() => {
        _imgGifUnloadTimers.delete(img);
        if (img.src) {
          // Pin the rendered size so removing the src doesn't collapse the img and shift the thread.
          const r = img.getBoundingClientRect();
          if (r.width && r.height) { img.style.width = `${r.width}px`; img.style.height = `${r.height}px`; }
          img.dataset.gifSrc = img.src;
          img.removeAttribute('src');
        }
      }, _IMG_GIF_UNLOAD_DELAY));
    }
  });
}, { rootMargin: '200px' });

export function initGifImages(container) {
  container.querySelectorAll('img.gif-anim-img:not([data-gif-img-obs])').forEach(img => {
    img.dataset.gifImgObs = '1';
    const clearTimer = () => {
      clearTimeout(_imgGifUnloadTimers.get(img));
      _imgGifUnloadTimers.delete(img);
    };
    ownMedia(img, { suspend: clearTimer, dispose: clearTimer });
    observeMedia(_imgGifObserver, img);
  });
}

// Start a video's download ahead of its being played, so it is ready on arrival: 'auto'
// buffers the start (gif videos), 'metadata' just enough to size it and show a frame.
// Resolves once the browser has what it asked for (or given up), freeing the scheduler's slot.
export function warmVideo(v, preload = 'auto') {
  return new Promise(resolve => {
    if (!v.isConnected || !v.src) { resolve(); return; }
    const events = [preload === 'auto' ? 'canplay' : 'loadedmetadata', 'error', 'suspend', 'abort', 'emptied'];
    let timer = 0, probe = 0;
    const finish = () => {
      events.forEach(e => v.removeEventListener(e, finish));
      clearTimeout(timer); clearTimeout(probe);
      resolve();
    };
    events.forEach(e => v.addEventListener(e, finish, { once: true }));
    // A slow source shouldn't hold a queue slot for long; a browser that ignored the
    // preload change (iOS Safari) never loads at all, so don't wait for it.
    timer = setTimeout(finish, preload === 'auto' ? 8000 : 4000);
    probe = setTimeout(() => { if (v.networkState === 0 || v.networkState === 3) finish(); }, 1500);
    v.preload = preload;
  });
}

export function initGifVideos(container) {
  container.querySelectorAll('video[autoplay]:not([data-gif-obs])').forEach(v => {
    v.dataset.gifObs = '1';
    v.removeAttribute('autoplay');
    observeMedia(_gifObserver, v);
    if (v.getAttribute('preload') === 'none') {
      if (_reduceMotion()) v.preload = 'metadata';   // stays paused: just show its first frame
      else scheduleLoad(v, done => warmVideo(v).then(done));
    }

  });
}

async function _buildHlsWrap(wrap) {
  if (wrap.dataset.hlsInit) return;
  wrap.dataset.hlsInit = '1';
  const v = wrap.querySelector('video');
  if (v) {
    if (wrap.dataset.poster) v.poster = wrap.dataset.poster;
    await setupHls(v, wrap.dataset.hls, wrap.dataset.src, wrap.dataset.audio);
  }
}

// Feed and comment videos only attach HLS when their turn comes in the media priority
// queue. Attaching even with autoStartLoad disabled fetches a manifest (and the first
// time, hls.js itself), so defer the player until the video is on screen or about to be.
function _scheduleHlsBuild(wrap) {
  scheduleLoad(wrap, done => {
    if (mediaDisposed(wrap) || mediaSleeping(wrap)) { done(); return; }
    _buildHlsWrap(wrap).then(done, done);
  });
}
export function initVideos(container) {
  container.querySelectorAll('[data-hls]:not([data-hls-init]):not([data-hls-obs])').forEach(wrap => {
    wrap.dataset.hlsObs = '1';
    _scheduleHlsBuild(wrap);
  });
  container.querySelectorAll('video').forEach(trackVideoMute);
}
