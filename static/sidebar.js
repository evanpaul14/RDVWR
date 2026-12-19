import { escHtml, fmtNum, fmtDate, timeAgo, BASE } from './utils.js';
import { renderMd, waitForMdLibs } from './render.js';
import { getAbout } from './about-cache.js';
import { translateBtnHtml } from './translate.js';

// Reddit subreddit/user/live/post/wiki links open in the app (links.js intercepts them);
// anything else opens in a new tab.
const IN_APP_LINK_RE = /^(?:https?:\/\/(?:www\.|old\.|new\.|np\.)?reddit\.com)?\/(?:r|u|user|live)\//i;
function linkAttrs(url) {
  return `href="${escHtml(url)}"` + (IN_APP_LINK_RE.test(url || '') ? '' : ' target="_blank" rel="noopener noreferrer"');
}

function renderWidget(w) {
  const title = w.name ? `<div class="sidebar-section-title">${escHtml(w.name)}</div>` : '';
  if (w.kind === 'community-list') {
    const items = w.items.map(c => `<a class="sidebar-community" href="${BASE}/r/${escHtml(c.name)}" data-nav="/r/${escHtml(c.name)}">`+
      (c.icon ? `<img class="sidebar-community-icon" src="${escHtml(c.icon)}" alt="" loading="lazy">` : `<span class="sidebar-community-icon sidebar-community-icon--blank"></span>`)+
      `<span class="sidebar-community-name">r/${escHtml(c.name)}</span>`+
      (c.subscribers ? `<span class="sidebar-community-subs">${fmtNum(c.subscribers)}</span>` : '')+
      `</a>`).join('');
    return `<div class="sidebar-section">${title}<div class="sidebar-community-list">${items}</div></div>`;
  }
  if (w.kind === 'calendar') {
    const items = w.events.map(ev => `<li class="sidebar-event">
      <span class="sidebar-event-title">${escHtml(ev.title)}</span>
      ${ev.startTime ? `<span class="sidebar-event-time">${ev.allDay ? '' : timeAgo(ev.startTime)}</span>` : ''}
    </li>`).join('');
    return `<div class="sidebar-section">${title}<ul class="sidebar-events">${items}</ul></div>`;
  }
  if (w.kind === 'image') {
    const items = w.images.map(im => {
      const img = `<img class="sidebar-widget-img" src="${escHtml(im.url)}" alt="" loading="lazy">`;
      return im.linkUrl ? `<a ${linkAttrs(im.linkUrl)}>${img}</a>` : img;
    }).join('');
    return `<div class="sidebar-section">${title}${items}</div>`;
  }
  if (w.kind === 'textarea') {
    return `<div class="sidebar-section">${title}<div class="sidebar-desc md">${renderMd(w.text)}</div></div>`;
  }
  if (w.kind === 'button') {
    const items = w.buttons.map(b =>
      `<a class="sidebar-widget-btn" ${linkAttrs(b.url)}${b.color ? ` style="border-color:${escHtml(b.color)}"` : ''}>${escHtml(b.text)}</a>`
    ).join('');
    return `<div class="sidebar-section">${title}<div class="sidebar-widget-btns">${items}</div></div>`;
  }
  if (w.kind === 'menu') {
    const items = w.links.map(l => `<a class="sidebar-menu-link" ${linkAttrs(l.url)}>${escHtml(l.text)}</a>`).join('');
    return `<div class="sidebar-section">${title}<div class="sidebar-menu">${items}</div></div>`;
  }
  return '';
}

const sidebarPanel = document.getElementById('sidebar-panel');
const sidebarInner = document.getElementById('sidebar-inner');

// The sort bar's Sidebar button and the header's "about" link (phones) both toggle it.
function setToggleState(open) {
  for (const btn of document.querySelectorAll('#sidebar-toggle-btn, .ctx-about')) {
    btn.classList.toggle('active', open);
    btn.setAttribute('aria-expanded', String(open));
  }
}

let sidebarOpen   = false;
let sidebarKey    = '';
let _sidebarCache = new Map();
const SIDEBAR_CACHE_TTL = 5 * 60 * 1000;

