// Shared button icons, so the same action draws the same glyph everywhere.
// Icon-only buttons carry their own aria-label/title; the SVGs are aria-hidden.

const svg = (size, viewBox, body, attrs = '') =>
  `<svg width="${size}" height="${size}" viewBox="${viewBox}" fill="none" aria-hidden="true"${attrs}>${body}</svg>`;

export const closeIcon = (size = 14) =>
  svg(size, '0 0 14 14', '<path d="M1 1l12 12M13 1L1 13" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>');

export const chevronLeft = (size = 14) =>
  svg(size, '0 0 16 16', '<path d="M10 3 5 8l5 5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>');

export const chevronRight = (size = 14) =>
  svg(size, '0 0 16 16', '<path d="m6 3 5 5-5 5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>');

export const DOTS_ICON = svg(16, '0 0 16 16',
  '<circle cx="3" cy="8" r="1.3" fill="currentColor"/><circle cx="8" cy="8" r="1.3" fill="currentColor"/><circle cx="13" cy="8" r="1.3" fill="currentColor"/>');

export const SHARE_ICON = svg(11, '0 0 16 16',
  '<circle cx="12" cy="3" r="1.5" stroke="currentColor" stroke-width="1.3"/><circle cx="12" cy="13" r="1.5" stroke="currentColor" stroke-width="1.3"/><circle cx="4" cy="8" r="1.5" stroke="currentColor" stroke-width="1.3"/><path d="M10.5 3.87 5.5 7.13M5.5 8.87l5 3.26" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/>');

export const CHECK_ICON = svg(11, '0 0 16 16',
  '<path d="m3 8.5 3.2 3L13 4.5" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>');

export const DL_ICON = svg(11, '0 0 16 16',
  '<path d="M8 2v8M5 7l3 3 3-3M3 13h10" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>');

export const DUPES_ICON = svg(11, '0 0 16 16',
  '<rect x="5" y="5" width="9" height="9" rx="1.5" stroke="currentColor" stroke-width="1.3"/><path d="M11 3V2.5A1.5 1.5 0 0 0 9.5 1h-7A1.5 1.5 0 0 0 1 2.5v7A1.5 1.5 0 0 0 2.5 11H3" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/>');

export const TRANSLATE_ICON = svg(11, '0 0 16 16',
  '<path d="M2 3h7M5.5 1.5V3M4 3c.4 2.5 2 4.6 4 5.5M7.5 3C7 5.6 5 8 2.5 9" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/><path d="m8.5 14.5 3-7 3 7M9.6 12h3.8" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/>');

export const EXT_ICON = svg(11, '0 0 16 16',
  '<path d="M9 2h5v5M14 2 7.5 8.5M12 9.5V13a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h3.5" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/>');

export const SPINNER_ICON = svg(11, '0 0 16 16',
  '<circle cx="8" cy="8" r="6" stroke="currentColor" stroke-width="1.5" opacity=".3"/><path d="M8 2a6 6 0 0 1 6 6" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>',
  ' class="spin-icon"');
