// Exercise the real video module (media-video.js) with deterministic DOM/player adapters; no browser or network.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { suspendMedia, resumeMedia, disposeMedia } from '../static/media-lifecycle.js';

const observers = [], players = [];
global.document = { addEventListener() {}, querySelectorAll() { return []; } };
global.window = { addEventListener() {} };
global.IntersectionObserver = class {
  constructor(callback, options) { this.callback = callback; this.options = options; this.targets = new Set(); observers.push(this); }
  observe(node) { this.targets.add(node); }
  unobserve(node) { this.targets.delete(node); }
};
global.Hls = class {
  static isSupported() { return true; }
  static Events = { ERROR: 'error', MANIFEST_PARSED: 'manifest', LEVEL_SWITCHED: 'level', FRAG_BUFFERED: 'buffered' };
  static ErrorTypes = { NETWORK_ERROR: 'networkError', MEDIA_ERROR: 'mediaError' };
  constructor(config) { this.config = config; this.handlers = {}; this.levels = []; this.recoveries = 0; this.starts = 0; this.stops = 0; this.destroyed = 0; players.push(this); }
  loadSource(url) { this.url = url; }
  attachMedia(video) { this.video = video; }
  startLoad() { this.starts++; }
  stopLoad() { this.stops++; }
  destroy() { this.destroyed++; }
  on(event, fn) { this.handlers[event] = fn; }
  recoverMediaError() { this.recoveries++; }
};
const stub = source => 'data:text/javascript,' + encodeURIComponent(source);
const imports = {
  './media-lifecycle.js': new URL('../static/media-lifecycle.js', import.meta.url).href,
  './media-priority.js': stub('export function scheduleLoad(el, start) { (globalThis.__jobs ??= []).push({ el, start }); } export function whenSettled(fn) { fn(); }'),
  './state.js': stub('export const state = {}; export function setMutePref() {} export function setVolumePref() {}'),
  './settings.js': stub('export const settings = {};'),
  './utils.js': stub('export const BASE="", GALLERY_SWIPE_MIN=30; export const escHtml=x=>x, evictMap=()=>{}, renderPoll=()=>{}, veilWrap=()=>{}, realMediaUrl=x=>x, isLocalUrl=()=>true; export const directVideoUrl=url=>globalThis.__direct ? url.replace("/api/m/", "https://") : null;'),
  './net-speed.js': new URL('../static/net-speed.js', import.meta.url).href,
  './media-progressive.js': new URL('../static/media-progressive.js', import.meta.url).href,
};
let source = await readFile(new URL('../static/media-video.js', import.meta.url), 'utf8');
for (const [path, replacement] of Object.entries(imports)) source = source.replace(`'${path}'`, JSON.stringify(replacement));
const { initVideos } = await import(stub(source));

function card() {
  const video = new EventTarget();
  Object.assign(video, { dataset: {}, querySelectorAll: () => [],
    pause() { this.dispatchEvent(new Event('pause')); }, removeAttribute() {}, load() {},
  });
  const wrap = { dataset: { hls: '/playlist.m3u8' },
    querySelector: () => video,
    querySelectorAll: selector => selector === '*' || selector === 'video' ? [video] : [],
  };
  video.parentNode = wrap;
  return { wrap, video, container: { querySelectorAll: selector => selector === 'video' ? [video] : [wrap] } };
}
const flush = () => new Promise(resolve => setImmediate(resolve));

test('feed players initialize near the viewport, resume after sleep, and dispose once', async () => {
  const { wrap, video, container } = card();
  initVideos(container);
  assert.equal(players.length, 0, 'offscreen cards must not fetch manifests');
  const job = globalThis.__jobs.find(j => j.el === wrap);
  assert.ok(job, 'the player waits for its turn in the media priority queue');
  let freed = 0;
  job.start(() => freed++);
  await flush();
  assert.equal(players.length, 1);
  assert.equal(freed, 1, 'the queue slot frees once the player is built');
  const player = players[0];
  video.dispatchEvent(new Event('play'));
  assert.equal(player.starts, 1);
  suspendMedia(wrap);
  assert.ok(player.stops > 0);
  resumeMedia(wrap);
  video.dispatchEvent(new Event('play'));
  assert.equal(player.starts, 2);
  disposeMedia(wrap);
  disposeMedia(wrap);
  assert.equal(player.destroyed, 1);
});

