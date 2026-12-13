"""Tests for the server-rendered pages and their no-JS (noscript) fallback:
routes/pages.py, routes/page_data.py, routes/ns_settings.py, ns_prefs.py,
template_helpers.py, and the noscript HTML sanitizer in media_detection.py.

Reddit is mocked per URL (see _reddit), so no network traffic is made."""

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import re
import pytest
from unittest.mock import patch

from core import cache, config
from reddit import client as reddit_client
from app import app
from parsing.reddit_html import sanitize_reddit_html
from tests.test_routes import MockResponse, _make_listing, _make_post


@pytest.fixture(autouse=True)
def no_oauth(monkeypatch):
    monkeypatch.setattr(reddit_client, "REDDIT_OAUTH", False)
    cache._view_cache.clear()
    cache._fetch_cache.clear()


@pytest.fixture(autouse=True)
def no_gql_user(monkeypatch):
    from routes import users
    monkeypatch.setattr(users, "fetch_gql_user_about", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("gql down")))


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        c.environ_base = {"HTTP_SEC_FETCH_SITE": "same-origin"}
        yield c


def _reddit(routes):
    """A SESSION.get side_effect answering each request from the first `routes` entry
    whose regex matches the URL: {pattern: data | MockResponse}. Anything else 404s."""
    def get(url, *args, **kwargs):
        for pattern, answer in routes.items():
            if re.search(pattern, url):
                return answer if isinstance(answer, MockResponse) else MockResponse(answer)
        return MockResponse({}, status_code=404)
    return get


def _noscript(resp):
    """The <noscript> fallback markup of a rendered page."""
    html = resp.get_data(as_text=True)
    m = re.search(r'<noscript>(?!<style)(.*)</noscript>', html, re.S)
    assert m, "page has no noscript fallback"
    return m.group(1)


def _comments_payload(comments=()):
    post = {**_make_post("abc123", "Post title", "testsub"), "author": "op",
            "permalink": "/r/testsub/comments/abc123/post_title/"}
    return [{"data": {"children": [{"kind": "t3", "data": post}]}},
            {"data": {"children": list(comments)}}]


def _comment(cid, body="hi", author="someone", replies=None):
    return {"kind": "t1", "data": {
        "id": cid, "author": author, "body": body, "body_html": f"&lt;p&gt;{body}&lt;/p&gt;",
        "score": 1, "created_utc": 1700000000,
        "replies": {"data": {"children": replies}} if replies else "",
    }}


# ── Preferences ───────────────────────────────────────────────────────────────

class TestPrefs:
    def test_defaults_come_from_default_settings(self):
        from core.ns_prefs import all_prefs
        with app.test_request_context("/"):
            prefs = all_prefs()
        assert prefs["theme"] == config.DEFAULT_SETTINGS["theme"]

    def test_invalid_enum_cookie_falls_back_to_default(self):
        from core.ns_prefs import get_pref
        with app.test_request_context("/", headers={"Cookie": "ns_layout=bogus"}):
            assert get_pref("layout") == config.DEFAULT_SETTINGS["layout"]

    def test_off_cookie_overrides_an_on_default(self, monkeypatch):
        from core.ns_prefs import get_pref
        monkeypatch.setitem(config.DEFAULT_SETTINGS, "nsfwBlur", True)
        with app.test_request_context("/", headers={"Cookie": "ns_nsfw_blur=0"}):
            assert get_pref("nsfw_blur") is False


class TestSettingsPage:
    def test_layout_has_skip_link_to_main(self, client):
        resp = client.get("/settings?next=/r/pics")
        html = _noscript(resp)
        assert '<a class="skip-link" href="#ns-main">' in html
        assert '<main id="ns-main"' in html
        page = resp.get_data(as_text=True)
        assert 'href="#main-content"' in page and '<main id="main-content"' in page

    def test_get_renders_form(self, client):
        html = _noscript(client.get("/settings?next=/r/pics"))
        assert 'name="next" value="/r/pics"' in html
        assert 'name="theme"' in html

    def test_post_sets_cookies_and_redirects(self, client):
        resp = client.post("/settings", data={"next": "/r/pics", "theme": "light", "layout": "bogus",
                                              "nsfw_blur": "1"})
        assert resp.status_code == 302
        assert resp.headers["Location"] == "/r/pics"
        cookies = resp.headers.getlist("Set-Cookie")
        assert any(c.startswith("ns_theme=light") for c in cookies)
        assert any(c.startswith("ns_nsfw_blur=1") for c in cookies)
        # An invalid enum value clears the cookie instead of storing it.
        assert any(c.startswith("ns_layout=;") for c in cookies)

    @pytest.mark.parametrize("bad", ["//evil.example", "https://evil.example", "/\\evil.example"])
    def test_post_rejects_offsite_next(self, client, bad):
        resp = client.post("/settings", data={"next": bad})
        assert resp.headers["Location"] == "/"

    def test_prefs_apply_to_pages(self, client):
        client.set_cookie("ns_theme", "light")
        client.set_cookie("ns_layout", "minimal")
        resp = client.get("/saved")
        html = resp.get_data(as_text=True)
        assert 'class="theme-light minimal-mode' in html


