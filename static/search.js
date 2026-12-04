import { takeInitialListing } from './hydration.js';
import { state } from './state.js';
import { settings } from './settings.js';
import { escHtml, setActiveButton, errState, buildTimeFilterHtml } from './utils.js';
import { renderPost, renderCommunityCard, renderUserCard } from './render.js';
import { initMedia, initGifVideos } from './media.js';
import { showSkeletons, setMainOpen } from './feed.js';

export const searchTypeBar = document.getElementById('search-type-bar');
const feed      = document.getElementById('feed');
const sentinel  = document.getElementById('scroll-sentinel');
const sortBar   = document.getElementById('sort-bar');
const ctxInfo   = document.getElementById('ctx-info');
const subInput   = document.getElementById('subreddit-input');
const pvSubInput = document.getElementById('pv-subreddit-input');

const SEARCH_SORT_BTN_HTML = `
  <button class="sort-btn active" data-ssort="relevance">Relevance</button>
  <button class="sort-btn" data-ssort="hot">Hot</button>
  <button class="sort-btn" data-ssort="top">Top</button>
  <button class="sort-btn" data-ssort="new">New</button>`;

export async function loadSearchResults(query, sort, time, after=null, append=false) {
  if (append && state.loading) return;
  if (!append) state.feedGen++;
  const myGen = state.feedGen;
  state.loading = true;
  if (!append) showSkeletons();
  else sentinel.classList.add('loading');
  try {
    let url = `/api/search?q=${encodeURIComponent(query)}&sort=${sort}&t=${time}`;
    if (state.searchSub)  url += `&sub=${encodeURIComponent(state.searchSub)}`;
    if (state.searchNsfw) url += `&nsfw=1`;
    if (state.searchNsfwOnly) url += `&nsfw_only=1`;
    if (after)            url += `&after=${encodeURIComponent(after)}`;
    const initial = !append && takeInitialListing('search', { query, type: 'posts', sort, time, sub: state.searchSub, nsfw: state.searchNsfw, after: after || '', nsfwOnly: state.searchNsfwOnly });
    const res = initial ? { ok: true } : await fetch(url);
    const data = initial || await res.json();
    if (myGen !== state.feedGen) return;
    if (!res.ok) {
      if (!append) feed.innerHTML = errState(escHtml(data.error||'Search failed'), 'feed');
      return;
    }
    if (!append) feed.innerHTML = '';
    if (!data.posts.length && !append) {
      feed.innerHTML = '<div class="state"><div class="state-icon">∅</div><div class="state-title">No results found</div></div>';
      return;
    }
    const startIdx = append ? feed.querySelectorAll('.post').length : 0;
    // Relevance-ranked NSFW search pages can repeat a post an earlier page showed
    const shown = append ? new Set([...feed.querySelectorAll('.post[data-post-id]')].map(el => el.dataset.postId)) : null;
    const posts = shown ? data.posts.filter(p => !shown.has(p.id)) : data.posts;
    feed.insertAdjacentHTML('beforeend', posts.map((p,i)=>renderPost(p,startIdx+i,true)).join(''));
    initMedia(feed);
    initGifVideos(feed);
    state.searchAfter = data.after;
    sentinel.classList.remove('loading');
  } catch { if (!append && myGen === state.feedGen) feed.innerHTML = errState('Network error', 'feed'); }
  finally  { if (myGen === state.feedGen) state.loading = false; }
}

