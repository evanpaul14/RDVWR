import { streamHomePages } from './home-pagination.js';
import { takeInitialListing } from './hydration.js';
import { state, navigationGuard } from './state.js';
import { settings, personalizedHomeMode } from './settings.js';
import { escHtml, fmtNum, fmtDate, errState, buildTimeFilterHtml, SKELETON_COUNT, openOnReddit, BASE } from './utils.js';
import { renderPost, waitForMdLibs } from './render.js';
import { initMedia, initGifVideos } from './media.js';
import { getSavedPosts } from './saved.js';
import { getSubs } from './subscriptions.js';
import { accountActive } from './vote.js';
import { getAbout, setAbout } from './about-cache.js';
import { homeFeedScope, isHomeSeen, markHomeSeen, getHomeCursor, setHomeCursor } from './homefeed-seen.js';

// ── DOM refs ──────────────────────────────────────────────────────────────────
const feed        = document.getElementById('feed');
export const sortBar     = document.getElementById('sort-bar');
const ctxInfo     = document.getElementById('ctx-info');
const sentinel    = document.getElementById('scroll-sentinel');
const subInput    = document.getElementById('subreddit-input');
const pvSubInput  = document.getElementById('pv-subreddit-input');
const mainOpen    = document.getElementById('main-open');

// Logged in, the app does everything itself, so there's no "open on Reddit" link.
mainOpen.hidden = accountActive();

export function setMainOpen(href) { mainOpen.href = href || '#'; }

mainOpen.addEventListener('click', e => {
  const href = mainOpen.getAttribute('href');
  if (!href || href === '#') { e.preventDefault(); return; }
  e.preventDefault();
  openOnReddit(href);
});

// ── Sort bar builders ─────────────────────────────────────────────────────────
function buildSubSortHtml(sort='top', time='all', sub='') {
  const btns = ['best','hot','new','top','rising','controversial'].map(s =>
    `<button class="sort-btn${s===sort?' active':''}" data-sort="${s}">${s.charAt(0).toUpperCase()+s.slice(1)}</button>`
  ).join('');
  const isPop = sub.toLowerCase() === 'popular';
  const sidebarBtn = isPop ? '' : `<button class="sidebar-toggle" id="sidebar-toggle-btn" aria-expanded="false">Sidebar</button>`;
  const timed = sort==='top'||sort==='controversial';
  return btns + (timed ? buildTimeFilterHtml(time) : '') + sidebarBtn;
}

// ── Feed utilities ────────────────────────────────────────────────────────────
export function showSkeletons() {
  state.selectedPostIdx = -1;
  sentinel.innerHTML = '';
  if (settings.layout === 'minimal') {
    feed.innerHTML = Array.from({length:SKELETON_COUNT}, () => `
    <div class="skeleton-post skel-minimal" aria-hidden="true">
      <div class="skel skel-min-score"></div>
      <div class="skel-min-body">
        <div class="skel skel-min-title"></div>
        <div class="skel skel-min-meta"></div>
      </div>
    </div>`).join('') + SKELETON_STATUS;
  } else if (settings.layout === 'compact') {
    feed.innerHTML = Array.from({length:SKELETON_COUNT}, () => `
    <div class="skeleton-post skel-compact" aria-hidden="true">
      <div class="skel-compact-left">
        <div class="skel-header"><div class="skel skel-title"></div><div class="skel skel-title2"></div></div>
        <div class="skel skel-footer"></div>
      </div>
      <div class="skel skel-compact-thumb"></div>
    </div>`).join('') + SKELETON_STATUS;
  } else {
    feed.innerHTML = Array.from({length:SKELETON_COUNT}, (_, i) => {
      if (i % 3 === 1) return `
      <div class="skeleton-post skel-compact" aria-hidden="true">
        <div class="skel-compact-left">
          <div class="skel-header"><div class="skel skel-title"></div><div class="skel skel-title2"></div></div>
          <div class="skel skel-footer"></div>
        </div>
        <div class="skel skel-compact-thumb"></div>
      </div>`;
      return `
      <div class="skeleton-post" aria-hidden="true">
        <div class="skel-header"><div class="skel skel-title"></div><div class="skel skel-title2"></div></div>
        <div class="skel skel-banner"></div>
        <div class="skel skel-footer"></div>
      </div>`;
    }).join('') + SKELETON_STATUS;
  }
  sentinel.classList.remove('active', 'loading');
}
// Skeletons are decorative; screen readers get a "Loading" line and #feed is marked
// busy for as long as any skeleton is in it (whatever replaces them clears it).
const SKELETON_STATUS = '<p class="sr-only skel-status">Loading…</p>';
if (typeof MutationObserver !== 'undefined' && feed) new MutationObserver(() => {
  feed.setAttribute('aria-busy', String(!!feed.querySelector(':scope > .skeleton-post')));
}).observe(feed, { childList: true });