# ── Sanitizer ─────────────────────────────────────────────────────────────────

class TestSanitizer:
    def test_spoiler_kept_as_spoiler(self):
        out = sanitize_reddit_html('<p><span class="md-spoiler-text">secret</span></p>')
        assert '<span class="spoiler" tabindex="0">secret</span>' in out

    def test_other_spans_dropped(self):
        assert sanitize_reddit_html('<p><span style="x">a</span></p>') == '<p>a</p>'

    def test_reddit_links_become_local(self):
        out = sanitize_reddit_html('<a href="https://old.reddit.com/r/pics/comments/abc/x/">l</a>')
        assert out == '<a href="/r/pics/comments/abc/x/">l</a>'

    def test_subreddit_search_links_become_local_search(self):
        out = sanitize_reddit_html('<a href="/r/pics/search?q=flair%3AOC&amp;restrict_sr=on">OC</a>')
        assert out == '<a href="/search?q=flair%3AOC&amp;sub=pics">OC</a>'

    def test_other_relative_links_go_to_reddit(self):
        out = sanitize_reddit_html('<a href="/message/compose?to=x">m</a>')
        assert 'href="https://www.reddit.com/message/compose?to=x" target="_blank"' in out

    def test_outside_links_open_in_new_tab(self):
        out = sanitize_reddit_html('<a href="https://example.com/">l</a>')
        assert 'target="_blank"' in out

    def test_unsafe_links_lose_href(self):
        assert sanitize_reddit_html('<a href="javascript:alert(1)">x</a>') == '<a>x</a>'

    def test_bare_reddit_image_link_inlined(self):
        url = "https://preview.redd.it/a.png?width=1&amp;s=2"
        out = sanitize_reddit_html(f'<a href="{url}">{url}</a>')
        assert '<img src="/api/img?url=https%3A%2F%2Fpreview.redd.it%2Fa.png' in out

    def test_captioned_image_link_keeps_caption(self):
        out = sanitize_reddit_html('<a href="https://preview.redd.it/a.png">my cat</a>')
        assert 'md-img-caption">my cat<' in out

    def test_giphy_inlined_and_marked_third_party(self):
        out = sanitize_reddit_html('<a href="https://giphy.com/gifs/abc123">https://giphy.com/gifs/abc123</a>')
        assert 'class="md-ext-media"' in out
        assert 'src="https://media.giphy.com/media/abc123/giphy.gif"' in out

    def test_script_and_style_text_dropped(self):
        assert sanitize_reddit_html('<p>a<script>x()</script><style>p{}</style>b</p>') == '<p>ab</p>'


class TestTemplateHelpers:
    def test_md_unembeds_third_party_media_when_asked(self):
        from core.template_helpers import md
        html = sanitize_reddit_html('<a href="https://giphy.com/gifs/abc123">https://giphy.com/gifs/abc123</a>')
        with app.test_request_context("/", headers={"Cookie": "ns_link_external_media=1"}):
            assert '<img' not in md(html)
        with app.test_request_context("/"):
            assert '<img' in md(html)

    def test_download_url_for_reddit_video(self):
        from core.template_helpers import download_url
        p = {"id": "x", "is_video": True, "video_url": "https://v.redd.it/a/DASH_720.mp4",
             "hls_url": "https://v.redd.it/a/HLSPlaylist.m3u8"}
        assert download_url(p).startswith("/api/download/reddit-video?")

    def test_download_url_skips_unknown_hosts(self):
        from core.template_helpers import download_url
        assert download_url({"id": "x", "preview_img": "https://example.com/a.jpg"}) is None

    def test_is_bot(self):
        from core.helpers import bot_fields
        both, collapse, neither = [{"is_bot": b, "bot_chip": c} for b, c in ((True, True), (True, False), (False, False))]
        assert bot_fields("AutoModerator") == bot_fields("my_bot_2000") == both
        assert bot_fields("RemindMeBot") == bot_fields("UnderwaterRobot") == bot_fields("bot_2000") == collapse
        assert bot_fields("flair-helper", "APP") == bot_fields("ukbot-nicolabot", "APP") == both
        assert bot_fields("Robotics") == bot_fields("flair-helper", "USER") == bot_fields(None) == neither


