// The visitor's custom theme: their own colors for the theme's CSS variables, used when
// settings.theme is 'custom'. Mirrors core/custom_theme.py; stored as
// settings.customTheme = {bg: '#rrggbb', ...} and carried in settings backups.

// [key, label] for each editable color; key is the CSS variable name without '--'.
export const CUSTOM_COLORS = [
  ['bg', 'Background'],
  ['bg2', 'Cards'],
  ['bg3', 'Inputs and hover'],
  ['b', 'Borders'],
  ['b2', 'Strong borders'],
  ['tx', 'Text'],
  ['tx2', 'Secondary text'],
  ['tx3', 'Muted text'],
  ['ac', 'Accent'],
  ['acd', 'Accent background'],
  ['up', 'Upvotes'],
];
const KEYS = CUSTOM_COLORS.map(([key]) => key);
// The dark theme's colors (style.css :root), where a custom theme starts.
export const DEFAULT_CUSTOM_THEME = Object.fromEntries(KEYS.map((key, i) => [key,
  ['#0c0c0c', '#141414', '#1c1c1c', '#242424', '#2e2e2e', '#e2e2e2', '#b0b0b0', '#878787', '#4a9eff', '#1a3a66', '#ff6b35'][i]]));
const DERIVED = ['--hdr-bg', '--pvhdr-bg', '--shadow-card', '--shadow-dropdown'];

function _hex(value) {
  value = typeof value === 'string' ? value.trim().toLowerCase() : '';
  return /^#[0-9a-f]{6}$/.test(value) ? value : null;
}

/** Every color of a custom theme object, missing or invalid ones taken from the
 *  default; null if `value` isn't an object with at least one valid color. */
export function normalizeCustomTheme(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const colors = Object.fromEntries(KEYS.map(key => [key, _hex(value[key])]));
  if (!Object.values(colors).some(Boolean)) return null;
  return Object.fromEntries(KEYS.map(key => [key, colors[key] || DEFAULT_CUSTOM_THEME[key]]));
}

const _rgb = color => [1, 3, 5].map(i => parseInt(color.slice(i, i + 2), 16));

/** The CSS custom properties for `colors`, including the ones derived from them. */
export function customThemeVars(colors) {
  const [r, g, b] = _rgb(colors.bg);
  const out = Object.fromEntries(KEYS.map(key => [`--${key}`, colors[key]]));
  out['--hdr-bg'] = `rgba(${r},${g},${b},.92)`;
  out['--pvhdr-bg'] = `rgba(${r},${g},${b},.95)`;
  if ((0.299 * r + 0.587 * g + 0.114 * b) / 255 > 0.5) { // light themes' softer shadows
    out['--shadow-card'] = '0 2px 10px rgba(0,0,0,.1)';
    out['--shadow-dropdown'] = '0 6px 18px rgba(0,0,0,.14)';
  }
  return out;
}

/** Set (or with null, clear) the custom theme's variables on the body. */
export function applyCustomTheme(colors) {
  const style = document.body.style;
  for (const key of [...KEYS.map(k => `--${k}`), ...DERIVED]) style.removeProperty(key);
  if (colors) for (const [name, value] of Object.entries(customThemeVars(colors))) style.setProperty(name, value);
}

function _toHex(color) {
  const m = color.match(/^rgba?\((\d+)[,\s]+(\d+)[,\s]+(\d+)/);
  if (m) return '#' + m.slice(1, 4).map(n => (+n).toString(16).padStart(2, '0')).join('');
  if (/^#[0-9a-f]{3}$/i.test(color)) return '#' + [...color.slice(1)].map(c => c + c).join('').toLowerCase();
  return _hex(color);
}

/** A built-in theme's colors, read from style.css by briefly giving the body that
 *  theme's class (synchronously, so nothing is painted in between). */
export function themeColors(theme) {
  const body = document.body;
  const classes = body.className, inline = body.style.cssText;
  body.className = classes.replace(/\btheme-\S+/g, '') + ` theme-${theme}`;
  body.style.cssText = '';
  const cs = getComputedStyle(body);
  const colors = Object.fromEntries(KEYS.map(key => [key, _toHex(cs.getPropertyValue(`--${key}`).trim())]));
  body.className = classes;
  body.style.cssText = inline;
  return normalizeCustomTheme(colors) || { ...DEFAULT_CUSTOM_THEME };
}