// ── Home feed ─────────────────────────────────────────────────────────────────
function buildHomeSortHtml(sort='best', time='all') {
  const btns = ['best','hot','new','top','rising','controversial'].map(s =>
    `<button class="sort-btn${s===sort?' active':''}" data-sort="${s}">${s.charAt(0).toUpperCase()+s.slice(1)}</button>`
  ).join('');
  return btns + (sort==='top'||sort==='controversial' ? buildTimeFilterHtml(time) : '');
}

const HOME_TARGET_UNSEEN = 20;
const HOME_MAX_EXTRA_FETCHES = 3;

// Mirror of the saved home cursor for the server (routes/pages.py HOME_CURSOR_COOKIE), so
// a reload's server-rendered first page can be the one this resumes from. Logged-out feed
// only: the server only renders a resumed page from its cache, and personalized feeds
// aren't cached.
const HOME_CURSOR_RE = /^[A-Za-z0-9_=:+/.-]{1,700}$/;
function _saveHomeCursorCookie(mode, sort, time, after, distance) {
  const timed = sort === 'top' || sort === 'controversial';
  const keep = !mode && after && HOME_CURSOR_RE.test(after);
  const value = keep ? ['anon', sort, timed ? (time || 'all') : '', after, distance].join('~') : '';
  document.cookie = `rdvwr_home_cursor=${value}; path=/; max-age=${keep ? 1800 : 0}; samesite=lax`;
}

// Ask for the page a reload (or scrolling on) will want next, once the browser is idle,
// so it is in the server's cache by then (5 minutes). The response itself is dropped.
function _prefetchHomePage(sort, time, after, distance) {
  const timed = sort === 'top' || sort === 'controversial';
  const url = `/api/home?sort=${sort}${timed ? `&t=${time || 'all'}` : ''}&after=${encodeURIComponent(after)}&distance=${distance}`;
  const go = () => fetch(url, { priority: 'low' }).catch(() => {});
  (window.requestIdleCallback || (cb => setTimeout(cb, 2000)))(go, { timeout: 5000 });
}

async function _fetchHomePage(sort, time, after, distance, mode, identity) {
  let url = `/api/home?sort=${sort}`;
  if (sort === 'top' || sort === 'controversial') url += `&t=${time || 'all'}`;
  if (after) url += `&after=${encodeURIComponent(after)}`;
  if (distance) url += `&distance=${distance}`;
  if (mode === 'login') url += '&login=1';
  const initial = takeInitialListing('home', { sort, time: ['top', 'controversial'].includes(sort) ? (time || 'all') : '', after: after || '', mode, distance: distance || 4 });
  if (initial) return { res: { ok: true }, data: initial };
  const fetchOpts = mode === 'cookies' ? { headers: { 'X-Reddit-Cookie': identity } } : {};
  const res  = await fetch(url, fetchOpts);
  const data = await res.json();
  return { res, data };
}