# ── Pages ─────────────────────────────────────────────────────────────────────

class TestSubredditPage:
    @patch.object(reddit_client.SESSION, "get")
    def test_renders_feed_and_hydration(self, mock_get, client):
        mock_get.side_effect = _reddit({
            r"/r/testsub/hot\.json": _make_listing([_make_post("p1", "First post", "testsub")], after="t3_next"),
            r"/r/testsub/about\.json": {"data": {"title": "Test Sub", "subscribers": 1200,
                                                  "description_html": "&lt;p&gt;Welcome&lt;/p&gt;"}},
            r"/about/rules\.json": {"rules": [{"short_name": "Be nice"}]},
            r"/api/widgets\.json": {"items": {}, "layout": {}},
        })
        resp = client.get("/r/testsub/hot")
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert "window.__INITIAL_DATA__" in html and '"_sub":"testsub"' in html
        ns = _noscript(resp)
        assert "First post" in ns
        assert "Be nice" in ns and "Welcome" in ns
        assert 'href="/r/testsub/hot?after=t3_next"' in ns
        assert "<title>r/testsub — RDVWR</title>" in html

    @patch.object(reddit_client.SESSION, "get")
    def test_header_shows_weekly_counts_ranking_and_banner_setting(self, mock_get, client):
        mock_get.side_effect = _reddit({
            r"/r/weeklysub/hot\.json": _make_listing([_make_post("p1", "First post", "weeklysub")]),
            r"/r/weeklysub/about\.json": {"data": {"title": "Weekly", "subscribers": 1200, "created_utc": 1314508050.0,
                                                    "banner_background_image": "https://styles.redditmedia.com/b.jpg?width=4000&s=x"}},
        })
        extras = {"weekly_visitors": 4500, "weekly_contributions": 300, "ranking": "#1 in History"}
        with patch("routes.subreddit.fetch_gql_extras", return_value=extras):
            ns = _noscript(client.get("/r/weeklysub"))
            assert "</span> visitors" in ns and "</span> contributions" in ns
            assert "#1 in History" in ns and "Created " in ns
            assert "ctx-banner" not in ns   # banners are off by default
            client.set_cookie("ns_show_banners", "1")
            ns = _noscript(client.get("/r/weeklysub"))
        assert '<picture class="ctx-banner"><img src="https://styles.redditmedia.com/b.jpg"' in ns

    @patch.object(reddit_client.SESSION, "get")
    def test_wiki_link_hidden_when_disabled_and_post_author_chips(self, mock_get, client):
        post = {**_make_post("p1", "Rules update", "nowikisub"), "distinguished": "moderator",
                "author_flair_text": "Head mod"}
        mock_get.side_effect = _reddit({
            r"/r/(nowikisub|maybewikisub)/hot\.json": _make_listing([post]),
            r"/r/(nowikisub|maybewikisub)/about\.json": {"data": {"title": "No wiki", "subscribers": 1}},
        })
        extras = {"weekly_visitors": 0, "weekly_contributions": 0, "ranking": "", "has_wiki": False}
        with patch("routes.subreddit.fetch_gql_extras", return_value=extras):
            ns = _noscript(client.get("/r/nowikisub"))
        assert 'href="/r/nowikisub/wiki"' not in ns
        assert '<span class="comment-mod">MOD</span>' in ns and "Head mod" not in ns   # flair is post-view only
        with patch("routes.subreddit.fetch_gql_extras", return_value={**extras, "has_wiki": None}):
            # Unknown (GraphQL didn't say): the link stays. A fresh sub, since fetch_about is cached.
            assert 'href="/r/maybewikisub/wiki"' in _noscript(client.get("/r/maybewikisub"))

    @patch.object(reddit_client.SESSION, "get")
    def test_unknown_subreddit_redirects_to_community_search(self, mock_get, client):
        mock_get.side_effect = _reddit({})
        resp = client.get("/r/nosuchsub")
        assert resp.status_code == 302
        assert resp.headers["Location"] == "/search?q=nosuchsub&stype=communities"

    @patch.object(reddit_client.SESSION, "get")
    def test_quarantined_offers_continue(self, mock_get, client):
        mock_get.side_effect = _reddit({
            r"/hot\.json": MockResponse({"reason": "quarantined", "quarantine_message": "Careful"}, 403),
        })
        ns = _noscript(client.get("/r/qsub/hot"))
        assert "This subreddit is quarantined" in ns
        assert 'href="/r/qsub/hot?quarantine_opt_in=1"' in ns

    @patch.object(reddit_client.SESSION, "get")
    def test_nsfw_hide_pref_filters_posts(self, mock_get, client):
        posts = [{**_make_post("p1", "Safe", "testsub")}, {**_make_post("p2", "Spicy", "testsub"), "over_18": True}]
        mock_get.side_effect = _reddit({r"/hot\.json": _make_listing(posts)})
        client.set_cookie("ns_nsfw_hide", "1")
        ns = _noscript(client.get("/r/testsub/hot"))
        assert "Safe" in ns and "Spicy" not in ns


    @patch.object(reddit_client.SESSION, "get")
    def test_spoiler_and_nsfw_media_veiled(self, mock_get, client):
        img = {"preview": {"images": [{"source": {"url": "https://i.redd.it/a.jpg", "width": 10, "height": 10}}]},
               "post_hint": "image", "url": "https://i.redd.it/a.jpg", "domain": "i.redd.it"}
        posts = [{**_make_post("p1", "Spoiled", "testsub"), **img, "spoiler": True},
                 {**_make_post("p2", "Spicy", "testsub"), **img, "over_18": True}]
        mock_get.side_effect = _reddit({r"/hot\.json": _make_listing(posts)})
        ns = _noscript(client.get("/r/testsub/hot"))
        assert "ns-reveal--spoiler" in ns and "ns-reveal--nsfw" not in ns
        client.set_cookie("ns_nsfw_blur", "1")
        assert "ns-reveal--nsfw" in _noscript(client.get("/r/testsub/hot"))


    @patch.object(reddit_client.SESSION, "get")
    def test_feed_gallery_shows_only_first_image(self, mock_get, client):
        gallery = {"is_gallery": True, "url": "https://www.reddit.com/gallery/p1",
                   "gallery_data": {"items": [{"media_id": "m1"}, {"media_id": "m2"}, {"media_id": "m3"}]},
                   "media_metadata": {m: {"status": "valid", "e": "Image", "m": "image/jpg",
                                          "s": {"u": f"https://preview.redd.it/{m}.jpg", "x": 10, "y": 10}}
                                      for m in ("m1", "m2", "m3")}}
        mock_get.side_effect = _reddit({r"/hot\.json": _make_listing([{**_make_post("p1", "Album", "testsub"), **gallery}])})
        ns = _noscript(client.get("/r/testsub/hot"))
        assert "ns-gallery-preview" in ns and "ns-gallery-item" not in ns
        assert 'href="/r/testsub/comments/p1" title="View all 3 images"' in ns


    @patch.object(reddit_client.SESSION, "get")
    def test_video_offers_hls_then_mp4(self, mock_get, client):
        video = {"is_video": True, "media": {"reddit_video": {
            "fallback_url": "https://v.redd.it/vid1/DASH_720.mp4",
            "hls_url": "https://v.redd.it/vid1/HLSPlaylist.m3u8"}}}
        mock_get.side_effect = _reddit({r"/hot\.json": _make_listing([{**_make_post("p1", "Clip", "testsub"), **video}])})
        ns = _noscript(client.get("/r/testsub/hot"))
        assert ns.index("HLSPlaylist.m3u8") < ns.index("DASH_720.mp4")


