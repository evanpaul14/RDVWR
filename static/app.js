import './csrf.js';
import { initMediaCleanup } from './media-lifecycle.js';
import { initDomainFit } from './domain-fit.js';
import { state } from './state.js';
import { initVotes } from './vote.js';
import { initAccountLink } from './account.js';
import { initCommenting } from './comment.js';
import { initSubmit } from './submit.js';
import { renderCommentTree } from './render.js';
import { settings, applySettings } from './settings.js';
import { fmtNum, stripBase, appPath } from './utils.js';
import { parseRoute } from './router.js';
import { closeLightbox } from './lightbox.js';
import { initAutocomplete } from './autocomplete.js';
import { initKeyboard } from './keyboard.js';
import { initCardHibernation } from './hibernate.js';
import { navigate, renderRoute } from './nav.js';
import { retryFeedLoad } from './refresh.js';
import { updateFeedsBtn } from './feeds-menu.js';
import { settingsPanel, openSettingsPanel, closeSettingsPanel } from './settings-panel.js';
import './links.js';
import './interactions.js';
import './sortbar.js';
import './pagination.js';
import './search-box.js';
import './subscribe-btn.js';

const feed              = document.getElementById('feed');
const subInput          = document.getElementById('subreddit-input');
const pvSubInput        = document.getElementById('pv-subreddit-input');
const mobileSearchInput = document.getElementById('mobile-search-input');
const postView          = document.getElementById('post-view');
const pvContent         = document.getElementById('pv-content');

// ── Boot ──────────────────────────────────────────────────────────────────────
// Tells the server this browser runs the app, so pages leave out their no-JS copy
// (core/template_helpers.py JS_COOKIE). Path / to match the server's /nojs, which clears it.
if (!/(?:^|; )rdvwr_js=1(?:;|$)/.test(document.cookie)) {
  document.cookie = 'rdvwr_js=1; path=/; max-age=31536000; samesite=lax';
}
initVotes(fmtNum);
initCommenting(renderCommentTree);
initSubmit({ getSub: () => state.currentSub, navigate });
initAccountLink();
applySettings();
state.currentCommentSort = settings.commentSort;
updateFeedsBtn();
initAutocomplete(subInput, pvSubInput, navigate, mobileSearchInput);
initCardHibernation(feed);
initMediaCleanup(document.body);
initDomainFit(document.body);
initKeyboard({ navigate, feed, pvContent, postView, subInput, settingsPanel, closeSettingsPanel, closeLightbox, refreshFeed: retryFeedLoad });
// A settings restore link (/settings/restore?data=…, see backup.js): show home with the
// settings panel open on the import box, prefilled, so nothing changes until confirmed.
if (/^\/settings\/restore\/?$/.test(stripBase(location.pathname))) {
  const code = new URLSearchParams(location.search).get('data') || '';
  history.replaceState(null, '', appPath('/'));
  openSettingsPanel(code);
}
renderRoute(parseRoute());