export async function loadHomeFeed(sort, time, after=null, append=false) {
  if (append && state.loading) return;
  if (!append) state.feedGen++;
  const myGen = state.feedGen;
  const mode = personalizedHomeMode();
  const currentIdentity = () => mode === 'cookies' ? settings.redditCookies : window.__REDDIT_LOGIN__?.username || '';
  const identity = currentIdentity();
  const isCurrent = () => myGen === state.feedGen && mode === personalizedHomeMode() && identity === currentIdentity();
  state.loading = true;
  if (!append) showSkeletons();
  else sentinel.classList.add('loading');
  try {
    const scope = await homeFeedScope(mode, identity);
    if (!isCurrent()) return;
    // On a fresh (non-append) load, resume from the last-known cursor so a
    // plain refresh pages deeper into Reddit's feed instead of re-fetching
    // the same first page, then dedupe against posts already shown.
    let curAfter = after;
    let curDistance = 4;
    const cursor = getHomeCursor(sort, time, scope);
    if (cursor) {
      curDistance = cursor.distance || 4;
      if (!append && !after) curAfter = cursor.after;
    }

    let rendered = 0;
    let nextDistance = curDistance;
    await streamHomePages({
      after: curAfter, distance: curDistance,
      maxPages: append ? 1 : HOME_MAX_EXTRA_FETCHES + 1, target: HOME_TARGET_UNSEEN,
      isCurrent,
      fetchPage: async (cursor, distance) => {
        const { res, data } = await _fetchHomePage(sort, time, cursor, distance, mode, identity);
        if (!res.ok) throw new Error(data.error || 'Error');
        return data;
      },
      filterPage: posts => append ? posts : posts.filter(p => !isHomeSeen(p.id, scope)),
      onPage: (posts, cursor, distance) => {
        if (posts.length) {
          if (!append && !rendered) feed.innerHTML = '';
          const startIdx = append || rendered ? feed.children.length : 0;
          const tmp = document.createElement('div');
          tmp.innerHTML = posts.map((p, i) => renderPost(p, startIdx + i, true)).join('');
          initMedia(tmp);
          const cards = [...tmp.children];
          feed.append(...cards);
          cards.forEach(initGifVideos);
          rendered += posts.length;
          markHomeSeen(posts.map(p => p.id), scope);
        }
        setHomeCursor(sort, time, cursor, distance, scope);
        _saveHomeCursorCookie(mode, sort, time, cursor, distance);
        nextDistance = distance;
        state.afterToken = cursor;
      },
    });
    if (!isCurrent()) return;
    if (!append && !mode && state.afterToken) _prefetchHomePage(sort, time, state.afterToken, nextDistance);
    if (!rendered && !append) {
      feed.innerHTML = '<div class="state"><div class="state-icon">∅</div><div class="state-title">No posts found</div></div>';
    }
  } catch (error) {
    if (!append && isCurrent() && !feed.querySelector('.post')) {
      feed.innerHTML = errState(escHtml(error.message || 'Network error'), 'feed');
    }
  }
  finally  { if (myGen === state.feedGen) { state.loading = false; sentinel.classList.remove('loading'); } }
}

export async function loadHome(sort='best', time='all', after=null) {
  state.homeMode    = true;
  state.profileMode = false;
  state.multiMode   = false;
  state.currentSub  = '';
  state.currentSort = sort;
  state.currentTime = time;
  state.afterToken  = null;
  state.currentAfter = after;
  document.title = 'Home — RDVWR';
  subInput.value = '';
  pvSubInput.value = '';
  setMainOpen('https://www.reddit.com/');
  sortBar.innerHTML = buildHomeSortHtml(sort, time);
  sortBar.style.display = 'flex';
  ctxInfo.classList.remove('visible');
  await loadHomeFeed(sort, time, after);
}

// ── Saved posts (local) ───────────────────────────────────────────────────────
export async function loadSaved() {
  state.feedGen++;
  const myGen = state.feedGen;
  state.savedMode   = true;
  state.homeMode    = false;
  state.profileMode = false;
  state.multiMode   = false;
  state.currentSub  = '';
  state.afterToken  = null;
  state.loading     = false;
  document.title = 'Saved — RDVWR';
  subInput.value = '';
  pvSubInput.value = '';
  setMainOpen('');
  sortBar.style.display = 'none';
  const posts = getSavedPosts();
  document.getElementById('ctx-icon-wrap').innerHTML = '';
  document.getElementById('ctx-title').textContent = 'Saved posts';
  document.getElementById('ctx-stats').innerHTML = `<span>${fmtNum(posts.length)}</span> saved on this device`;
  ctxInfo.classList.add('visible');
  sentinel.innerHTML = '';
  sentinel.classList.remove('active', 'loading');
  if (!posts.length) {
    feed.innerHTML = '<div class="state"><div class="state-icon">∅</div><div class="state-title">No saved posts</div><div class="state-sub">Use the save button on any post to keep it here.</div></div>';
    return;
  }
  await waitForMdLibs();
  if (myGen !== state.feedGen) return;
  feed.innerHTML = posts.map((p, i) => renderPost(p, i, true)).join('');
  initMedia(feed);
  initGifVideos(feed);
}

