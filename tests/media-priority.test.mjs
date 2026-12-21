import { test } from 'node:test';
import assert from 'node:assert/strict';
import { pickStarts, screenDistance } from '../static/priority-policy.js';

const ctx = (over = {}) => ({ inflight: 0, inflightHigh: 0, inflightLow: 0, busy: false,
  fast: false, paused: false, saveData: false, range: 1000, ...over });
const job = (id, dist, extra = {}) => ({ id, dist, low: false, waited: 0, ...extra });
const ids = r => r.start.map(j => j.id);

test('on-screen jobs always start; read-ahead is capped and nearest first', () => {
  const r = pickStarts([job('far', 900), job('on', 0), job('near', 200), job('mid', 500)], ctx());
  assert.deepEqual(ids(r), ['on', 'near']);   // the cap of 2 in flight counts the on-screen job
});

test('nothing ahead starts while on-screen media is still loading', () => {
  assert.deepEqual(ids(pickStarts([job('a', 300)], ctx({ busy: true }))), []);
  assert.deepEqual(ids(pickStarts([job('a', 300)], ctx({ inflight: 2, inflightHigh: 2 }))), []);
});

test('a fling holds everything, even on-screen jobs, and asks to be rechecked', () => {
  const r = pickStarts([job('on', 0)], ctx({ fast: true }));
  assert.deepEqual(ids(r), []);
  assert.equal(r.blocked, true);
});

test('low-priority jobs wait for high ones, then go after the starvation limit', () => {
  const low = (d, waited = 0) => job('low', d, { low: true, waited });
  assert.deepEqual(ids(pickStarts([job('v', 0), low(0)], ctx())), ['v']);
  assert.deepEqual(ids(pickStarts([low(0)], ctx({ busy: true }))), []);
  assert.deepEqual(ids(pickStarts([low(0, 3500)], ctx({ busy: true }))), ['low']);
  assert.deepEqual(ids(pickStarts([low(0)], ctx())), ['low']);
  assert.deepEqual(ids(pickStarts([low(900)], ctx())), []);   // too far for a low job
});

test('data saver loads only what is on screen', () => {
  assert.deepEqual(ids(pickStarts([job('on', 0), job('ahead', 300)], ctx({ saveData: true }))), ['on']);
});

test('a paused scheduler (lightbox open) starts nothing', () => {
  assert.deepEqual(ids(pickStarts([job('on', 0)], ctx({ paused: true }))), []);
});

test('media behind the reader is costlier than media ahead', () => {
  const ahead = { top: 1300, bottom: 1700 }, behind = { top: -700, bottom: -300 };
  assert.equal(screenDistance({ top: 100, bottom: 400 }, 1000), 0);
  assert.ok(screenDistance(behind, 1000, true) > screenDistance(ahead, 1000, true));
  assert.ok(screenDistance(ahead, 1000, false) > screenDistance(behind, 1000, false));
});