class TestPager:
    def _urls(self, path, next_url):
        from core.template_helpers import pager_urls
        with app.test_request_context(path):
            return pager_urls(next_url)

    def test_first_page_has_no_previous(self):
        assert self._urls("/r/pics/hot", "/r/pics/hot?after=t3_a") == (None, "/r/pics/hot?after=t3_a")

    def test_trail_pushes_and_pops(self):
        prev, nxt = self._urls("/r/pics/hot?after=t3_a", "/r/pics/hot?after=t3_b")
        assert prev == "/r/pics/hot" and nxt == "/r/pics/hot?after=t3_b&prev=t3_a"
        prev, nxt = self._urls("/r/pics/hot?after=t3_b&prev=t3_a", "/r/pics/hot?after=t3_c")
        assert prev == "/r/pics/hot?after=t3_a"
        assert nxt == "/r/pics/hot?after=t3_c&prev=t3_a%2Ct3_b"

    def test_keeps_other_params_and_drops_bad_cursors(self):
        prev, _ = self._urls("/search?q=cat&after=t3_b&prev=t3_a,<x>", None)
        assert prev == "/search?q=cat&after=t3_a"

    @patch.object(reddit_client.SESSION, "get")
    def test_feed_renders_prev_and_next_buttons(self, mock_get, client):
        mock_get.side_effect = _reddit({r"/hot\.json": _make_listing([_make_post("p2", "Two", "testsub")], after="t3_next")})
        ns = _noscript(client.get("/r/testsub/hot?after=t3_p1"))
        assert 'class="ns-page-btn" href="/r/testsub/hot" rel="prev"' in ns
        assert 'href="/r/testsub/hot?after=t3_next&amp;prev=t3_p1" rel="next"' in ns