// ── Subscribed feed (local subscriptions) ─────────────────────────────────────
// `base` is the URL prefix the feed lives under: /home when it stands in for the
// anonymous home feed, /subscribed when a personalized home feed takes /home.
export async function loadSubscribed(sort='hot', time='all', after=null, base='/subscribed') {
  const myGen = ++state.feedGen;
  const onCurrentRoute = navigationGuard();
  state.loading = true;
  showSkeletons();
  let subs = getSubs();
  if (accountActive()) {
    try { subs = (await (await fetch('/api/subscriptions')).json()).subs || []; }
    catch { subs = []; }
  }
  if (!onCurrentRoute() || myGen !== state.feedGen) return;
  state.subsMode    = true;
  state.subsBase    = base;
  state.homeMode    = false;
  state.profileMode = false;
  state.multiMode   = false;
  state.currentSub  = subs.join('+');
  state.currentSort = sort;
  state.currentTime = time;
  state.afterToken  = null;
  state.currentAfter = after;
  document.title = base === '/home' ? 'Home — RDVWR' : 'Subscribed — RDVWR';
  subInput.value = '';
  pvSubInput.value = '';
  document.getElementById('ctx-icon-wrap').innerHTML = '';
  document.getElementById('ctx-title').textContent = 'Subscribed';
  document.getElementById('ctx-stats').innerHTML = subs.length
    ? `<details class="ctx-subs">
        <summary><span>${subs.length}</span> subreddit${subs.length === 1 ? '' : 's'} ▾</summary>
        <div class="ctx-subs-list">${subs.map(sub => `<a class="ctx-subs-item" href="${BASE}/r/${escHtml(sub)}" data-nav="/r/${escHtml(sub)}">r/${escHtml(sub)}</a>`).join('')}</div>
      </details>`
    : 'no subreddits yet';
  ctxInfo.classList.add('visible');
  if (!subs.length) {
    state.feedGen++;
    state.loading = false;
    setMainOpen('');
    sortBar.style.display = 'none';
    sentinel.innerHTML = '';
    sentinel.classList.remove('active', 'loading');
    feed.innerHTML = `<div class="state"><div class="state-icon">∅</div><div class="state-title">No subscriptions</div><div class="state-sub">Open a subreddit and use its ${accountActive() ? 'join' : 'subscribe'} button to add it here.</div></div>`;
    return;
  }
  setMainOpen(accountActive() ? `https://www.reddit.com/${sort}/` : `https://www.reddit.com/r/${encodeURIComponent(state.currentSub)}/${sort}/`);
  sortBar.innerHTML = buildHomeSortHtml(sort, time);
  sortBar.style.display = 'flex';
  await loadSubFeed(state.currentSub, sort, time, after);
}

// ── Subreddit feed ────────────────────────────────────────────────────────────
const SUB_STATE_LABELS = {
  restricted:      'restricted',
  archived:        'archived',
  quarantined:     'quarantined',
  gold_restricted: 'coin-restricted',
  employees_only:  'staff-only',
  user:            'user profile',
};