test('queued visibility callbacks cannot initialize removed or sleeping cards', async () => {
  for (const action of [disposeMedia, suspendMedia]) {
    const { wrap, container } = card();
    initVideos(container);
    action(wrap);
    globalThis.__jobs.find(j => j.el === wrap).start(() => {});
    await flush();
    assert.equal(players.length, 1);
  }
});

// A player that is built and playing at 12s, with an mp4 to fall back on.
async function playing({ levels = [{ bitrate: 3e5 }, { bitrate: 1.7e6 }] } = {}) {
  const c = card();
  Object.assign(c.video, { paused: true, currentTime: 12, closest: () => null,
    play() { this.paused = false; this.dispatchEvent(new Event('play')); return Promise.resolve(); },
    pause() { this.paused = true; this.dispatchEvent(new Event('pause')); } });
  c.wrap.dataset.src = '/video.mp4';
  initVideos(c.container);
  globalThis.__jobs.find(j => j.el === c.wrap).start(() => {});
  await flush();
  const player = players.at(-1);
  player.levels = levels;
  c.video.play();
  return { ...c, player };
}
const networkError = extra => ({ fatal: true, type: 'networkError', response: { code: 0 }, ...extra });

test('pausing keeps buffering until another video plays or this one scrolls away', async () => {
  const a = await playing();
  a.video.pause();
  assert.equal(a.player.stops, 0);
  a.video.play();
  assert.equal(a.player.starts, 1, 'resuming does not restart the running download');
  a.video.pause();
  const b = await playing();
  assert.equal(a.player.stops, 1);
  b.video.pause();
  observers.find(o => o.targets.has(b.video)).callback([{ target: b.video, isIntersecting: false }]);
  assert.equal(b.player.stops, 1);
});

test('network failures are retried in place, then fall back to the mp4 at the same position', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const { player, video } = await playing();
  for (let i = 1; i <= 5; i++) {
    player.handlers.error(null, networkError());
    t.mock.timers.tick(16000);
    assert.equal(player.starts, 1 + i);
  }
  assert.equal(player.destroyed, 0);
  player.handlers.error(null, networkError());
  assert.equal(player.destroyed, 1);
  assert.equal(video.src, '/video.mp4');
  assert.equal(video.paused, false);
  video.currentTime = 0;
  video.dispatchEvent(new Event('loadedmetadata'));
  assert.equal(video.currentTime, 12);
});

test('a missing playlist falls back at once; a decode error is recovered first', async () => {
  const gone = await playing();
  gone.player.handlers.error(null, networkError({ response: { code: 404 } }));
  assert.equal(gone.player.destroyed, 1);
  const bad = await playing();
  bad.player.handlers.error(null, { fatal: true, type: 'mediaError' });
  assert.equal(bad.player.recoveries, 1);
  assert.equal(bad.player.destroyed, 0);
});

test('segments skip the server when allowed, and use it again after the CDN fails', async () => {
  globalThis.__direct = true;
  const { player } = await playing();
  const opened = [];
  const xhr = { open: (_m, url) => opened.push(url) };
  const url = '/api/m/v.redd.it/a/HLS_720.ts';
  player.config.xhrSetup(xhr, url);
  assert.deepEqual(opened, ['https://v.redd.it/a/HLS_720.ts']);
  player.handlers.error(null, networkError({ frag: { url }, response: { code: 403 } }));
  assert.equal(player.destroyed, 0, 'a refusal by the CDN is not final');
  player.config.xhrSetup(xhr, url);
  assert.equal(opened.length, 1);
  disposeMedia(player.video);
  globalThis.__direct = false;
});