def _gql_comment(cid, body, depth=0):
    from gql.client import _comment
    return _comment({"id": f"t1_{cid}", "authorInfo": {"name": "someone"}, "content": {"markdown": body},
                     "score": 3, "createdAt": "2026-10-22T21:14:12.260000+0000"}, depth)


class TestPostPage:
    @patch.object(reddit_client.SESSION, "get")
    def test_waf_blocked_comments_fall_back_to_archive(self, mock_get, client):
        post = _comments_payload()[0]
        nested = _comment("c1", "Archived top", replies=[_comment("c2", "Archived reply")])
        mock_get.side_effect = _reddit({
            r"/by_id/t3_abc123": {"data": {"children": post["data"]["children"]}},
            r"%2Fcomments/abc123\.json": MockResponse({}, status_code=403, headers={"Content-Type": "text/html"}),
            r"/comments/tree": {"data": [nested]},
        })
        with patch("routes.comments.fetch_gql_comments", side_effect=RuntimeError("gql down")):
            ns = _noscript(client.get("/r/testsub/comments/abc123"))
        assert "Archived top" in ns and "Archived reply" in ns

    @patch.object(reddit_client.SESSION, "get")
    def test_waf_blocked_comments_use_graphql_tree(self, mock_get, client):
        post = _comments_payload()[0]
        mock_get.side_effect = _reddit({
            r"/by_id/t3_abc123": {"data": {"children": post["data"]["children"]}},
            r"%2Fcomments/abc123\.json": MockResponse({}, status_code=403, headers={"Content-Type": "text/html"}),
        })
        roots = [{**_gql_comment("g1", "Graph top"), "replies": [_gql_comment("g2", "Graph reply", depth=1)]},
                 {"kind": "more", "id": "top", "children": ["gql:Y3Vyc29y"], "count": 7, "depth": 0}]
        with patch("routes.comments.fetch_gql_comments", return_value=(roots, {})):
            ns = _noscript(client.get("/r/testsub/comments/abc123"))
        assert "Graph top" in ns and "Graph reply" in ns
        assert "more=gql%3AY3Vyc29y" in ns and "Load 7 more comments" in ns

    @patch.object(reddit_client.SESSION, "get")
    def test_hidden_comment_score_is_not_shown(self, mock_get, client):
        post = _comments_payload()[0]
        mock_get.side_effect = _reddit({r"/by_id/t3_abc123": {"data": {"children": post["data"]["children"]}}})
        shown = {**_gql_comment("g1", "Visible"), "score": 1234}
        hidden = {**_gql_comment("g2", "Hidden"), "score": 4321, "score_hidden": True}
        with patch("routes.comments.fetch_gql_comments", return_value=([shown, hidden], {})):
            ns = _noscript(client.get("/r/testsub/comments/abc123"))
        assert "1.2K" in ns
        assert "4.3K" not in ns
        assert ns.count('class="comment-score"') == 1

    @patch.object(reddit_client.SESSION, "get")
    def test_gql_more_stub_expands_via_cursor(self, mock_get, client):
        post = _comments_payload()[0]
        mock_get.side_effect = _reddit({
            r"/by_id/t3_abc123": {"data": {"children": post["data"]["children"]}},
            r"%2Fcomments/abc123\.json": MockResponse({}, status_code=403, headers={"Content-Type": "text/html"}),
        })
        with patch("routes.comments.fetch_gql_comments",
                   return_value=([_gql_comment("g9", "Expanded", depth=3)], {})) as gql:
            ns = _noscript(client.get("/r/testsub/comments/abc123?more=gql%3AY3Vyc29y"))
        assert any(c.kwargs.get("after") == "cursor" for c in gql.call_args_list)
        assert "Expanded" in ns

    @patch.object(reddit_client.SESSION, "get")
    def test_renders_comments_and_more_link(self, mock_get, client):
        more = {"kind": "more", "data": {"id": "m1", "children": ["c8", "c9"], "count": 2}}
        mock_get.side_effect = _reddit({r"%2Fcomments/abc123\.json": _comments_payload([_comment("c1", "Top comment"), more])})
        resp = client.get("/r/testsub/comments/abc123/post_title/")
        ns = _noscript(resp)
        assert "Top comment" in ns
        assert 'href="/r/testsub/comments/abc123/_/c1"' in ns
        assert "more=c8%2Cc9" in ns and "Load 2 more comments" in ns
        assert "window.__INITIAL_POST__" in resp.get_data(as_text=True)

    @patch.object(reddit_client.SESSION, "get")
    def test_meta_matches_js_post_view(self, mock_get, client):
        payload = _comments_payload()
        post = payload[0]["data"]["children"][0]["data"]
        post.update(edited=1700000000, all_awardings=[
            {"name": "Gold", "count": 2, "icon_url": "https://i.redd.it/x.png", "resized_icons": []}])
        mock_get.side_effect = _reddit({r"%2Fcomments/abc123\.json": payload})
        ns = _noscript(client.get("/r/testsub/comments/abc123"))
        meta = re.search(r'<div class="pv-meta[^"]*">.*?</div>', ns, re.S).group(0)
        # plain time span (inherits .pv-meta sizing, like postview.js), edited age shown
        assert 'class="meta-item" title' not in meta and "*edited " in meta
        client.set_cookie("ns_layout", "minimal")
        ns = _noscript(client.get("/r/testsub/comments/abc123"))
        assert '<span class="awards" title="Gold">&#127941;2</span>' in ns

    @pytest.mark.parametrize('comment_id', ['c8', '19soozx3kw49u'])
    @patch.object(reddit_client.SESSION, "get")
    def test_more_page_shows_loaded_comments(self, mock_get, client, comment_id):
        mock_get.side_effect = _reddit({
            r"%2Fcomments/abc123\.json": _comments_payload([_comment("c1", "Top comment")]),
        })
        def gql(post_id, sort, comment_id=None, **kw):
            if comment_id != target_id:
                raise RuntimeError("gql down")
            return [{"id": target_id, "author": "x", "body": "Loaded later", "replies": []}], {}
        target_id = comment_id
        with patch("routes.comments.fetch_gql_comments", side_effect=gql):
            ns = _noscript(client.get(f"/r/testsub/comments/abc123?more={comment_id},c9&sort=top"))
        assert "Loaded later" in ns and "Top comment" not in ns
        assert "View full thread" in ns

    @pytest.mark.parametrize('comment_id', ['c2', '19soozx3kw49u'])
    @patch.object(reddit_client.SESSION, "get")
    def test_comment_permalink_shows_thread_with_context_link(self, mock_get, client, comment_id):
        tree = [_comment("c1", "Parent", replies=[_comment(comment_id, "Target reply")])]
        mock_get.side_effect = _reddit({r"%2Fcomments/abc123\.json": _comments_payload(tree)})
        # Follow the timestamp permalink emitted by the comment section itself.
        from bs4 import BeautifulSoup
        page = BeautifulSoup(_noscript(client.get('/r/testsub/comments/abc123')), 'html.parser')
        permalink = page.select('.comment-time')[1]['href']
        assert permalink == f'/r/testsub/comments/abc123/_/{comment_id}'
        response = client.get(permalink)
        assert response.status_code == 200
        ns = _noscript(response)
        assert "Target reply" in ns and "Parent" not in ns
        assert f"{permalink}?sort=confidence&amp;context=1" in ns
        assert mock_get.call_args.kwargs['params']['comment'] == comment_id

    @pytest.mark.parametrize('referer,expected', [
        (None, '/r/testsub'),
        ('http://localhost/r/pics/top?t=week', '/r/pics/top?t=week'),
        ('http://localhost/user/someone', '/user/someone'),
        ('https://evil.example/r/pics', '/r/testsub'),               # other site
        ('http://localhost/r/TestSub/comments/abc123?sort=new', '/r/testsub'),  # this post
        ('http://localhost/settings?next=%2F', '/r/testsub'),
    ])
    @patch.object(reddit_client.SESSION, "get")
    def test_back_link(self, mock_get, client, referer, expected):
        mock_get.side_effect = _reddit({r"%2Fcomments/abc123\.json": _comments_payload()})
        headers = {'Referer': referer} if referer else {}
        ns = _noscript(client.get("/r/testsub/comments/abc123", headers=headers))
        from html import escape
        assert f'<a class="ns-pv-back" href="{escape(expected)}">' in ns

    @patch.object(reddit_client.SESSION, "get")
    def test_missing_post(self, mock_get, client):
        mock_get.side_effect = _reddit({})
        assert "Post not found" in _noscript(client.get("/r/testsub/comments/zzz999"))

    def test_invalid_ids_404(self, client):
        assert client.get("/r/testsub/comments/not-an-id!").status_code == 404
        for cid in ['not-an-id!', 'a' * 14]:
            assert client.get(f'/r/testsub/comments/abc123/_/{cid}').status_code == 404