export async function loadAbout(sub) {
  const myGen = state.feedGen;
  const onCurrentRoute = navigationGuard();
  try {
    let d;
    const key = sub.toLowerCase();
    const inj = window.__INITIAL_ABOUT__;
    const cached = getAbout(key);
    if (inj && inj._sub === key) {
      window.__INITIAL_ABOUT__ = null;
      d = inj;
      setAbout(key, d);
    } else if (cached) {
      d = cached;
    } else {
      const res = await fetch(`/api/r/${encodeURIComponent(sub)}/about`);
      if (!res.ok) return;
      d = await res.json();
      setAbout(key, d);
    }
    // Metadata can finish after the user has left this feed.
    if (!onCurrentRoute() || myGen !== state.feedGen || state.currentSub.toLowerCase() !== key) return;
    document.getElementById('ctx-icon-wrap').innerHTML =
      (settings.showBanners && d.banner ? `<picture class="ctx-banner">${d.banner_mobile
        ? `<source media="(max-width: 680px)" srcset="${escHtml(d.banner_mobile)}">` : ''}<img src="${escHtml(d.banner)}" alt="" data-onerror="remove-parent"></picture>` : '')
      + (d.icon ? `<img class="ctx-icon" src="${escHtml(d.icon)}" alt="" data-onerror="hide">` : '');
    document.getElementById('ctx-title').textContent = d.title || `r/${sub}`;
    const activePart = d.active ? ` · <span>${fmtNum(d.active)}</span> online` : '';
    const weeklyPart = (d.weekly_visitors ? ` · <span title="Visitors this week">${fmtNum(d.weekly_visitors)}</span> visitors` : '')
      + (d.weekly_contributions ? `<span class="ctx-contrib"> · <span title="Posts and comments this week">${fmtNum(d.weekly_contributions)}</span> contributions</span>` : '');
    const statePart = d.state ? ` · <span class="ctx-state">${escHtml(SUB_STATE_LABELS[d.state] || d.state)}</span>` : '';
    document.getElementById('ctx-stats').innerHTML = `<span>${fmtNum(d.subscribers)}</span> members${activePart}${weeklyPart}${statePart}`;
    ctxInfo.classList.add('visible');
  } catch {}
}

/** The r/popular region to ask for: '' for other feeds and when Reddit picks it from the server's IP. */
const popularRegion = sub => sub.toLowerCase() === 'popular' ? settings.popularRegion || '' : '';

async function fetchPosts(sub, sort, time, after, quarantineOptIn=false) {
  // While logged in to Reddit the Subscribed feed is the account's own front page, which
  // covers every joined subreddit (a /r/a+b+c multireddit tops out at 50 names).
  let url = state.subsMode && accountActive() ? `/api/subscribed?sort=${sort}` : `/api/r/${encodeURIComponent(sub)}?sort=${sort}`;
  if (sort === 'top' || sort === 'controversial') url += `&t=${time || 'all'}`;
  if (after) url += `&after=${after}`;
  if (quarantineOptIn) url += '&quarantine_opt_in=1';
  if (popularRegion(sub)) url += `&geo=${encodeURIComponent(settings.popularRegion)}`;
  return fetch(url);
}

const subFeedIds = new Set();   // posts the current subreddit feed shows

export async function loadSubFeed(sub, sort, time='all', after=null, append=false, quarantineOptIn=false) {
  if (append && state.loading) return;
  if (!append) state.feedGen++;
  const myGen = state.feedGen;
  state.loading = true;
  if (!append) showSkeletons();
  else sentinel.classList.add('loading');
  try {
    let data, ok, status;
    const inj = !append && !quarantineOptIn && window.__INITIAL_DATA__;
    if (inj && inj._sub === sub.toLowerCase() && inj._sort === sort && inj._time === (time || 'all')
        && (inj._region || '') === popularRegion(sub)) {
      window.__INITIAL_DATA__ = null;
      data = inj;
      ok = true;
    } else {
      const res = await fetchPosts(sub, sort, time, after, quarantineOptIn);
      data = await res.json();
      ok = res.ok;
      status = res.status;
    }
    if (myGen !== state.feedGen) return;
    if (!ok) {
      if (!append) {
        if (data.state === 'not_found') return { notFound: true };
        if (data.state === 'quarantined') {
          feed.innerHTML = `<div class="state state-quarantine">
            <div class="state-icon">⚠</div>
            <div class="state-title">This subreddit is quarantined</div>
            ${data.error ? `<div class="state-sub">${escHtml(data.error)}</div>` : ''}
            <button class="state-continue-btn" data-sub="${escHtml(sub)}" data-sort="${escHtml(sort)}" data-time="${escHtml(time||'all')}">Continue</button>
          </div>`;
        } else {
          feed.innerHTML = errState(escHtml(data.error||'Error'), 'feed');
        }
      }
      return;
    }
    if (!append) { feed.innerHTML = ''; subFeedIds.clear(); }
    if (!data.posts.length && !append) {
      feed.innerHTML = '<div class="state"><div class="state-icon">∅</div><div class="state-title">No posts found</div></div>';
      return;
    }
    await waitForMdLibs();
    if (myGen !== state.feedGen) return;
    // A reranked listing (Reddit's app feed, which answers when REST is blocked) can repeat
    // posts from earlier pages
    const posts = data.posts.filter(p => !subFeedIds.has(p.id));
    posts.forEach(p => subFeedIds.add(p.id));
    const startIdx = append ? feed.children.length : 0;
    const multiSub = state.currentSub === 'popular' || state.currentSub === 'all' || state.currentSub.includes('+');
    const tmp = document.createElement('div');
    tmp.innerHTML = posts.map((p,i)=>renderPost(p,startIdx+i,multiSub)).join('');
    initMedia(tmp);
    while (tmp.firstChild) feed.appendChild(tmp.firstChild);
    initGifVideos(feed);
    state.afterToken = data.after;
    sentinel.classList.remove('loading');
  } catch { if (!append && myGen === state.feedGen) feed.innerHTML = errState('Network error', 'feed'); }
  finally  { if (myGen === state.feedGen) state.loading = false; }
}

