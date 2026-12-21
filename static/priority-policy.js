// Pure policy for media-priority.js (no DOM, so it can be unit-tested).
const MAX_AHEAD     = 2;      // read-ahead downloads in flight at once (on-screen ones don't count against it)
const MAX_LOW       = 3;      // low-priority downloads in flight at once
const LOW_MAX_WAIT  = 3000;   // ms a low job waits behind other media before it goes anyway
const LOW_RANGE     = 600;    // px from the screen a low job may start
const BEHIND_COST   = 3;      // distance multiplier for media the reader has already passed

/**
 * Pure policy: which of `jobs` ({ dist, low, waited }) may start now.
 * `dist` is px from the screen (0 = on screen). Context: { inflight, inflightHigh,
 * inflightLow, busy (on-screen media still loading), fast, paused, saveData, range }.
 * Returns { start: job[], blocked } where `blocked` means jobs are waiting on loads
 * that will finish, so the caller should look again soon.
 */
export function pickStarts(jobs, c) {
  if (c.paused) return { start: [], blocked: false };
  if (c.fast) return { start: [], blocked: true };
  const sorted = [...jobs].sort((a, b) => (a.low - b.low) || (a.dist - b.dist));
  const start = [];
  let inflight = c.inflight, high = c.inflightHigh, low = c.inflightLow;
  let highWaiting = false, blocked = false;
  for (const j of sorted) {
    if (!j.low) {
      if (j.dist === 0) { start.push(j); inflight++; high++; continue; }
      if (j.dist > c.range || c.saveData) continue;
      if (c.busy || inflight >= MAX_AHEAD) { highWaiting = true; blocked = true; continue; }
      start.push(j); inflight++; high++;
    } else {
      if (j.dist > LOW_RANGE || (c.saveData && j.dist > 0)) continue;
      const starved = j.waited > LOW_MAX_WAIT;
      if (low >= MAX_LOW) { blocked = true; continue; }
      if (!starved && (c.busy || high > 0 || highWaiting)) { blocked = true; continue; }
      start.push(j); low++;
    }
  }
  return { start, blocked };
}

/** Distance in px from the screen; media behind the reader is costlier than media ahead. */
export function screenDistance(rect, vh, scrollingDown = true) {
  if (rect.top >= vh) return (rect.top - vh) * (scrollingDown ? 1 : BEHIND_COST);
  if (rect.bottom <= 0) return -rect.bottom * (scrollingDown ? BEHIND_COST : 1) || 1;
  return 0;
}