export function closeSidebar() {
  sidebarOpen = false;
  sidebarKey  = '';
  sidebarPanel.classList.remove('open');
  setToggleState(false);
}

export async function toggleSidebar(sub) {
  const key = `r:${sub}`;
  if (sidebarOpen && sidebarKey === key) { closeSidebar(); return; }
  sidebarKey = key;
  sidebarOpen = true;
  sidebarPanel.classList.add('open');
  setToggleState(true);

  const cached = _sidebarCache.get(sub);
  if (cached && Date.now() - cached.ts < SIDEBAR_CACHE_TTL) {
    sidebarInner.innerHTML = cached.html;
    return;
  }

  sidebarInner.innerHTML = '<div style="padding:10px 0;font-family:var(--mono);font-size:var(--fs-xs);color:var(--tx3)">Loading…</div>';

  try {
    const knownAbout = getAbout(sub);
    const [, aboutRes, rulesRes, widgetsRes] = await Promise.all([waitForMdLibs(),
      knownAbout ? null : fetch(`/api/r/${encodeURIComponent(sub)}/about`),
      fetch(`/api/r/${encodeURIComponent(sub)}/rules`),
      fetch(`/api/r/${encodeURIComponent(sub)}/widgets`),
    ]);
    const about = knownAbout || (aboutRes.ok ? await aboutRes.json() : {});
    const rulesData = rulesRes.ok ? await rulesRes.json() : {rules:[]};
    const widgetsData = widgetsRes.ok ? await widgetsRes.json() : {widgets:[]};

    let html = '';
    if (about.description) {
      html += `<div class="sidebar-section">
        <div class="sidebar-section-title">About ${translateBtnHtml(about.lang)}</div>
        <div class="sidebar-desc md">${renderMd(about.sidebar || about.description)}</div>
      </div>`;
    }
    if (about.ranking || about.created_utc) {
      html += `<div class="sidebar-section">
        <div class="sidebar-section-title">Community</div>
        ${about.ranking ? `<div class="sidebar-desc">${escHtml(about.ranking)}</div>` : ''}
        ${about.created_utc ? `<div class="sidebar-desc">Created ${fmtDate(about.created_utc)}</div>` : ''}
      </div>`;
    }
    if (rulesData.rules?.length) {
      const rulesHtml = rulesData.rules.map((r, i) =>
        `<li class="sidebar-rule"><span class="sidebar-rule-num">${i+1}.</span>${escHtml(r.short_name)}</li>`
      ).join('');
      html += `<div class="sidebar-section">
        <div class="sidebar-section-title">Rules</div>
        <ul class="sidebar-rules">${rulesHtml}</ul>
      </div>`;
    }
    if (widgetsData.widgets?.length) {
      html += widgetsData.widgets.map(renderWidget).join('');
    }
    if (!html) html = '<div style="font-family:var(--mono);font-size:var(--fs-xs);color:var(--tx3)">No sidebar content.</div>';
    _sidebarCache.set(sub, { html, ts: Date.now() });
    sidebarInner.innerHTML = html;
  } catch {
    sidebarInner.innerHTML = '<div style="font-family:var(--mono);font-size:var(--fs-xs);color:var(--tx3)">Failed to load sidebar.</div>';
  }
}

let _userSidebarCache = new Map();

