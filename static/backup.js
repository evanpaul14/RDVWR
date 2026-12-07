// Settings backup: export this browser's settings, filters and subscriptions as a
// copyable code and as a restore link (/settings/restore?data=<code>), and import
// either one. Same format as core/backup.py: JSON {v: 1, settings: {...settings.js keys},
// subscriptions: [...]}, raw-DEFLATE compressed, then base64url. Older codes are plain
// base64url JSON and still import.
// Never included: pasted Reddit cookies, saved posts, read history.
import { settings, DEFAULTS, saveSettings } from './settings.js';
import { getSubs, isSubscribable, MAX_SUBS } from './subscriptions.js';
import { normalizeSubs, normalizeUsers, normalizeKeywords } from './filters.js';
import { storeSet } from './storage.js';
import { THEMES } from './themes.js';
import { POPULAR_REGIONS } from './regions.js';
import { normalizeCustomTheme } from './custom-theme.js';
import { BASE, escHtml } from './utils.js';

const VERSION = 1;
const SUBS_KEY = 'rdvwr_subs';
const EXCLUDED = new Set(['redditCookies']);

const ENUMS = {
  theme: THEMES,
  layout: ['card', 'compact', 'minimal'],
  subSort: ['hot', 'new', 'top', 'rising', 'controversial'],
  subTime: ['hour', 'day', 'week', 'month', 'year', 'all'],
  commentSort: ['confidence', 'top', 'new', 'controversial', 'old', 'qa'],
  homeFeed: ['personalized', 'subscribed', 'popular'],
  popularRegion: POPULAR_REGIONS,
  translateButton: ['auto', 'always', 'never'],
};
const LISTS = { filterSubs: normalizeSubs, filterUsers: normalizeUsers, filterKeywords: normalizeKeywords };

const MAX_CODE_LEN = 20000;
const MAX_JSON_LEN = 200000; // inflated size cap, so a small code can't expand into a huge one

function _b64urlEncode(bytes) {
  let bin = '';
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function _b64urlDecode(code) {
  const b64 = code.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - code.length % 4) % 4);
  return Uint8Array.from(atob(b64), c => c.charCodeAt(0));
}

async function _deflate(bytes) {
  const stream = new Blob([bytes]).stream().pipeThrough(new CompressionStream('deflate-raw'));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

async function _inflate(bytes) {
  const reader = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('deflate-raw')).getReader();
  const chunks = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.length;
    if (size > MAX_JSON_LEN) { reader.cancel(); throw new Error('too large'); }
    chunks.push(value);
  }
  const out = new Uint8Array(size);
  let at = 0;
  for (const c of chunks) { out.set(c, at); at += c.length; }
  return out;
}

/** The JSON in a code's bytes: compressed, or plain from before compression was added. */
async function _parse(bytes) {
  const text = new TextDecoder('utf-8', { fatal: true });
  try { return JSON.parse(text.decode(bytes)); } catch { /* not plain JSON */ }
  return JSON.parse(text.decode(await _inflate(bytes)));
}

async function exportCode() {
  const out = {};
  for (const key of Object.keys(DEFAULTS)) if (!EXCLUDED.has(key)) out[key] = settings[key];
  const json = JSON.stringify({ v: VERSION, settings: out, subscriptions: getSubs() });
  return _b64urlEncode(await _deflate(new TextEncoder().encode(json)));
}

function restoreLink(code) {
  return `${location.origin}${BASE}/settings/restore?data=${code}`;
}

/** The backup in a code or restore link, or null if it isn't one. */
async function parseBackup(text) {
  text = String(text || '').trim();
  if (text.includes('?') || /^(https?:|\/)/.test(text)) {
    try { text = new URL(text, location.origin).searchParams.get('data') || ''; } catch { return null; }
  }
  if (!text || text.length > MAX_CODE_LEN) return null;
  try {
    const data = await _parse(_b64urlDecode(text));
    if (!data || data.v !== VERSION || typeof (data.settings ?? {}) !== 'object' || Array.isArray(data.settings)) return null;
    if (!Array.isArray(data.subscriptions ?? [])) return null;
    return { settings: data.settings || {}, subscriptions: data.subscriptions || [] };
  } catch { return null; }
}

/** Apply a parsed backup over the current settings. Only keys present and valid in the
 *  backup change; subscriptions are replaced when the backup has any. Returns counts. */