class TestProfilePage:
    @patch.object(reddit_client.SESSION, "get")
    def test_overview_hydrates(self, mock_get, client):
        mock_get.side_effect = _reddit({
            r"/user/someone/overview\.json": _make_listing([_make_post("p1", "My post", "testsub")]),
            r"/user/someone/about\.json": {"data": {"name": "someone", "link_karma": 5}},
        })
        resp = client.get("/user/someone")
        assert "window.__INITIAL_PROFILE__" in resp.get_data(as_text=True)
        assert "My post" in _noscript(resp)

    @patch.object(reddit_client.SESSION, "get")
    def test_comments_tab_not_hydrated(self, mock_get, client):
        mock_get.side_effect = _reddit({
            r"/user/someone/comments\.json": {"data": {"children": [{"kind": "t1", "data": {
                "id": "c1", "body": "A comment", "subreddit": "testsub", "link_id": "t3_abc123",
                "link_title": "Thread"}}], "after": None}},
        })
        resp = client.get("/user/someone?tab=comments&sort=top&t=week")
        assert "__INITIAL_PROFILE__" not in resp.get_data(as_text=True)
        ns = _noscript(resp)
        assert "A comment" in ns
        assert 'href="/r/testsub/comments/abc123/_/c1"' in ns
        assert mock_get.call_args_list[0][1]["params"]["t"] == "week"

    @patch.object(reddit_client.SESSION, "get")
    def test_missing_user_offers_archive(self, mock_get, client):
        mock_get.side_effect = _reddit({})
        ns = _noscript(client.get("/user/ghost"))
        assert "User not found or profile is private" in ns
        assert 'href="/user/ghost?archive=1"' in ns


