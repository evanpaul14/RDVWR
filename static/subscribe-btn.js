import { accountActive } from './vote.js';
import { getSubs, isSubscribed, isSubscribable, toggleSub, MAX_SUBS } from './subscriptions.js';
import { onRoute } from './nav.js';
import { getAbout, onAbout } from './about-cache.js';
import { escHtml, BASE } from './utils.js';

// Subscribe / unsubscribe. Local list by default; while logged in to Reddit (localhost
// only) the button joins/leaves the real subreddit instead.
const ctxSubBtn = document.getElementById('ctx-sub-btn');
const remoteSubs = new Map();  // lower-cased sub -> joined?, for the logged-in account
function _renderSubscribeBtn(sub) {
  const acct = accountActive();
  const on = acct ? !!remoteSubs.get(sub.toLowerCase()) : isSubscribed(sub);
  ctxSubBtn.textContent = acct ? (on ? 'joined' : 'join') : (on ? 'subscribed' : 'subscribe');
  ctxSubBtn.classList.toggle('is-subscribed', on);
  ctxSubBtn.setAttribute('aria-pressed', String(on));
  ctxSubBtn.title = acct ? (on ? `Leave r/${sub} on Reddit` : `Join r/${sub} on Reddit`)
    : (on ? `Unsubscribe from r/${sub}` : `Add r/${sub} to your subscribed feed`);
}
async function _loadRemoteSub(sub) {
  try {
    const d = await (await fetch(`/api/r/${encodeURIComponent(sub)}/about`)).json();
    remoteSubs.set(sub.toLowerCase(), !!d.user_is_subscriber);
  } catch {}
  if (ctxSubBtn.dataset.sub === sub) _renderSubscribeBtn(sub);
}
function updateSubscribeBtn(route) {
  const show = route.type === 'sub' && isSubscribable(route.sub);
  ctxSubBtn.hidden = !show;
  if (!show) return;
  ctxSubBtn.dataset.sub = route.sub;
  _renderSubscribeBtn(route.sub);
  if (accountActive() && !remoteSubs.has(route.sub.toLowerCase())) _loadRemoteSub(route.sub);
}
ctxSubBtn.addEventListener('click', async () => {
  const sub = ctxSubBtn.dataset.sub;
  if (!sub) return;
  if (accountActive()) {
    const join = !remoteSubs.get(sub.toLowerCase());
    try {
      const res = await fetch('/api/subscribe', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ sub, action: join ? 'sub' : 'unsub' }) });
      if (!res.ok) throw new Error((await res.json().catch(() => ({}))).error || `HTTP ${res.status}`);
      remoteSubs.set(sub.toLowerCase(), join);
      _renderSubscribeBtn(sub);
    } catch (err) {
      ctxSubBtn.title = `Failed: ${err.message}`;
    }
    return;
  }
  if (toggleSub(sub) === null) {
    ctxSubBtn.title = getSubs().length >= MAX_SUBS
      ? `You can subscribe to at most ${MAX_SUBS} subreddits`
      : 'Could not save (storage full or unavailable)';
    return;
  }
  _renderSubscribeBtn(sub);
});

// Wiki and RSS links, left of the subscribe button on subreddit pages.
const ctxLinks = document.getElementById('ctx-links');
// On phones "about" opens the sidebar (the sort bar's Sidebar button is hidden there)
// and rss is hidden.
const aboutBtn = '<button type="button" class="popular-btn ctx-link ctx-about" aria-expanded="false">about</button>';
function updateCtxLinks(route) {
  if (route.type === 'user') { ctxLinks.innerHTML = aboutBtn; return; }
  if (route.type !== 'sub' || !route.sub) { ctxLinks.innerHTML = ''; return; }
  const sub = escHtml(route.sub), sort = route.sort || 'hot';
  const timed = sort === 'top' || sort === 'controversial';
  // Hidden once the subreddit's /about says its wiki is disabled (has_wiki === false).
  const wiki = route.sub.toLowerCase() === 'popular' || getAbout(route.sub)?.has_wiki === false ? ''
    : `<a class="popular-btn ctx-link ctx-wiki" href="${BASE}/r/${sub}/wiki" data-nav="/r/${sub}/wiki">wiki</a>`;
  const rss = `<a class="popular-btn ctx-link ctx-rss" href="${BASE}/r/${sub}/${escHtml(sort)}.rss${timed && route.time ? `?t=${escHtml(route.time)}` : ''}" title="Atom feed for this listing" target="_blank" rel="noopener">rss</a>`;
  ctxLinks.innerHTML = (route.sub.toLowerCase() === 'popular' ? '' : aboutBtn) + wiki + rss;
}

onRoute(route => { if (route.type !== 'post') { updateCtxLinks(route); updateSubscribeBtn(route); } });
onAbout((sub, d) => {
  if (d?.has_wiki !== false) return;
  const link = ctxLinks.querySelector('.ctx-wiki');
  if (link && link.dataset.nav.toLowerCase() === `/r/${sub.toLowerCase()}/wiki`) link.remove();
});
