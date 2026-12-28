import { test } from 'node:test';
import assert from 'node:assert/strict';

const store = new Map();
globalThis.localStorage = { getItem: k => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) };
const { pickStartLevel, recordBandwidth, bandwidthEstimate, noteStall, isSlow } = await import('../static/net-speed.js');
const { playFile, startSource } = await import('../static/media-progressive.js');

test('start level fits the connection, else the smallest whatever the playlist order', () => {
  const levels = [{ bitrate: 1700e3 }, { bitrate: 310e3 }, { bitrate: 1000e3 }];
  assert.equal(pickStartLevel(levels, 4e6), 0);
  assert.equal(pickStartLevel(levels, 1.5e6), 2);
  assert.equal(pickStartLevel(levels, 1e5), 1);
});

test('measured speed is remembered for a while, and a stall marks the connection slow', () => {
  recordBandwidth(9e6, 1000);
  assert.equal(bandwidthEstimate(2000), 9e6);
  assert.notEqual(bandwidthEstimate(1000 + 3600e3), 9e6);
  recordBandwidth(NaN);
  recordBandwidth(9e6);
  assert.equal(startSource({ hd: 'hd', sd: 'sd' }), 'hd');
  noteStall();
  assert.ok(isSlow());
  assert.equal(startSource({ hd: 'hd', sd: 'sd' }), 'sd');
  assert.equal(startSource({ hd: 'hd', sd: null }), 'hd');
});

function fakeVideo() {
  return Object.assign(new EventTarget(), { paused: false, currentTime: 0, readyState: 1, plays: 0,
    play() { this.plays++; this.paused = false; return Promise.resolve(); } });
}

test('a stalled video moves to the smaller file where it was', t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const v = fakeVideo();
  playFile(v, 'hd', { lower: 'sd' });
  v.currentTime = 7;
  v.dispatchEvent(new Event('waiting'));
  t.mock.timers.tick(3000);
  v.dispatchEvent(new Event('playing'));
  t.mock.timers.tick(5000);
  assert.equal(v.src, 'hd', 'a short hiccup changes nothing');
  v.dispatchEvent(new Event('waiting'));
  t.mock.timers.tick(4000);
  assert.equal(v.src, 'sd');
  v.currentTime = 0;
  v.dispatchEvent(new Event('loadedmetadata'));
  assert.equal(v.currentTime, 7);
});

test('failed downloads are retried a limited number of times', t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const v = fakeVideo();
  let loads = 0;
  Object.defineProperty(v, 'src', { set() { loads++; } });
  playFile(v, 'a');
  for (let i = 0; i < 8; i++) { v.dispatchEvent(new Event('error')); t.mock.timers.tick(20000); }
  assert.equal(loads, 5);
});