class TestSearchPage:
    @pytest.mark.parametrize("q,target", [
        ("r/pics", "/r/pics"), ("u/spez", "/user/spez"), ("u/spez/m/news", "/user/spez/m/news")])
    def test_header_search_shortcuts(self, client, q, target):
        resp = client.get(f"/search?q={q}")
        assert resp.status_code == 302 and resp.headers["Location"] == target

    @patch.object(reddit_client.SESSION, "get")
    def test_scoped_search(self, mock_get, client):
        mock_get.side_effect = _reddit({r"/r/pics/search\.json": _make_listing([_make_post("p1", "Cat pic", "pics")])})
        ns = _noscript(client.get("/search?q=cats&sub=pics&sort=top&t=week"))
        assert "Cat pic" in ns
        assert "search-type-bar" not in ns          # scoped searches are posts-only
        assert 'href="/search?q=cats&amp;sort=top&amp;t=week&amp;scope=pics"' in ns   # untick scope
        assert mock_get.call_args[1]["params"]["restrict_sr"] == 1

    def test_empty_query(self, client):
        assert "Enter a search term" in _noscript(client.get("/search"))


class TestOtherPages:
    @patch.object(reddit_client.SESSION, "get")
    def test_live_thread(self, mock_get, client):
        mock_get.side_effect = _reddit({
            r"/live/abc/about\.json": {"data": {"title": "Big event", "state": "live"}},
            r"/live/abc\.json": {"data": {"children": [{"kind": "LiveUpdate", "data": {
                "id": "u1", "author": "reporter", "body_html": "&lt;p&gt;Update one&lt;/p&gt;"}}], "after": "LiveUpdate_x"}},
        })
        ns = _noscript(client.get("/live/abc"))
        assert "Big event" in ns and "Update one" in ns
        assert 'href="/live/abc?after=LiveUpdate_x"' in ns

    @patch.object(reddit_client.SESSION, "head")
    def test_share_link_redirects_to_local_post(self, mock_head, client):
        mock_head.return_value = MockResponse(status_code=301, headers={
            "Location": "https://www.reddit.com/r/pics/comments/abc123/title/?share_id=x"})
        resp = client.get("/r/pics/s/AbC123")
        assert resp.status_code == 302
        assert resp.headers["Location"] == "/r/pics/comments/abc123/title/"

    def test_js_only_pages(self, client):
        assert "needs JavaScript" in _noscript(client.get("/saved"))

    def test_unknown_path_is_html_404(self, client):
        resp = client.get("/no/such/page")
        assert resp.status_code == 404
        assert "Page not found" in _noscript(resp)

    def test_unknown_api_path_is_json_404(self, client):
        resp = client.get("/api/no-such-endpoint")
        assert resp.status_code == 404 and resp.is_json


