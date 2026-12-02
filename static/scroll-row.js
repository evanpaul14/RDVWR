// Tab rows that scroll sideways on a phone (sort bar, search tabs, comment sorts).
// The edge with more to scroll to fades out, so the row reads as scrollable, and a
// rebuilt row scrolls its active tab (and the time filter, which sits after it)
// into view instead of leaving it past the edge.

const visible = (row, el) => {
  const r = el.getBoundingClientRect(), box = row.getBoundingClientRect();
  return r.left >= box.left - 1 && r.right <= box.right + 1;
};

export function scrollRow(row) {
  if (!row) return;
  const update = () => {
    const max = row.scrollWidth - row.clientWidth;
    row.classList.toggle('fade-start', max > 1 && row.scrollLeft > 1);
    row.classList.toggle('fade-end', max > 1 && row.scrollLeft < max - 1);
  };
  // Position of an element's edges within the row's scrolled content.
  const span = el => {
    const r = el.getBoundingClientRect(), left = row.getBoundingClientRect().left - row.scrollLeft;
    return [r.left - left, r.right - left];
  };
  const reveal = () => {
    const active = row.querySelector('.active');
    const target = row.querySelector('.time-filter-wrap') || active;
    if (target && row.scrollWidth > row.clientWidth && !visible(row, target)) {
      const [, right] = span(target);
      let left = right - row.clientWidth + 16;
      // Keep the active tab in view too when it and the time filter both fit.
      if (active && active !== target) {
        const [activeLeft] = span(active);
        if (right - activeLeft + 32 <= row.clientWidth) left = Math.min(left, activeLeft - 16);
      }
      row.scrollLeft = Math.max(0, left);
    }
    update();
  };
  row.addEventListener('scroll', update, { passive: true });
  new MutationObserver(reveal).observe(row, { childList: true });
  if (typeof ResizeObserver !== 'undefined') new ResizeObserver(update).observe(row);
  reveal();
}
