// A card footer stays on one line: a link domain that doesn't fit is swapped for
// one without its subdomains (data-short, from render.js).

function _fit(right) {
  const text = right.querySelector('.ext-link span');
  if (!text || !right.clientWidth) return;   // detached or hidden
  text.textContent = text.parentElement.title;
  if (text.scrollWidth > text.clientWidth) text.textContent = text.dataset.short;
}

export function initDomainFit(root) {
  if (typeof ResizeObserver === 'undefined') return;
  // Watches the footer half, whose width doesn't depend on which text is shown.
  const sizes = new ResizeObserver(entries => entries.forEach(e => _fit(e.target)));
  const watch = node => node.querySelectorAll('.ext-link').forEach(a => sizes.observe(a.parentElement));
  watch(root);
  new MutationObserver(records => {
    for (const r of records) for (const n of r.addedNodes) if (n.nodeType === 1) watch(n.parentElement || n);
  }).observe(root, { childList: true, subtree: true });
  // A late web font changes the text's width without resizing anything.
  document.fonts?.ready.then(() => root.querySelectorAll('.ext-link').forEach(a => _fit(a.parentElement)));
}
