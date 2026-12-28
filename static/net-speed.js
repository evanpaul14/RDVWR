// How fast this visitor's connection has been, so a video starts at a quality it can sustain.
// Measured by hls.js while playing, remembered briefly for the next video and page load.
import { storeGet, storeSet } from './storage.js';

const KEY = 'bandwidthEstimate';
const MAX_AGE = 30 * 60 * 1000;  // networks change (Wi-Fi to mobile, VPN on or off): forget old numbers
const DEFAULT_BPS = 4e6;         // nothing known yet: enough for 720p; adaptive quality corrects it
const MAX_BPS = 2e7;             // cached segments "download" at absurd speeds
const SLOW_BPS = 2.5e6;          // below this a RedGifs HD file is likely to stall
const START_MARGIN = 0.8;        // leave headroom for the audio track and a dip in speed

export const saveData = () => !!globalThis.navigator?.connection?.saveData;

export function recordBandwidth(bps, now = Date.now()) {
  if (Number.isFinite(bps) && bps > 0) storeSet(KEY, `${Math.round(Math.min(bps, MAX_BPS))}@${now}`);
}

/** Best guess at the connection's speed in bits per second. */
export function bandwidthEstimate(now = Date.now()) {
  const [bps, at] = (storeGet(KEY) || '').split('@').map(Number);
  if (bps > 0 && now - at >= 0 && now - at < MAX_AGE) return bps;
  // Chromium only; describes the local network's recent traffic and tops out at 10.
  const downlink = globalThis.navigator?.connection?.downlink;
  return downlink > 0 ? Math.min(downlink * 1e6, DEFAULT_BPS) : DEFAULT_BPS;
}

/** A video just stalled: treat the connection as slow until something measures otherwise. */
export const noteStall = () => recordBandwidth(Math.min(bandwidthEstimate(), SLOW_BPS / 2));

export const isSlow = () => saveData() || bandwidthEstimate() < SLOW_BPS;

/**
 * Index of the best level the connection can sustain, else the smallest one. hls.js itself
 * falls back to the playlist's first entry, which for Reddit is the largest.
 */
export function pickStartLevel(levels, bps) {
  let best = -1, smallest = 0;
  levels.forEach((l, i) => {
    if (l.bitrate < levels[smallest].bitrate) smallest = i;
    if (l.bitrate <= bps * START_MARGIN && (best < 0 || l.bitrate > levels[best].bitrate)) best = i;
  });
  return best < 0 ? smallest : best;
}