function applyBackup({ settings: incoming, subscriptions }) {
  let applied = 0;
  for (const [key, def] of Object.entries(DEFAULTS)) {
    if (EXCLUDED.has(key) || !(key in incoming)) continue;
    const v = incoming[key];
    if (LISTS[key]) { if (Array.isArray(v)) { settings[key] = LISTS[key](v); applied++; } }
    else if (ENUMS[key]) { if (ENUMS[key].includes(v)) { settings[key] = v; applied++; } }
    else if (key === 'customTheme') { const c = normalizeCustomTheme(v); if (c) { settings[key] = c; applied++; } }
    else if (typeof v === typeof def) { settings[key] = v; applied++; }
  }
  saveSettings();
  const seen = new Set();
  const subs = subscriptions.filter(s => typeof s === 'string' && isSubscribable(s) && !seen.has(s.toLowerCase()) && seen.add(s.toLowerCase()))
    .slice(0, MAX_SUBS).sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' }));
  if (subs.length) storeSet(SUBS_KEY, JSON.stringify(subs));
  return { settings: applied, subscriptions: subs.length };
}

/** The section's markup; the export fields start empty and bindBackup fills them. */
export function backupSectionHtml(importCode = '') {
  const copyBtn = target => `<button type="button" class="settings-action-btn" data-copy="${target}">Copy</button>`;
  return `
  <div class="settings-section" id="s-backup">
    <div class="settings-section-title">Backup &amp; restore</div>
    <div class="settings-row settings-row--stack"><span class="settings-label">Restore link <span class="settings-hint">(open it in another browser to restore settings, filters and subscriptions there; doesn't include Reddit cookies, saved posts or read history)</span></span>
      <div class="settings-copy-row"><input class="settings-input" id="s-backup-link" type="text" readonly value="">${copyBtn('s-backup-link')}</div></div>
    <div class="settings-row settings-row--stack"><span class="settings-label">Settings code <span class="settings-hint">(the same, as text to paste into Import)</span></span>
      <div class="settings-copy-row"><textarea class="settings-input settings-textarea" id="s-backup-code" readonly></textarea>${copyBtn('s-backup-code')}</div></div>
    <div class="settings-row settings-row--stack"><span class="settings-label">Import <span class="settings-hint">(paste a settings code or restore link)</span></span>
      <textarea class="settings-input settings-textarea" id="s-backup-import" spellcheck="false" autocomplete="off">${escHtml(importCode)}</textarea>
      <div class="settings-copy-row"><button type="button" class="settings-action-btn" id="s-backup-import-btn">Import</button><span class="settings-hint" id="s-backup-msg" role="status">${importCode ? 'Opened from a restore link. Import to replace this browser\'s settings.' : ''}</span></div></div>
  </div>`;
}

/** Refresh the export fields after a setting changes while the panel is open. */
let _exportGen = 0;
export async function refreshBackupFields(root) {
  const gen = ++_exportGen;
  const code = await exportCode();
  if (gen !== _exportGen) return; // a newer refresh started while this one compressed
  const codeEl = root.querySelector('#s-backup-code');
  const linkEl = root.querySelector('#s-backup-link');
  if (codeEl) codeEl.value = code;
  if (linkEl) linkEl.value = restoreLink(code);
}

function _copy(el, btn) {
  const done = () => { btn.textContent = 'Copied'; setTimeout(() => { btn.textContent = 'Copy'; }, 1500); };
  if (navigator.clipboard) navigator.clipboard.writeText(el.value).then(done).catch(() => { el.select(); });
  else { el.select(); try { document.execCommand('copy'); done(); } catch { /* selected for manual copy */ } }
}

export function bindBackup(root) {
  refreshBackupFields(root);
  root.querySelectorAll('[data-copy]').forEach(btn => btn.addEventListener('click', () => {
    const el = root.querySelector('#' + btn.dataset.copy);
    if (el) _copy(el, btn);
  }));
  root.querySelector('#s-backup-import-btn').addEventListener('click', async () => {
    const msg = root.querySelector('#s-backup-msg');
    const data = await parseBackup(root.querySelector('#s-backup-import').value);
    if (!data) { msg.textContent = 'That code is invalid or incomplete. Check that all of it was copied.'; return; }
    applyBackup(data);
    msg.textContent = 'Restored. Reloading…';
    location.assign(`${BASE}/`);
  });
}
