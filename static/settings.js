import { THEMES } from './themes.js';
import { normalizeCustomTheme, applyCustomTheme, DEFAULT_CUSTOM_THEME } from './custom-theme.js';
import { storeGet, storeSet } from './storage.js';

const KEY = 'rdvwr_settings';

export const DEFAULTS = {
  subSort: 'hot',
  subTime: 'day',
  commentSort: 'confidence',
  nsfwBlur: false,
  nsfwHide: false,
  nsfwSearchHide: false,
  nsfwOnlySearch: false,
  markRead: true,
  hideReadHome: false,
  hideReadSub: false,
  redditCookies: '',
  homeFeed: 'personalized',
  popularRegion: '', // r/popular's region; '' lets Reddit pick it from the server's IP (regions.js)
  personalizedHome: true,
  theme: 'dark',
  customTheme: null, // {bg: '#rrggbb', ...} once the visitor edits the Custom theme (custom-theme.js)
  pagination: false,
  layout: 'card',
  showAvatars: false,
  showAwards: true,
  showCommentReddit: false,
  showBanners: false,
  linkExternalMedia: false,
  translateButton: 'auto',
  filterSubs: [],
  filterUsers: [],
  filterKeywords: [],
};

function _load() {
  // Deployer-configurable defaults (RDVWR_DEFAULT_* env vars, see helpers.py) come
  // between the hardcoded DEFAULTS and whatever a visitor has saved locally, so a
  // visitor's own choices always win.
  const serverDefaults = window.__DEFAULT_SETTINGS__ || {};
  try {
    const saved = JSON.parse(storeGet(KEY) || '{}');
    if (!saved.layout) {
      if (saved.minimal) saved.layout = 'minimal';
      else if (saved.compact) saved.layout = 'compact';
    }
    return { ...DEFAULTS, ...serverDefaults, ...saved };
  }
  catch { return { ...DEFAULTS, ...serverDefaults }; }
}

export const settings = _load();

/** How the home feed is personalized right now: 'cookies' (pasted in settings, sent by this
 *  browser), 'login' (the server-side Reddit login, see reddit_login.py), or null. Pasted
 *  cookies win over the login; the personalizedHome toggle or the deployer's
 *  RDVWR_DISABLE_PERSONALIZED_HOME turns both off. */
export function personalizedHomeMode() {
  if (window.__DISABLE_PERSONALIZED_HOME__ || !settings.personalizedHome) return null;
  if (settings.redditCookies) return 'cookies';
  return window.__REDDIT_LOGIN__?.username ? 'login' : null;
}

export function saveSettings() {
  storeSet(KEY, JSON.stringify(settings));
  applySettings();
}

export function applySettings() {
  document.body.classList.toggle('nsfw-blur', settings.nsfwBlur);
  document.body.classList.toggle('nsfw-hide', settings.nsfwHide);
  document.body.classList.toggle('pagination-mode', !!settings.pagination);
  document.body.classList.toggle('compact-mode', settings.layout === 'compact');
  document.body.classList.toggle('minimal-mode', settings.layout === 'minimal');
  document.body.classList.toggle('translate-always', settings.translateButton === 'always');
  document.body.classList.toggle('translate-never', settings.translateButton === 'never');
  document.body.classList.toggle('hide-comment-reddit', !settings.showCommentReddit);
  const theme = THEMES.includes(settings.theme) ? settings.theme : 'dark';
  for (const t of THEMES) document.body.classList.toggle(`theme-${t}`, t === theme);
  applyCustomTheme(theme === 'custom' ? normalizeCustomTheme(settings.customTheme) || DEFAULT_CUSTOM_THEME : null);
  const bg = getComputedStyle(document.body).getPropertyValue('--bg').trim();
  if (bg) document.querySelector('meta[name=theme-color]')?.setAttribute('content', bg);
}
