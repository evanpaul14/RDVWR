# Changelog

Versions follow [semver](https://semver.org): major for breaking changes to settings, URLs or
environment variables, minor for new features, patch for fixes. The version lives in `VERSION`;
cut a release with `python scripts/release.py patch|minor|major`.

Add a line under **Unreleased** with each user-visible change.

## Unreleased

- Posts flaired OC no longer show a second OC badge next to the flair.
- The "↗ reddit" link on top-level comments is now a setting, off by default (Settings → Comments). `RDVWR_DEFAULT_SHOW_COMMENT_REDDIT=1` turns it on by default for an instance.
- Videos play better on slow connections: they start at a quality the connection can sustain instead of always the highest, keep buffering while paused, and recover from dropped connections where they were instead of restarting from the beginning. RedGifs videos switch to the smaller file when the connection is slow or playback stalls.
- `DIRECT_VIDEO=1` lets browsers download Reddit video straight from Reddit's CDN, for when the link to the server is the slow part (such as Tailscale).
- Gif posts play Reddit's video copy of the gif instead of the gif file, often 10x smaller or more, so large gifs load quickly instead of appearing stuck. "Open" and "download" links still give the original gif.
- Fixed a RedGifs error being cached for a week, which left that video broken.
- The Docker image keeps connections open between video segments and handles more slow downloads at once.

## 1.0.3 - 2026-12-22

- Security: replaced the `orjson` library, which has unfixed memory-safety flaws, with `jiter`. If you run your own instance, also uninstall it: `pip uninstall orjson`.
- Going back from a post and then forward again now returns you to the same place in its comments, with threads still expanded or collapsed as you left them.
- Fixed download buttons on touch devices closing the post instead of downloading.
- Clicking a Reddit-hosted video, RedGifs video or video-file gif thumbnail in compact and minimal feeds now plays it in the lightbox.
- Video posts now carry a "video" badge on their thumbnail in compact and minimal feeds, like the count badge on galleries.
- Fixed the duplicates page always failing with a 403: Reddit now blocks that endpoint, so it is answered by searches for the post's link.

## 1.0.2 - 2026-12-20

- Feeds load heavy media in order of need: gif videos, redgifs videos, HLS players and gallery gif previews start downloading just before they scroll into view (on screen first, then what is ahead in the scroll direction), and wait out a fast fling instead of loading everything passed. Gallery gif previews wait until everything else nearby has loaded. Once a gallery slide has loaded, the next one is fetched quietly (in the post view, only after you start moving through it). With Save-Data on, only what is on screen loads; nothing speculative loads while the image viewer is open.
- Fixed the image viewer on mobile: the image no longer covers the close button.
- Switching gallery images in the lightbox now hides the previous image and shows a spinner until the next one loads, and preloads the neighbouring images.
- The subreddit sidebar's About section has a translate button.

## 1.0.1 - 2026-12-17

- A post whose comments every source returns empty now says "Reddit returned no comments" instead of a 403 block message.
- The post view's meta row (votes, time, "view original", actions) is vertically aligned.

## 1.0.0 - 2026-12-17

First versioned release, covering everything built since the project began in May 2026.

- Single-page Reddit viewer: feeds, posts, threaded comments, search, user profiles, wiki, live threads and RSS.
- Media: galleries, Reddit HLS video with synced audio, redgifs, YouTube, Streamable, Imgur albums, lightbox and downloads.
- GraphQL-first upstream access with REST fallback, OAuth device rotation, WAF cooldown and a `/healthz` probe.
- Server-rendered pages with a full no-JS fallback and cookie-based settings.
- Logged-in account actions: voting, joining, commenting and posting.
- Visitor settings, filters, custom theme and settings backup codes.