export async function toggleUserSidebar(username) {
  const key = `u:${username}`;
  if (sidebarOpen && sidebarKey === key) { closeSidebar(); return; }
  sidebarKey = key;
  sidebarOpen = true;
  sidebarPanel.classList.add('open');
  setToggleState(true);

  const cached = _userSidebarCache.get(username);
  if (cached && Date.now() - cached.ts < SIDEBAR_CACHE_TTL) {
    sidebarInner.innerHTML = cached.html;
    return;
  }

  sidebarInner.innerHTML = '<div style="padding:10px 0;font-family:var(--mono);font-size:var(--fs-xs);color:var(--tx3)">Loading…</div>';

  try {
    const [, aboutRes, overviewRes, trophiesRes] = await Promise.all([waitForMdLibs(),
      fetch(`/api/user/${encodeURIComponent(username)}/about`),
      fetch(`/api/user/${encodeURIComponent(username)}/overview?sort=new`),
      fetch(`/api/user/${encodeURIComponent(username)}/trophies`),
    ]);
    const about = aboutRes.ok ? await aboutRes.json() : {};
    const overviewData = overviewRes.ok ? await overviewRes.json() : { items: [] };
    const trophiesData = trophiesRes.ok ? await trophiesRes.json() : { trophies: [] };

    let html = '';
    if (about.description) {
      html += `<div class="sidebar-section">
        <div class="sidebar-section-title">About</div>
        <div class="sidebar-desc md">${renderMd(about.description)}</div>
      </div>`;
    }
    if (about.created_utc) {
      html += `<div class="sidebar-section">
        <div class="sidebar-section-title">Cake day</div>
        <div class="sidebar-desc">${fmtDate(about.created_utc)}</div>
      </div>`;
    }
    const badges = [
      about.is_employee        && ['Reddit Admin', 'badge-sticky'],
      about.is_mod              && ['Moderator', 'badge-oc'],
      about.is_premium          && ['Reddit Premium', 'badge-poll'],
      about.verified             && ['Verified', 'badge-oc'],
      about.has_verified_email  && ['Verified Email', 'badge-spoiler'],
    ].filter(Boolean);
    if (badges.length) {
      html += `<div class="sidebar-section">
        <div class="sidebar-section-title">Contributor Status</div>
        <div class="sidebar-badges">${badges.map(([label, cls]) => `<span class="badge ${cls}">${escHtml(label)}</span>`).join('')}</div>
      </div>`;
    }
    if (about.karma_total !== undefined) {
      html += `<div class="sidebar-section">
        <div class="sidebar-section-title">Karma</div>
        <div class="sidebar-desc">${fmtNum(about.karma_total)} total · ${fmtNum(about.karma_post)} post · ${fmtNum(about.karma_comment)} comment${about.karma_award ? ` · ${fmtNum(about.karma_award)} award` : ''}</div>
      </div>`;
    }
    const counts = new Map();
    for (const item of overviewData.items || []) {
      const s = item.data?.subreddit;
      if (s) counts.set(s, (counts.get(s) || 0) + 1);
    }
    const activeSubs = [...counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 8);
    if (activeSubs.length) {
      const items = activeSubs.map(([s]) =>
        `<a class="sidebar-community" href="${BASE}/r/${escHtml(s)}" data-nav="/r/${escHtml(s)}">`+
        `<span class="sidebar-community-name">r/${escHtml(s)}</span>`+
        `</a>`).join('');
      html += `<div class="sidebar-section">
        <div class="sidebar-section-title">Active Subreddits</div>
        <div class="sidebar-community-list">${items}</div>
      </div>`;
    }
    if (trophiesData.trophies?.length) {
      const items = trophiesData.trophies.map(t =>
        `<div class="sidebar-trophy" title="${escHtml(t.description)}">`+
        (t.icon ? `<img class="sidebar-trophy-icon" src="${escHtml(t.icon)}" alt="" loading="lazy">`
                : `<span class="sidebar-trophy-icon sidebar-trophy-icon--blank"></span>`)+
        `<span class="sidebar-trophy-meta">`+
        `<span class="sidebar-trophy-name">${escHtml(t.name)}</span>`+
        (t.granted_at ? `<span class="sidebar-trophy-date">${fmtDate(t.granted_at)}</span>` : '')+
        `</span>`+
        `</div>`).join('');
      html += `<div class="sidebar-section">
        <div class="sidebar-section-title">Trophies</div>
        <div class="sidebar-trophies">${items}</div>
      </div>`;
    }
    if (!html) html = '<div style="font-family:var(--mono);font-size:var(--fs-xs);color:var(--tx3)">No profile info available.</div>';
    _userSidebarCache.set(username, { html, ts: Date.now() });
    sidebarInner.innerHTML = html;
  } catch {
    sidebarInner.innerHTML = '<div style="font-family:var(--mono);font-size:var(--fs-xs);color:var(--tx3)">Failed to load sidebar.</div>';
  }
}