export async function loadSearch(query, sort='relevance', time='all', sub='', nsfw=true, type='posts', after=null, nsfwOnly=false) {
  if (settings.nsfwHide || settings.nsfwSearchHide) nsfw = false;
  const nsfwOnlyOffered = !!window.__NSFW_ONLY_SEARCH__ && settings.nsfwOnlySearch && !settings.nsfwHide && !settings.nsfwSearchHide;
  nsfwOnly = nsfwOnly && nsfwOnlyOffered;
  if (sub) state.searchSubStored = sub;
  else if (query !== state.searchQuery) state.searchSubStored = '';

  state.searchMode  = true;
  state.profileMode = false;
  state.searchQuery = query;
  state.searchSort  = sort;
  state.searchTime  = time;
  state.searchSub   = sub;
  state.searchNsfw  = nsfw;
  state.searchNsfwOnly = nsfwOnly;
  state.searchAfter = null;
  state.afterToken  = null;
  state.communityAfter = null;
  state.userAfter   = null;
  state.searchType  = type;
  subInput.value = query;
  pvSubInput.value = query;
  document.title = `Search: ${query}${sub ? ` in r/${sub}` : ''} — RDVWR`;
  let _searchUrl = `https://www.reddit.com/search/?q=${encodeURIComponent(query)}&sort=${sort}`;
  if (sub) _searchUrl += `&restrict_sr=1&sr_nsfw=`;
  setMainOpen(_searchUrl);

  document.getElementById('ctx-icon-wrap').innerHTML = '';
  const ctxTitleEl = document.getElementById('ctx-title');
  const flairNav = state.searchFlairNav;
  if (query.startsWith('flair:') && flairNav && flairNav.query === query) {
    ctxTitleEl.innerHTML = `${sub ? `r/${escHtml(sub)}: ` : 'Search: '}${flairNav.html}`;
  } else {
    state.searchFlairNav = null;
    const queryLabel = query.startsWith('flair:') ? query : `"${query}"`;
    ctxTitleEl.textContent = sub ? `r/${sub}: ${queryLabel}` : `Search: ${queryLabel}`;
  }
  // No stats line: the sort and time it used to repeat are the sort bar's active tab
  // and time filter (the no-JS search header has none either).
  document.getElementById('ctx-stats').innerHTML = '';
  ctxInfo.classList.add('visible');

  const scopeCheckHtml = state.searchSubStored
    ? `<label class="scope-check-label"><input type="checkbox" class="scope-check-input" id="scope-check"${sub ? ' checked' : ''}><span>r/${escHtml(state.searchSubStored)}</span></label>`
    : '';
  const nsfwOnlyHtml = nsfwOnlyOffered
    ? `<label class="scope-check-label"><input type="checkbox" class="scope-check-input" id="nsfw-only-check"${nsfwOnly ? ' checked' : ''}><span>NSFW only</span></label>`
    : '';
  sortBar.innerHTML = SEARCH_SORT_BTN_HTML + (sort === 'top' ? buildTimeFilterHtml(time) : '') + scopeCheckHtml + nsfwOnlyHtml;
  sortBar.style.display = 'flex';
  setActiveButton(sortBar, 'ssort', sort);

  const isScopedSearch = !!sub || query.includes('flair:');
  if (isScopedSearch) {
    searchTypeBar.style.display = 'none';
    state.searchType = 'posts';
    type = 'posts';
  } else {
    searchTypeBar.style.display = 'flex';
    setActiveButton(searchTypeBar, 'stype', type);
  }
  sortBar.style.display = type === 'posts' ? 'flex' : 'none';

  if (type === 'communities') { await loadCommunityResults(query, after); }
  else if (type === 'users')  { await loadUserResults(query, after); }
  else                        { await loadSearchResults(query, sort, time, after); }
}

export async function loadCommunityResults(query, after=null, append=false) {
  if (append && state.loading) return;
  if (!append) state.feedGen++;
  const myGen = state.feedGen;
  state.loading = true;
  if (!append) showSkeletons();
  else sentinel.classList.add('loading');
  try {
    let url = `/api/search/communities?q=${encodeURIComponent(query)}`;
    if (after) url += `&after=${encodeURIComponent(after)}`;
    const initial = !append && takeInitialListing('search', { query, type: 'communities', sort: '', time: '', sub: '', nsfw: false, after: after || '' });
    const res = initial ? { ok: true } : await fetch(url);
    const data = initial || await res.json();
    if (myGen !== state.feedGen) return;
    if (!append) feed.innerHTML = '';
    if (!data.communities?.length && !append) {
      feed.innerHTML = '<div class="state"><div class="state-icon">∅</div><div class="state-title">No communities found</div></div>';
      return;
    }
    const startIdx = append ? feed.children.length : 0;
    feed.insertAdjacentHTML('beforeend', data.communities.map((c,i)=>renderCommunityCard(c,startIdx+i)).join(''));
    state.communityAfter = data.after;
    sentinel.classList.remove('loading');
  } catch { if (!append && myGen===state.feedGen) feed.innerHTML = errState('Network error', 'feed'); }
  finally  { if (myGen===state.feedGen) state.loading = false; }
}

export async function loadUserResults(query, after=null, append=false) {
  if (append && state.loading) return;
  if (!append) state.feedGen++;
  const myGen = state.feedGen;
  state.loading = true;
  if (!append) showSkeletons();
  else sentinel.classList.add('loading');
  try {
    let url = `/api/search/users?q=${encodeURIComponent(query)}`;
    if (after) url += `&after=${encodeURIComponent(after)}`;
    const initial = !append && takeInitialListing('search', { query, type: 'users', sort: '', time: '', sub: '', nsfw: false, after: after || '' });
    const res = initial ? { ok: true } : await fetch(url);
    const data = initial || await res.json();
    if (myGen !== state.feedGen) return;
    if (!append) feed.innerHTML = '';
    if (!data.users?.length && !append) {
      feed.innerHTML = '<div class="state"><div class="state-icon">∅</div><div class="state-title">No users found</div></div>';
      return;
    }
    const startIdx = append ? feed.children.length : 0;
    feed.insertAdjacentHTML('beforeend', data.users.map((u,i)=>renderUserCard(u,startIdx+i)).join(''));
    state.userAfter = data.after;
    sentinel.classList.remove('loading');
  } catch { if (!append && myGen===state.feedGen) feed.innerHTML = errState('Network error', 'feed'); }
  finally  { if (myGen===state.feedGen) state.loading = false; }
}