export async function loadSubreddit(sub, sort='top', time='all', after=null) {
  state.profileMode = false;
  state.multiMode   = false;
  state.currentSub  = sub.trim();
  state.currentSort = sort;
  state.currentTime = time;
  state.afterToken  = null;
  state.currentAfter = after;
  document.title = `r/${state.currentSub} — RDVWR`;
  subInput.value = state.currentSub;
  pvSubInput.value = state.currentSub;
  setMainOpen(`https://www.reddit.com/r/${encodeURIComponent(state.currentSub)}/${sort}/`);
  sortBar.innerHTML = buildSubSortHtml(sort, time, sub);
  sortBar.style.display = 'flex';
  ctxInfo.classList.remove('visible');
  // Start the listing first so metadata shares its navigation generation.
  const listing = loadSubFeed(state.currentSub, state.currentSort, state.currentTime, after);
  loadAbout(state.currentSub);
  return await listing;
}

// ── Multi feed ────────────────────────────────────────────────────────────────
export async function loadMultiFeed(username, multiname, sort, time, after=null, append=false) {
  if (append && state.loading) return;
  if (!append) state.feedGen++;
  const myGen = state.feedGen;
  state.loading = true;
  if (!append) showSkeletons();
  else sentinel.classList.add('loading');
  try {
    let url = `/api/user/${encodeURIComponent(username)}/m/${encodeURIComponent(multiname)}?sort=${sort}`;
    if (sort === 'top' || sort === 'controversial') url += `&t=${time || 'all'}`;
    if (after) url += `&after=${after}`;
    const initial = !append && takeInitialListing('multi', {
      username: username.toLowerCase(), multiname: multiname.toLowerCase(), sort,
      time: ['top', 'controversial'].includes(sort) ? (time || 'all') : '', after: after || '',
    });
    const res = initial ? { ok: true } : await fetch(url);
    const data = initial || await res.json();
    if (myGen !== state.feedGen) return;
    if (!res.ok) {
      if (!append) feed.innerHTML = errState(escHtml(data.error || 'Error'), 'feed');
      return;
    }
    if (!append && data.title) {
      document.title = `${data.title} — RDVWR`;
      document.getElementById('ctx-title').textContent = data.title;
      document.getElementById('ctx-icon-wrap').innerHTML = '';
      document.getElementById('ctx-stats').innerHTML = `<span>u/${escHtml(username)}</span> multireddit`;
      ctxInfo.classList.add('visible');
    }
    if (!append) feed.innerHTML = '';
    if (!data.posts.length && !append) {
      feed.innerHTML = '<div class="state"><div class="state-icon">∅</div><div class="state-title">No posts found</div></div>';
      return;
    }
    const startIdx = append ? feed.children.length : 0;
    const tmp = document.createElement('div');
    tmp.innerHTML = data.posts.map((p, i) => renderPost(p, startIdx + i, true)).join('');
    initMedia(tmp);
    while (tmp.firstChild) feed.appendChild(tmp.firstChild);
    initGifVideos(feed);
    state.afterToken = data.after;
    sentinel.classList.remove('loading');
  } catch { if (!append && myGen === state.feedGen) feed.innerHTML = errState('Network error', 'feed'); }
  finally  { if (myGen === state.feedGen) state.loading = false; }
}

