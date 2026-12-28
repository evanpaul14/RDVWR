# RDVWR

> A minimal Reddit viewer

![RDVWR UI](https://files.catbox.moe/gh1ne8.png)

**10-second pitch:** RDVWR is a lightweight front-end for Reddit. Browse subreddits, posts, comments, user profiles, and search — no Reddit account required.

- 🚀 Lightweight: 67–79% fewer requests than reddit.com
- 🔓 No Reddit account required
- 🖼️ Media support: galleries, Reddit video (HLS + audio sync), YouTube, GIFs etc.
- 🌙 15 themes (dark, light, system, Dracula, Nord, Gruvbox, Tokyo Night…) plus your own custom colors, mobile-friendly

---

## Table of Contents

1. [About](#about)
   - [Features](#features)
   - [Built with](#built-with)
2. [Comparison](#comparison)
   - [Speed](#speed)
3. [Deployment](#deployment)
   - [Docker](#docker)
   - [Running from source](#running-from-source)
4. [Configuration](#configuration)
   - [Environment variables](#environment-variables)
   - [Default settings](#default-settings)
   - [Reddit login](#reddit-login)
   - [Media proxying](#media-proxying)
   - [Health check](#health-check)
5. [Credit](#credit)

---

# About

RDVWR is a single-page Reddit viewer. A Python/Flask backend proxies Reddit's API, and a vanilla JS frontend handles routing and rendering in the browser.

## Features

- Subreddit, multireddit and home feeds with sort/time filters
- Post view with nested comment threads, duplicates, wiki pages and live threads
- User profiles (posts + comments)
- Subreddit, user and post search
- Local saved posts and subscriptions, plus read tracking (all stored in your browser)
- Settings backup: copy a restore link or settings code to move settings, filters and subscriptions to another browser
- Filters that hide posts from chosen subreddits, users, or with chosen words in the title
- Atom feeds for subreddits and users at Reddit's own URLs (`/r/pics.rss`, `/r/pics/top.rss?t=week`, `/user/name.rss`)
- Optional Reddit login for voting, commenting and posting (see [Reddit login](#reddit-login))
- Media support: galleries, Reddit video (HLS + audio sync), YouTube, GIFs etc.
- 15 themes (dark, light, system, Dracula, Nord, Gruvbox, Tokyo Night…), mobile-friendly
- Custom theme: pick Theme → Custom in settings and choose your own background, text, border, accent and upvote colors (starting from any built-in theme); the colors are saved in settings backups
- Works without JavaScript: every page is also server-rendered, with its own cookie-based settings page (`/settings`)

The no-JavaScript settings support themes (including custom colors), all three layouts, feed/comment defaults,
the logged-in Home feed choice, server-fetched comment pictures, awards, media privacy,
and content filters, with a reset-to-defaults button. They are independent of the JS
app's browser settings. Navigation uses links/forms, comment and spoiler toggles use
native disclosures, and feeds use previous/next links. Profile details and trophies,
account actions and media downloads are also available. Comment pictures use the
backend's bounded initial batch; additional pictures need the JS client's lazy loading.
Browser-local saved posts, local subscriptions, read history, clipboard actions,
keyboard shortcuts and custom media controls require JavaScript. Native Reddit video
plays with sound in browsers that support HLS; other browsers get the MP4 fallback.

## Built with

- **Backend:** [Python](https://www.python.org/) / [Flask](https://flask.palletsprojects.com/) — proxies Reddit's API (spoofed OAuth, public JSON, and the app's GraphQL as a fallback when Reddit blocks REST)
- **Frontend:** Vanilla JS with client-side routing
- [marked](https://github.com/markedjs/marked) + [DOMPurify](https://github.com/cure53/DOMPurify) for client-side Markdown; [Wenmode](https://wenmode.lepture.com/) + an HTML allowlist for no-JS post/comment Markdown (including tables, task lists, spoilers, and superscripts)
- [hls.js](https://github.com/video-dev/hls.js) for video

---

# Comparison

## Speed

| Page | Metric | self-hosted rdvwr | reddit.com | Change vs. reddit.com |
|---|---|---:|---:|---:|
| Home | First post available | 233 ms | 356 ms | 34.6% shorter |
| Home | Browser load event | 202 ms | 1481 ms | 86.3% shorter |
| Home | Completed-response bytes | 0.85 MiB | 5.56 MiB | 84.7% fewer |
| Home | Requests started | 32 | 138 | 76.8% fewer |
| Feed (r/pics) | First post available | 202 ms | 370 ms | 45.3% shorter |
| Feed (r/pics) | Browser load event | 266 ms | 1053 ms | 74.7% shorter |
| Feed (r/pics) | Completed-response bytes | 1.98 MiB | 3.48 MiB | 43.1% fewer |
| Feed (r/pics) | Requests started | 29 | 121 | 76.0% fewer |

---

# Deployment

## Docker

### Docker Compose

```bash
git clone https://github.com/evanpaul14/RDVWR.git
cd RDVWR
docker compose up -d --build
```

To have `/healthz` report the exact build (the image has no `.git`), pass it in when building:

```bash
APP_BUILD=$(git describe --tags --match 'v[0-9]*' | sed 's/^v//') APP_COMMIT=$(git rev-parse --short HEAD) docker compose up -d --build
```

Without them it reports the release version only. Serves on port 8002. Set any of the [environment variables](#environment-variables) in the environment (or a `.env` file) to pass them through. Reddit login cookies are kept in the `rdvwr-data` volume so they survive rebuilds.

## Running from source

```bash
git clone https://github.com/evanpaul14/RDVWR.git
cd RDVWR
pip install -r requirements.txt
python app.py
```

Opens at `http://localhost:8002`.

Run the tests with:

```bash
pip install -r requirements-dev.txt
python3 -m pytest tests/
```

---

# Configuration

## Environment variables

| Name | Default | Description |
|---|---|---|
| `REDDIT_OAUTH` | `1` | Spoofs Reddit OAuth. Set `0` to disable and use public JSON API. |
| `GITHUB_DISPATCH_TOKEN` | _(unset)_ | Fine-grained GitHub token (Actions read/write on the repo). When comment loading fails, the server uses it to run the `update-gql-hash` workflow right away instead of waiting for its daily run. |
| `BASE_PATH` | _(unset)_ | Serve the app under a URL prefix, e.g. `/rdvwr`, behind a reverse proxy that strips it (such as Caddy's `handle_path`). Routes stay root-relative; only the URLs the app emits are prefixed. |
| `PROXY_MEDIA` | `0` | Set to `1` to route media through the server (see below). |
| `DIRECT_VIDEO` | `0` | Set to `1` to let browsers download Reddit video directly from `v.redd.it` (see [Slow connections](#slow-connections-and-tailscale)). Ignored with `PROXY_MEDIA=1`. |
| `DISABLE_NSFW` | `0` | Set to `1` to strip over-18 posts/communities from every response and 404 direct links to them. |
| `RDVWR_ENABLE_NSFW_ONLY_SEARCH` | `0` | Set to `1` to offer an "NSFW only" checkbox in search (next to the "limit to r/sub" one) that limits results to over-18 posts. Adds a matching toggle to the settings panel, on by default; hidden while this is `0` or `DISABLE_NSFW=1`. The checkbox is also hidden when the visitor hides NSFW posts. |
| `DISABLE_DOWNLOADS` | `0` | Set to `1` to 403 the `/api/download*` endpoints (including the ffmpeg-based reddit-video merge). |
| `RDVWR_DISABLE_PERSONALIZED_HOME` | `0` | Set to `1` to disable the personalized (logged-in) home feed entirely. |
| `REDDIT_LOGIN` | `0` | Set to `1` to enable logging in to a Reddit account from the settings panel (see [Reddit login](#reddit-login)). |
| `REDDIT_LOGIN_FILE` | `.reddit_login.json` next to the app | Where the stored Reddit login cookies are saved. The Docker image sets `/data/.reddit_login.json`. |
| `LANG_MODEL_CACHE_DIR` | `.cache` next to the app | Where the translate button's language detector unpacks its model (~70 MB, once per version) so it can be memory-mapped instead of loaded into RAM. The Docker image builds it at image build time. |
| `REDDIT_LOGIN_OWNER_KEY` | _(unset)_ | With `REDDIT_LOGIN=1`, a long random passphrase that lets you use the logged-in account from other devices behind a reverse proxy: enter it once per browser at `/auth/owner`. Serve over HTTPS. |
| `REDIS_URL` | _(unset)_ | Backs the response cache with Redis instead of in-process state, so it stays correct across multiple `WEB_CONCURRENCY` workers or horizontally-scaled instances. Leave unset for a single-instance deployment. |
| `RATE_LIMIT` | `600` | Requests per minute allowed from one client IP, across the whole app (static files and `/healthz` aren't counted). Over it, requests get a 429. `0` turns it off. Behind a reverse proxy on the same machine, the client IP is read from `CF-Connecting-IP`, `X-Real-IP` or `X-Forwarded-For`. Counted per worker unless `REDIS_URL` is set. |
| `RATE_LIMIT_DOWNLOADS` | `20` | A separate, tighter per-minute limit for the `/api/download*` endpoints. `0` turns it off. |
| `FFMPEG_MAX_JOBS` | `2` | How many Reddit video downloads (ffmpeg video+audio merges) can run at once per worker. Further requests get a 503 until one finishes. |
| `WEB_CONCURRENCY` | `1` | gunicorn worker count. Only raise this once `REDIS_URL` is set — otherwise each worker has its own cache. |
| `ALL_PROXY` | _(unset)_ | Forward proxy for all outbound Reddit/media requests, e.g. `socks5h://127.0.0.1:9050` or `http://user:pass@host:port`. Sets both `HTTP_PROXY` and `HTTPS_PROXY` at once (same convention as [Redlib](https://github.com/redlib-org/redlib)). |
| `HTTP_PROXY` / `HTTPS_PROXY` | _(unset)_ | Same as `ALL_PROXY` but scoped to one scheme. `http://`, `https://`, `socks4://`, `socks4a://`, `socks5://`, and `socks5h://` proxy URLs are all supported. |

### Default settings

These set the out-of-the-box value for each toggle in the settings panel. A visitor changing a
setting always overrides these — they're only the starting point (stored in their browser via
`localStorage`, same as [Redlib's `REDLIB_DEFAULT_*` vars](https://github.com/redlib-org/redlib)).

| Name | Default | Allowed values |
|---|---|---|
| `RDVWR_DEFAULT_THEME` | `dark` | `dark`, `light`, `system`, `black`, `dracula`, `nord`, `gruvboxdark`, `gruvboxlight`, `tokyonight`, `icebergdark`, `doomone`, `laserwave`, `violet`, `gold`, `rosebox` |
| `RDVWR_DEFAULT_LAYOUT` | `card` | `card`, `compact`, `minimal` |
| `RDVWR_DEFAULT_SUB_SORT` | `hot` | `hot`, `new`, `top`, `rising`, `controversial` |
| `RDVWR_DEFAULT_SUB_TIME` | `day` | `hour`, `day`, `week`, `month`, `year`, `all` |
| `RDVWR_DEFAULT_COMMENT_SORT` | `confidence` | `confidence`, `top`, `new`, `controversial`, `old`, `qa` |
| `RDVWR_DEFAULT_HOME_FEED` | `personalized` | `personalized`, `subscribed`, `popular` |
| `RDVWR_DEFAULT_POPULAR_REGION` | *(empty)* | r/popular's region: empty lets Reddit pick it from the server's IP; `GLOBAL`, a country code Reddit supports (`GB`, `DE`, `JP`, …) or a US state (`US_CA`); the full list is `POPULAR_REGION_CHOICES` in `core/config.py` |
| `RDVWR_DEFAULT_PERSONALIZED_HOME` | `1` | `0` turns the personalized home feed off by default (it only applies with pasted cookies or a [Reddit login](#reddit-login)) |
| `RDVWR_DEFAULT_PAGINATION` | `0` | `1` disables infinite scroll in favor of a "load more" button |
| `RDVWR_DEFAULT_SHOW_AVATARS` | `0` | `1` shows profile pictures |
| `RDVWR_DEFAULT_SHOW_AWARDS` | `1` | `0` hides award icons on posts and comments |
| `RDVWR_DEFAULT_SHOW_COMMENT_REDDIT` | `0` | `1` shows an "↗ reddit" link on top-level comments that opens the thread on Reddit |
| `RDVWR_DEFAULT_SHOW_BANNERS` | `0` | `1` shows subreddit banner images above their feeds |
| `RDVWR_DEFAULT_LINK_EXTERNAL_MEDIA` | `0` | `1` links out to third-party media instead of embedding it |
| `RDVWR_DEFAULT_TRANSLATE_BUTTON` | `auto` | `auto` shows the translate button only on text that isn't in the visitor's browser language (needs the `py3langid` package; without it the button shows everywhere), `always`, `never` |
| `RDVWR_DEFAULT_NSFW_BLUR` | `0` | `1` blurs NSFW thumbnails |
| `RDVWR_DEFAULT_NSFW_HIDE` | `0` | `1` hides NSFW posts |
| `RDVWR_DEFAULT_NSFW_SEARCH_HIDE` | `0` | `1` hides NSFW content in search |
| `RDVWR_DEFAULT_MARK_READ` | `1` | `0` stops marking posts as read on scroll |
| `RDVWR_DEFAULT_HIDE_READ_HOME` *(experimental)* | `0` | `1` hides read posts on the home feed. No settings-panel toggle; set via env var only. |
| `RDVWR_DEFAULT_HIDE_READ_SUB` *(experimental)* | `0` | `1` hides read posts in subreddits. No settings-panel toggle; set via env var only. |

## Reddit login

Set `REDDIT_LOGIN=1` to add a "Reddit account" section to settings. Reddit no longer issues API apps, so there's no OAuth: sign in on reddit.com in your own browser, then paste the session cookies into the form (F12 → Application → Cookies → right-click the `reddit.com` row → Copy all as header value). The server checks them against Reddit and stores them.

**What you get (JS app and no-JS pages):**

- Personalized Home feed, and your vote shown on posts
- Up/down vote arrows on posts and comments
- Join/leave on the real subreddit; the Subscribed feed (`/subscribed`) becomes your account's own front page, with no 50-subreddit cap
- Comment box and reply buttons in the post view
- Create posts from the header "+" button or `/submit`: text, link, image, gallery and video, with optional flair
- Comments can carry one image or GIF
- `/account`: your own posts and comments (edit/delete), profile picture, sign out

**Limits and requirements:**

- Uploads go straight from the server to Reddit: images/GIFs up to 20 MB, videos up to 100 MB. They are held in memory, so mind the size on a small machine.
- Video posts need `ffmpeg` on the server for the poster frame Reddit requires.
- A comment with an image is sent as rich text, so markdown formatting in that comment isn't applied.
- Needs a writable disk, so it won't work on Vercel.

**Security:**

- Cookies go only to Reddit and are never sent back to the browser.
- They're stored in `.reddit_login.json` (mode 0600; override the path with `REDDIT_LOGIN_FILE`). Logging out deletes the file.
- These controls never appear on the public site: login and account routes only answer requests coming directly from the server's own machine, so use `localhost` or an SSH tunnel.
- To use the account from other devices behind a reverse proxy, set `REDDIT_LOGIN_OWNER_KEY` (see [Environment variables](#environment-variables)).

## Media proxying

`PROXY_MEDIA=1` routes images, videos and gifs from Reddit, Imgur and Giphy through the server (`/api/m/`), so the browser never contacts those CDNs directly.

> [!WARNING]
> All media bandwidth then flows through the server.

## Slow connections and Tailscale

Reddit video is streamed through the server by default, even with `PROXY_MEDIA=0`. Over Tailscale (above all when it falls back to a relay) or a slow home upload, that link is usually the bottleneck.

`DIRECT_VIDEO=1` makes the player fetch video segments straight from Reddit's CDN, and go back through the server by itself if the CDN can't be reached. Reddit's CDN then sees the visitor's IP address, as it already does for images unless `PROXY_MEDIA=1`. Visitors who turn on "link external media" keep getting video through the server. RedGifs videos always go through the server.

Run the app with gunicorn (the Docker image does) rather than `python app.py`, which opens a new connection for every video segment. `tailscale status` shows whether a device is connected `direct` or through a `relay`.

## Health check

`GET /healthz` returns JSON for uptime monitors and load balancers, with no identities, tokens or cookies in it:

```json
{"status": "ok",
 "oauth": {"enabled": true, "pool_size": 3, "tokens_valid": 3, "ever_acquired": true},
 "gql": {"hashes": 13, "last_github_check_secs_ago": null},
 "cache": {"backend": "memory", "ok": true}}
```

It answers `200` normally and `503` with `"status": "degraded"` when the Redis cache is unreachable, or when OAuth has issued tokens before but none are currently valid. Tokens are minted on demand, so a freshly started server with none yet is still `ok`.

`parsed` counts, per source (`rest_post`, `gql_post`, `rest_comment`, `gql_comment`, `archive_comment`), the items parsed in the last hour and how many lacked each field they should always carry. When most of at least 20 items lack one, `warnings` names it: Reddit has probably renamed or dropped that field, and the parsers are filling in blanks. Warnings don't change the status.

---

# Credit

- [Redlib](https://github.com/redlib-org/redlib) for the Reddit OAuth spoofing logic and feature inspiration
- [Nachtalb/redlib](https://github.com/Nachtalb/redlib), a Redlib fork that tracks Reddit's changes closely, for the working TLS fingerprint list, the HTTP/1.1 fix for GraphQL requests, and other fixes found in its commit history