class TestJsonPassthrough:
    @patch.object(reddit_client.SESSION, "get")
    def test_long_comment_permalink_is_proxied(self, mock_get, client):
        upstream = MockResponse({"kind": "Listing"})
        upstream.content = b'{"kind": "Listing"}'
        mock_get.return_value = upstream
        path = '/r/europe/comments/1xwzrn2/_/19soozx3kw49u.json'
        response = client.get(path)
        assert response.status_code == 200
        assert mock_get.call_args.args[0].endswith(path)

    @patch.object(reddit_client.SESSION, "get")
    def test_allowed_path_is_proxied(self, mock_get, client):
        upstream = MockResponse({"kind": "Listing"})
        upstream.content = b'{"kind": "Listing"}'
        mock_get.return_value = upstream
        resp = client.get("/user/spez/about.json")
        assert resp.status_code == 200 and resp.get_json() == {"kind": "Listing"}

    def test_disallowed_path_404s(self, client):
        assert client.get("/api/v1/me.json").status_code in (403, 404)
        assert client.get("/r/pics/api/morechildren.json").status_code == 404

    def test_static_json_untouched(self, client):
        assert client.get("/static/manifest.json").status_code == 200


# ── Browsers known to run JS (template_helpers.JS_COOKIE) ─────────────────────

def test_js_cookie_leaves_out_the_noscript_copy():
    c = app.test_client()
    full = c.get('/this/does/not/exist').get_data(as_text=True)
    assert 'class="ns-root' in full and 'http-equiv="refresh"' not in full
    c.set_cookie('rdvwr_js', '1')
    slim = c.get('/this/does/not/exist?a=1').get_data(as_text=True)
    assert 'class="ns-root' not in slim
    assert '<noscript><meta http-equiv="refresh" content="0;url=/nojs?next=%2Fthis%2Fdoes%2Fnot%2Fexist%3Fa%3D1">' in slim
    assert 'href="/nojs?next=%2Fthis%2Fdoes%2Fnot%2Fexist%3Fa%3D1"' in slim
    assert 'id="app-shell"' in slim


def test_nojs_clears_the_cookie_and_goes_back():
    c = app.test_client()
    r = c.get('/nojs?next=/r/pics%3Fsort%3Dnew')
    assert r.status_code == 302 and r.headers['Location'] == '/r/pics?sort=new'
    assert any(h.startswith('rdvwr_js=;') for h in r.headers.getlist('Set-Cookie'))
    assert c.get('/nojs?next=//evil.example').headers['Location'] == '/'