export async function loadMultireddit(username, multiname, sort='hot', time='all', after=null) {
  state.profileMode   = false;
  state.multiMode     = true;
  state.multiUsername = username;
  state.multiName     = multiname;
  state.currentSort   = sort;
  state.currentTime   = time;
  state.afterToken    = null;
  state.currentAfter  = after;
  document.title = `${multiname} — RDVWR`;
  subInput.value = `user/${username}/m/${multiname}`;
  pvSubInput.value = `user/${username}/m/${multiname}`;
  setMainOpen(`https://www.reddit.com/user/${encodeURIComponent(username)}/m/${encodeURIComponent(multiname)}/${sort}/`);
  sortBar.innerHTML = buildSubSortHtml(sort, time, '');
  sortBar.style.display = 'flex';
  ctxInfo.classList.remove('visible');
  await loadMultiFeed(username, multiname, sort, time, after);
}

// ── Duplicates ────────────────────────────────────────────────────────────────
export async function loadDuplicatesPage(sub, postId, after=null, append=false) {
  if (append && state.loading) return;
  if (!append) state.feedGen++;
  const myGen = state.feedGen;
  state.loading = true;
  state.duplicatesMode   = true;
  state.duplicatesSub    = sub;
  state.duplicatesPostId = postId;
  if (!append) {
    state.duplicatesAfter = null;
    showSkeletons();
    sortBar.style.display = 'none';
    ctxInfo.classList.remove('visible');
    subInput.value = '';
    pvSubInput.value = '';
    setMainOpen(`https://www.reddit.com/r/${encodeURIComponent(sub)}/duplicates/${encodeURIComponent(postId)}`);
  } else {
    sentinel.classList.add('loading');
  }
  try {
    let url = `/api/r/${encodeURIComponent(sub)}/duplicates/${encodeURIComponent(postId)}`;
    if (after) url += `?after=${encodeURIComponent(after)}`;
    const res  = await fetch(url);
    const data = await res.json();
    if (myGen !== state.feedGen) return;
    if (!res.ok) {
      if (!append) feed.innerHTML = errState(escHtml(data.error || 'Failed to load'), 'feed');
      return;
    }
    if (!append) {
      const p = data.post;
      if (p) {
        document.title = `Duplicates: ${p.title} — RDVWR`;
        document.getElementById('ctx-icon-wrap').innerHTML = '';
        document.getElementById('ctx-title').textContent = p.title;
        document.getElementById('ctx-stats').innerHTML =
          `<a class="ctx-sub-link" href="${BASE}/r/${escHtml(p.subreddit)}" data-nav="/r/${escHtml(p.subreddit)}">r/${escHtml(p.subreddit)}</a>`;
        ctxInfo.classList.add('visible');
      } else {
        document.title = `Duplicates — RDVWR`;
      }
      const backSub  = escHtml(sub);
      const backId   = escHtml(postId);
      feed.innerHTML = `<div class="dupes-header">
        <a class="dupes-back" href="${BASE}/r/${backSub}/comments/${backId}" data-nav="/r/${backSub}/comments/${backId}">← back to post</a>
        <span class="dupes-count">${data.posts.length} other post${data.posts.length !== 1 ? 's' : ''} linking to this URL</span>
      </div>`;
      if (!data.posts.length) {
        feed.insertAdjacentHTML('beforeend', '<div class="state"><div class="state-icon">∅</div><div class="state-title">No duplicates found</div></div>');
        return;
      }
    }
    const startIdx = append ? feed.querySelectorAll('.post').length : 0;
    feed.insertAdjacentHTML('beforeend', data.posts.map((p, i) => renderPost(p, startIdx + i, true)).join(''));
    initMedia(feed);
    initGifVideos(feed);
    state.duplicatesAfter = data.after;
    sentinel.classList.remove('loading');
  } catch {
    if (!append && myGen === state.feedGen) feed.innerHTML = errState('Network error', 'feed');
  } finally {
    if (myGen === state.feedGen) state.loading = false;
  }
}
