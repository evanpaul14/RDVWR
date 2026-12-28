"""Integration tests for the Flask routes (app.py + routes/).

All external HTTP calls (SESSION.get / SESSION.head) are mocked so no network
traffic is made during the test run.
"""

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import json
import pytest
from unittest.mock import patch, MagicMock

from core import helpers, cache, config
from reddit import client as reddit_client
from app import app
from routes import media as media_routes, embeds as embeds_routes, comments as comments_routes, users as users_routes, subreddit as subreddit_routes


# ── Mock helpers ──────────────────────────────────────────────────────────────

class MockResponse:
    def __init__(self, data=None, status_code=200, headers=None, raw_bytes=b""):
        self._data = data
        self.status_code = status_code
        self.headers = headers or {"Content-Type": "application/json"}
        self.ok = status_code < 400
        self._raw = raw_bytes
        self.url = "https://mocked.example.com/"
        self.text = ""

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            from curl_cffi.requests.exceptions import HTTPError
            raise HTTPError(f'HTTP {self.status_code}', response=self)

    def iter_content(self, chunk_size=None):
        yield self._raw

    def close(self):
        pass


def _make_listing(posts=None, after=None):
    """Build a Reddit listing envelope."""
    children = []
    for p in (posts or []):
        children.append({"kind": "t3", "data": p})
    return {"data": {"children": children, "after": after}}


def _make_post(post_id="abc123", title="Test", subreddit="testsubreddit"):
    return {"id": post_id, "title": title, "subreddit": subreddit}


def _session_get(data=None, status_code=200, **kw):
    return MockResponse(data=data, status_code=status_code, **kw)


@pytest.fixture(autouse=True)
def no_oauth(monkeypatch):
    """Force reddit_get to use SESSION (not cffi) so SESSION.get mocks work."""
    monkeypatch.setattr(reddit_client, "REDDIT_OAUTH", False)
    cache._view_cache.clear()
    cache._fetch_cache.clear()


@pytest.fixture(autouse=True)
def no_gql(monkeypatch):
    """Comments try GraphQL first; fail it by default so tests don't hit the network."""
    def boom(*a, **kw):
        raise RuntimeError("GraphQL comment fetch failed")
    monkeypatch.setattr(comments_routes, "fetch_gql_comments", boom)


@pytest.fixture(autouse=True)
def no_gql_wiki(monkeypatch):
    """Wiki pages try GraphQL first; fail it by default so tests don't hit the network."""
    def boom(*a, **kw):
        raise RuntimeError("GraphQL SubredditWiki failed")
    monkeypatch.setattr(subreddit_routes, "fetch_gql_wiki", boom)


@pytest.fixture(autouse=True)
def no_gql_user(monkeypatch):
    """User about tries GraphQL first; fail it by default so tests don't hit the network."""
    def boom(*a, **kw):
        raise RuntimeError("GraphQL user fetch failed")
    monkeypatch.setattr(users_routes, "fetch_gql_user_about", boom)


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        # Requests below exercise route behavior, not the same-site gate in
        # app.py's _gate_api — mark them as same-origin so that gate passes.
        c.environ_base = {"HTTP_SEC_FETCH_SITE": "same-origin"}
        yield c


class TestApiSameSiteGate:
    """The `client` fixture sets Sec-Fetch-Site: same-origin by default so the other
    ~200 tests can exercise route behavior without tripping this gate. These tests
    exercise helpers.is_same_site_request directly (no live route/network involved)
    plus a couple of end-to-end checks of app.py's _gate_api wiring."""

    def test_no_headers_rejected(self):
        with app.test_request_context("/api/home"):
            assert helpers.is_same_site_request() is False

    def test_sec_fetch_site_same_origin_allowed(self):
        with app.test_request_context("/api/home", headers={"Sec-Fetch-Site": "same-origin"}):
            assert helpers.is_same_site_request() is True

    def test_sec_fetch_site_same_site_allowed(self):
        with app.test_request_context("/api/home", headers={"Sec-Fetch-Site": "same-site"}):
            assert helpers.is_same_site_request() is True

    def test_sec_fetch_site_cross_site_rejected(self):
        with app.test_request_context("/api/home", headers={"Sec-Fetch-Site": "cross-site"}):
            assert helpers.is_same_site_request() is False

    def test_origin_match_allowed(self):
        with app.test_request_context("/api/home", headers={"Origin": "http://localhost"}):
            assert helpers.is_same_site_request() is True

    def test_origin_mismatch_rejected(self):
        with app.test_request_context("/api/home", headers={"Origin": "https://evil.example.com"}):
            assert helpers.is_same_site_request() is False

    def test_referer_match_allowed_when_no_origin(self):
        with app.test_request_context("/api/home", headers={"Referer": "http://localhost/r/python"}):
            assert helpers.is_same_site_request() is True

    def test_referer_mismatch_rejected(self):
        with app.test_request_context("/api/home", headers={"Referer": "https://evil.example.com/"}):
            assert helpers.is_same_site_request() is False

    def test_sec_fetch_site_takes_priority_over_mismatched_origin(self):
        # A browser sending both is not the normal case (Sec-Fetch-Site itself would
        # be cross-site if Origin were an attacker's), but Sec-Fetch-Site is checked
        # first and is the more trustworthy signal when both are present.
        with app.test_request_context("/api/home", headers={
            "Sec-Fetch-Site": "same-origin", "Origin": "https://evil.example.com",
        }):
            assert helpers.is_same_site_request() is True

    def test_end_to_end_rejects_bare_curl_style_request(self):
        with app.test_client() as c:
            resp = c.get("/api/home")
        assert resp.status_code == 403

    def test_end_to_end_non_api_path_unaffected(self):
        with app.test_client() as c:
            resp = c.get("/")
        assert resp.status_code == 200


# ── SPA catch-all ─────────────────────────────────────────────────────────────

class TestSPARoutes:
    def test_root(self, client):
        resp = client.get("/")
        assert resp.status_code == 200

    def test_subreddit_path(self, client):
        resp = client.get("/r/python")
        assert resp.status_code == 200

    def test_post_path(self, client):
        resp = client.get("/r/python/comments/abc123/title/")
        assert resp.status_code == 200

    def test_user_path(self, client):
        resp = client.get("/user/someguy")
        assert resp.status_code == 200

    def test_search_path(self, client):
        resp = client.get("/search")
        assert resp.status_code == 200

    def test_spa_no_cache(self, client):
        resp = client.get("/")
        assert "no-store" in resp.headers.get("Cache-Control", "")


# ── /api/r/<sub> (feed) ───────────────────────────────────────────────────────

class TestSubredditFeed:
    @patch.object(reddit_client.SESSION, "get")
    def test_happy_path(self, mock_get, client):
        mock_get.return_value = _session_get(_make_listing([_make_post()]))
        resp = client.get("/api/r/python")
        assert resp.status_code == 200
        data = resp.get_json()
        assert "posts" in data
        assert len(data["posts"]) == 1

    @patch.object(reddit_client.SESSION, "get")
    def test_combined_feed_plus_is_percent_encoded(self, mock_get, client):
        mock_get.return_value = _session_get(_make_listing([_make_post()]))
        resp = client.get("/api/r/pics+aww?sort=hot")
        assert resp.status_code == 200
        assert mock_get.call_args.args[0] == "https://www.reddit.com/r/pics%2Baww/hot.json"

    @patch.object(reddit_client.SESSION, "get")
    def test_404_from_reddit(self, mock_get, client):
        mock_get.return_value = _session_get(status_code=404)
        resp = client.get("/api/r/nonexistent_sub_xyz")
        assert resp.status_code == 404

    @patch.object(reddit_client.SESSION, "get")
    def test_403_private_subreddit(self, mock_get, client):
        mock_get.return_value = _session_get(status_code=403)
        resp = client.get("/api/r/private_sub")
        assert resp.status_code == 403

    @patch.object(reddit_client.SESSION, "get")
    def test_waf_403_is_not_reported_as_private(self, mock_get, client):
        mock_get.return_value = _session_get(status_code=403, headers={"Content-Type": "text/html"})
        resp = client.get("/api/r/pics")
        assert resp.status_code == 403
        assert resp.get_json()["error"] == "Reddit returned 403"

    @patch.object(reddit_client.SESSION, "get")
    def test_after_param_forwarded(self, mock_get, client):
        mock_get.return_value = _session_get(_make_listing([], after="t3_next"))
        resp = client.get("/api/r/python?after=t3_abc")
        assert resp.status_code == 200
        call_kwargs = mock_get.call_args
        assert "after" in str(call_kwargs)

    @patch.object(reddit_client.SESSION, "get")
    def test_timeout_returns_504(self, mock_get, client):
        from curl_cffi.requests.exceptions import Timeout
        mock_get.side_effect = Timeout('timed out')
        resp = client.get("/api/r/python")
        assert resp.status_code == 504


# ── /api/r/<sub>/about ────────────────────────────────────────────────────────

class TestSubredditAbout:
    @patch.object(reddit_client.SESSION, "get")
    def test_happy_path(self, mock_get, client):
        mock_get.return_value = _session_get({
            "data": {
                "title": "Python",
                "public_description": "desc",
                "description": "sidebar",
                "subscribers": 1000000,
                "active_user_count": 5000,
                "icon_img": "",
                "community_icon": "",
            }
        })
        resp = client.get("/api/r/python/about")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["title"] == "Python"
        assert data["subscribers"] == 1000000

    @patch.object(reddit_client.SESSION, "get")
    def test_error_from_reddit(self, mock_get, client):
        mock_get.return_value = _session_get(status_code=404)
        resp = client.get("/api/r/gone/about")
        assert resp.status_code == 404


# ── /api/r/<sub>/rules ────────────────────────────────────────────────────────

class TestSubredditRules:
    @patch.object(reddit_client.SESSION, "get")
    def test_happy_path(self, mock_get, client):
        mock_get.return_value = _session_get({
            "rules": [{"short_name": "Rule 1", "description": "Be nice"}]
        })
        resp = client.get("/api/r/python/rules")
        assert resp.status_code == 200
        assert len(resp.get_json()["rules"]) == 1

    @patch.object(reddit_client.SESSION, "get")
    def test_error_returns_empty_rules(self, mock_get, client):
        mock_get.return_value = _session_get(status_code=500)
        resp = client.get("/api/r/python/rules")
        assert resp.status_code == 200
        assert resp.get_json()["rules"] == []


# ── /api/r/<sub>/comments/<id> ────────────────────────────────────────────────

class TestComments:
    def _comments_response(self, post_extra=None):
        post = {**_make_post(), "permalink": "/r/testsubreddit/comments/abc123/title/"}
        if post_extra:
            post.update(post_extra)
        return [
            {"data": {"children": [{"kind": "t3", "data": post}]}},
            {"data": {"children": []}},
        ]

    @patch.object(reddit_client.SESSION, "get")
    def test_happy_path(self, mock_get, client):
        mock_get.return_value = _session_get(self._comments_response())
        resp = client.get("/api/r/testsubreddit/comments/abc123")
        assert resp.status_code == 200
        data = resp.get_json()
        assert "post" in data
        assert "comments" in data

    @patch.object(reddit_client.SESSION, "get")
    def test_invalid_sort_defaults_to_confidence(self, mock_get, client):
        mock_get.return_value = _session_get(self._comments_response())
        resp = client.get("/api/r/testsubreddit/comments/abc123?sort=bogus")
        assert resp.status_code == 200
        # sort param defaults — check 'confidence' was used in the params dict
        params_used = mock_get.call_args[1].get("params", {})
        assert params_used.get("sort") == "confidence"

    @patch.object(reddit_client.SESSION, "get")
    def test_valid_sort_passed_through(self, mock_get, client):
        mock_get.return_value = _session_get(self._comments_response())
        client.get("/api/r/testsubreddit/comments/abc123?sort=top")
        params_used = mock_get.call_args[1].get("params", {})
        assert params_used.get("sort") == "top"

    @patch.object(reddit_client.SESSION, "get")
    def test_error_from_reddit(self, mock_get, client):
        mock_get.return_value = _session_get(status_code=404)
        resp = client.get("/api/r/testsubreddit/comments/abc123")
        assert resp.status_code == 404

    @patch.object(reddit_client.SESSION, "get")
    def test_graphql_is_tried_first(self, mock_get, client, monkeypatch):
        post = {**_make_post(), "permalink": "/r/testsubreddit/comments/abc123/title/"}
        mock_get.return_value = _session_get({"data": {"children": [{"kind": "t3", "data": post}]}})
        monkeypatch.setattr(comments_routes, "fetch_gql_comments",
                            lambda *a, **kw: ([{"id": "c1", "replies": []}], {}))
        resp = client.get("/api/r/testsubreddit/comments/abc123")
        assert resp.status_code == 200
        assert [c["id"] for c in resp.get_json()["comments"]] == ["c1"]
        assert "comments_error" not in resp.get_json()
        urls = [c[0][0] for c in mock_get.call_args_list]
        assert urls == ["https://www.reddit.com/by_id/t3_abc123.json"]

    @patch.object(reddit_client.SESSION, "get")
    def test_empty_tree_for_counted_comments_reports_error(self, mock_get, client, monkeypatch):
        post = {**_make_post(), "num_comments": 5, "permalink": "/r/testsubreddit/comments/abc123/title/"}
        listing = [{"data": {"children": [{"kind": "t3", "data": post}]}}, {"data": {"children": []}}]
        mock_get.side_effect = lambda url, *a, **kw: _session_get(
            listing if "%2Fcomments" in url else
            {"data": []} if "arctic" in url or "/comments/tree" in url else
            {"data": {"children": [{"kind": "t3", "data": post}]}})
        monkeypatch.setattr(comments_routes, "fetch_gql_comments", lambda *a, **kw: ([], {}))
        resp = client.get("/api/r/testsubreddit/comments/abc123")
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["comments"] == []
        assert "counts 5" in body["comments_error"]
        assert "no-store" in resp.headers["Cache-Control"]

    @patch.object(reddit_client.SESSION, "get")
    def test_graphql_failure_falls_back_to_comment_endpoint(self, mock_get, client):
        mock_get.return_value = _session_get(self._comments_response())
        resp = client.get("/api/r/testsubreddit/comments/abc123")
        assert resp.status_code == 200
        assert any("%2Fcomments/abc123.json" in c[0][0] for c in mock_get.call_args_list)


# ── /api/r/<sub>/morechildren/<id> ───────────────────────────────────────────

class TestMoreChildren:
    @patch.object(reddit_client.SESSION, "get")
    def test_no_children_param_returns_empty(self, mock_get, client):
        resp = client.get("/api/r/testsubreddit/morechildren/abc123")
        assert resp.status_code == 200
        assert resp.get_json()["comments"] == []
        mock_get.assert_not_called()

    @staticmethod
    def _focused(post_id, sort, comment_id=None, **kw):
        """fetch_gql_comments focused on one comment: that comment with a reply."""
        reply = {"id": f"{comment_id}r", "author": "v", "body": "reply", "replies": []}
        return [{"id": comment_id, "author": "u", "body": "hi", "replies": [reply]}], {"u": "t2_u"}

    @pytest.mark.parametrize('comment_id', ['c1', '19soozx3kw49u'])
    @patch.object(reddit_client.SESSION, "get")
    def test_loads_each_comment_via_graphql_not_rest(self, mock_get, client, monkeypatch, comment_id):
        monkeypatch.setattr(comments_routes, "fetch_gql_comments", self._focused)
        resp = client.get(f"/api/r/testsubreddit/morechildren/abc123?children={comment_id},c2")
        assert resp.status_code == 200
        comments = resp.get_json()["comments"]
        assert [c["id"] for c in comments] == [comment_id, "c2"]
        assert comments[0]["replies"][0]["id"] == comment_id + 'r'
        # never /api/morechildren or a comment permalink: both are WAF-blocked
        mock_get.assert_not_called()

    @patch.object(reddit_client.SESSION, "get")
    def test_batches_and_returns_the_rest_as_a_stub(self, mock_get, client, monkeypatch):
        monkeypatch.setattr(comments_routes, "fetch_gql_comments", self._focused)
        ids = ",".join(f"c{i}" for i in range(25))
        resp = client.get(f"/api/r/testsubreddit/morechildren/abc124?children={ids}")
        assert resp.status_code == 200
        comments = resp.get_json()["comments"]
        n = comments_routes.MORECHILDREN_BATCH
        assert [c["id"] for c in comments[:n]] == [f"c{i}" for i in range(n)]
        assert comments[n]["kind"] == "more"
        assert comments[n]["children"] == [f"c{i}" for i in range(n, 25)]

    def test_archive_fills_in_when_graphql_fails(self, client, monkeypatch):
        tree = [{"kind": "t1", "data": {"id": "p1", "author": "a", "body": "parent", "replies": {
            "kind": "Listing", "data": {"children": [
                {"kind": "t1", "data": {"id": "c9", "author": "b", "body": "archived", "replies": ""}}]}}}}]
        monkeypatch.setattr(comments_routes, "fetch_archived_comment_tree", lambda post_id, *a, **kw: tree)
        resp = client.get("/api/r/testsubreddit/morechildren/abc125?children=c9")
        assert resp.status_code == 200
        assert [c["id"] for c in resp.get_json()["comments"]] == ["c9"]

    def test_fails_when_nothing_can_load_them(self, client, monkeypatch):
        def down(*a, **kw):
            raise RuntimeError("archive down")
        monkeypatch.setattr(comments_routes, "fetch_archived_comment_tree", down)
        resp = client.get("/api/r/testsubreddit/morechildren/abc126?children=c1")
        assert resp.status_code == 502


# ── /api/search ───────────────────────────────────────────────────────────────

class TestSearch:
    @patch.object(reddit_client.SESSION, "get")
    def test_missing_query_returns_400(self, mock_get, client):
        resp = client.get("/api/search")
        assert resp.status_code == 400

    @patch.object(reddit_client.SESSION, "get")
    def test_happy_path(self, mock_get, client):
        mock_get.return_value = _session_get(_make_listing([_make_post()]))
        resp = client.get("/api/search?q=python")
        assert resp.status_code == 200
        assert "posts" in resp.get_json()

    @patch.object(reddit_client.SESSION, "get")
    def test_invalid_sort_defaults_to_relevance(self, mock_get, client):
        mock_get.return_value = _session_get(_make_listing([]))
        client.get("/api/search?q=test&sort=bogus")
        params_used = mock_get.call_args[1].get("params", {})
        assert params_used.get("sort") == "relevance"

    @patch.object(reddit_client.SESSION, "get")
    def test_sub_restricts_search(self, mock_get, client):
        mock_get.return_value = _session_get(_make_listing([]))
        client.get("/api/search?q=test&sub=python")
        url_called = mock_get.call_args[0][0]
        assert "/r/python/" in url_called

    @patch.object(reddit_client.SESSION, "get")
    def test_timeout_returns_504(self, mock_get, client):
        from curl_cffi.requests.exceptions import Timeout
        mock_get.side_effect = Timeout('timed out')
        resp = client.get("/api/search?q=test")
        assert resp.status_code == 504


# ── /api/search/communities ───────────────────────────────────────────────────

class TestSearchCommunities:
    def test_empty_query_returns_empty(self, client):
        resp = client.get("/api/search/communities")
        assert resp.status_code == 200
        assert resp.get_json()["communities"] == []

    @patch.object(reddit_client.SESSION, "get")
    def test_happy_path(self, mock_get, client):
        mock_get.return_value = _session_get({"data": {"children": [
            {"kind": "t5", "data": {
                "display_name": "python", "title": "Python",
                "public_description": "A subreddit", "subscribers": 500000,
                "over_18": False, "icon_img": "", "community_icon": "",
            }}
        ], "after": None}})
        resp = client.get("/api/search/communities?q=python")
        data = resp.get_json()
        assert len(data["communities"]) == 1
        assert data["communities"][0]["name"] == "python"
        url = mock_get.call_args[0][0]
        assert url.endswith("/subreddits/search.json")
        assert mock_get.call_args.kwargs["params"]["include_over_18"] == "on"


# ── /api/search/users ────────────────────────────────────────────────────────

class TestSearchUsers:
    def test_empty_query_returns_empty(self, client):
        resp = client.get("/api/search/users")
        assert resp.status_code == 200
        assert resp.get_json()["users"] == []

    @patch.object(reddit_client.SESSION, "get")
    def test_happy_path(self, mock_get, client):
        mock_get.return_value = _session_get({"data": {"children": [
            {"kind": "t2", "data": {
                "name": "testuser", "icon_img": "", "snoovatar_img": "",
                "link_karma": 100, "comment_karma": 200, "created_utc": 0,
            }}
        ], "after": None}})
        resp = client.get("/api/search/users?q=testuser")
        data = resp.get_json()
        assert data["users"][0]["name"] == "testuser"


# ── /api/subreddit-search ─────────────────────────────────────────────────────

def _autocomplete_listing(names):
    return {"data": {"children": [
        {"kind": "t5", "data": {"display_name": n, "icon_img": "", "subscribers": 100, "over18": False}}
        for n in names
    ]}}


class TestSubredditSearch:
    def test_short_query_returns_empty(self, client):
        resp = client.get("/api/subreddit-search?q=p")
        assert resp.status_code == 200
        assert resp.get_json()["subs"] == []

    @patch.object(reddit_client.SESSION, "get")
    def test_happy_path(self, mock_get, client):
        mock_get.return_value = _session_get(_autocomplete_listing(["python", "pythonista"]))
        resp = client.get("/api/subreddit-search?q=py")
        names = [s["name"] for s in resp.get_json()["subs"]]
        assert names == ["python", "pythonista"]

    @patch.object(reddit_client.SESSION, "get")
    def test_capped_at_eight(self, mock_get, client):
        mock_get.return_value = _session_get(_autocomplete_listing([f"sub{i}" for i in range(20)]))
        resp = client.get("/api/subreddit-search?q=sub")
        assert len(resp.get_json()["subs"]) <= 8


# ── /api/user/<username>/about ───────────────────────────────────────────────

class TestUserAbout:
    @patch.object(reddit_client.SESSION, "get")
    def test_happy_path(self, mock_get, client):
        mock_get.return_value = _session_get({"data": {
            "name": "testuser", "icon_img": "", "snoovatar_img": "",
            "link_karma": 1000, "comment_karma": 5000,
            "created_utc": 1600000000, "is_gold": False,
        }})
        resp = client.get("/api/user/testuser/about")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["name"] == "testuser"
        assert "karma_post" in data

    @patch.object(reddit_client.SESSION, "get")
    def test_404(self, mock_get, client):
        mock_get.return_value = _session_get(status_code=404)
        resp = client.get("/api/user/doesnotexist_xyzabc/about")
        assert resp.status_code == 404

    @patch.object(reddit_client.SESSION, "get")
    def test_logged_in_rest_is_tried_first_and_graphql_left_alone(self, mock_get, client, monkeypatch, rest_first):
        mock_get.return_value = _session_get({"data": {"name": "restuser", "link_karma": 1, "comment_karma": 2}})
        gql = MagicMock(side_effect=AssertionError("GraphQL must not run when REST answers"))
        monkeypatch.setattr(users_routes, "fetch_gql_user_about", gql)
        assert client.get("/api/user/restuser/about").get_json()["name"] == "restuser"
        gql.assert_not_called()

    @patch.object(reddit_client.SESSION, "get")
    def test_waf_block_falls_back_to_graphql(self, mock_get, client, monkeypatch):
        about = {"name": "gqluser", "karma_total": 7}
        mock_get.return_value = _session_get(status_code=403, headers={"Content-Type": "text/html"})
        monkeypatch.setattr(users_routes, "fetch_gql_user_about", lambda *a, **kw: about)
        assert client.get("/api/user/gqluser/about").get_json() == about

    @patch.object(reddit_client.SESSION, "get")
    def test_waf_block_with_graphql_failing_reports_the_block(self, mock_get, client, monkeypatch, rest_first):
        mock_get.return_value = _session_get(status_code=403, headers={"Content-Type": "text/html"})
        monkeypatch.setattr(users_routes, "fetch_gql_user_about", lambda *a, **kw: None)
        assert client.get("/api/user/gqluser2/about").status_code == 403

    @patch.object(reddit_client.SESSION, "get")
    def test_anonymous_graphql_answers_first(self, mock_get, client, monkeypatch):
        about = {"name": "gqlfirst", "karma_total": 3}
        monkeypatch.setattr(users_routes, "fetch_gql_user_about", lambda *a, **kw: about)
        assert client.get("/api/user/gqlfirst/about").get_json() == about
        mock_get.assert_not_called()

    @patch.object(reddit_client.SESSION, "get")
    def test_anonymous_missing_user_with_rest_blocked_is_404(self, mock_get, client, monkeypatch):
        mock_get.return_value = _session_get(status_code=403, headers={"Content-Type": "text/html"})
        monkeypatch.setattr(users_routes, "fetch_gql_user_about", lambda *a, **kw: None)
        assert client.get("/api/user/gqlnobody/about").status_code == 404

    @patch.object(reddit_client.SESSION, "get")
    def test_missing_user_does_not_ask_graphql(self, mock_get, client, monkeypatch, rest_first):
        mock_get.return_value = _session_get(status_code=404)
        gql = MagicMock(side_effect=AssertionError("a 404 is not a block"))
        monkeypatch.setattr(users_routes, "fetch_gql_user_about", gql)
        assert client.get("/api/user/nobody_zzq/about").status_code == 404
        gql.assert_not_called()

    def test_graphql_profile_mapping(self):
        from gql import client as gql_client
        node = {"name": "spez", "isGilded": True, "isEmployee": True, "snoovatarIcon": None,
                "karma": {"fromPosts": 184704, "fromComments": 756554.0, "total": 941258.0},
                "profile": {"createdAt": "2005-06-06T04:00:00.000000+0000", "publicDescriptionText": "Reddit CEO",
                            "styles": {"icon": "https://styles.redditmedia.com/a.png",
                                       "legacyIcon": {"url": "https://styles.redditmedia.com/b.png"}}}}
        resp = MagicMock(status_code=200)
        resp.json.return_value = {"data": {"redditorInfoByName": node}}
        with patch.object(gql_client, "_post", return_value=resp):
            about = gql_client.fetch_gql_user_about("spez")
            assert (about["karma_post"], about["karma_comment"], about["karma_total"]) == (184704, 756554, 941258)
            assert about["description"] == "Reddit CEO" and about["is_premium"] and about["is_employee"]
            assert about["icon"].endswith("b.png") and about["created_utc"] == 1118030400
            resp.json.return_value = {"data": {"redditorInfoByName": None}}
            assert gql_client.fetch_gql_user_about("nobody") is None


# ── /api/user/<username>/posts ───────────────────────────────────────────────

class TestUserPosts:
    @patch.object(reddit_client.SESSION, "get")
    def test_happy_path(self, mock_get, client):
        mock_get.return_value = _session_get(_make_listing([_make_post()]))
        resp = client.get("/api/user/testuser/posts")
        assert resp.status_code == 200
        assert "posts" in resp.get_json()

    @patch.object(reddit_client.SESSION, "get")
    def test_404(self, mock_get, client):
        mock_get.return_value = _session_get(status_code=404)
        resp = client.get("/api/user/gone/posts")
        assert resp.status_code == 404

    @patch.object(reddit_client.SESSION, "get")
    def test_falls_back_to_arctic_shift_on_404(self, mock_get, client):
        def side_effect(url, **kw):
            if "arctic-shift" in url:
                return _session_get({"data": [_make_post(post_id="archived1")]})
            return _session_get(status_code=404)
        mock_get.side_effect = side_effect
        resp = client.get("/api/user/suspendeduser/posts")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["archived"] is True
        assert data["posts"][0]["id"] == "archived1"

    @patch.object(reddit_client.SESSION, "get")
    def test_404_when_arctic_shift_also_empty(self, mock_get, client):
        def side_effect(url, **kw):
            if "arctic-shift" in url:
                return _session_get({"data": []})
            return _session_get(status_code=404)
        mock_get.side_effect = side_effect
        resp = client.get("/api/user/gone/posts")
        assert resp.status_code == 404


# ── /api/user/<username>/comments ────────────────────────────────────────────

class TestUserComments:
    @patch.object(reddit_client.SESSION, "get")
    def test_happy_path(self, mock_get, client):
        mock_get.return_value = _session_get({"data": {"children": [
            {"kind": "t1", "data": {
                "id": "c1", "author": "testuser", "body": "A comment",
                "score": 10, "created_utc": 0, "subreddit": "python",
                "link_title": "A post", "link_permalink": "/r/python/comments/xyz/",
                "link_id": "t3_xyz",
            }}
        ], "after": None}})
        resp = client.get("/api/user/testuser/comments")
        assert resp.status_code == 200
        data = resp.get_json()
        assert len(data["comments"]) == 1
        assert data["comments"][0]["body"] == "A comment"

    @patch.object(reddit_client.SESSION, "get")
    def test_link_permalink_prefixed(self, mock_get, client):
        mock_get.return_value = _session_get({"data": {"children": [
            {"kind": "t1", "data": {
                "id": "c2", "author": "u", "body": "b", "score": 0,
                "created_utc": 0, "subreddit": "s",
                "link_title": "t", "link_permalink": "/r/s/comments/1/",
                "link_id": "t3_1",
            }}
        ], "after": None}})
        resp = client.get("/api/user/testuser/comments")
        comment = resp.get_json()["comments"][0]
        assert comment["link_permalink"].startswith("https://www.reddit.com")

    @patch.object(reddit_client.SESSION, "get")
    def test_falls_back_to_arctic_shift_with_title_backfill(self, mock_get, client):
        def side_effect(url, **kw):
            if url.endswith("/comments/search"):
                return _session_get({"data": [{
                    "id": "c1", "author": "suspendeduser", "body": "archived comment",
                    "score": 3, "created_utc": 0, "subreddit": "python", "link_id": "t3_xyz",
                }]})
            if url.endswith("/posts/ids"):
                return _session_get({"data": [{
                    "id": "xyz", "title": "Archived Post Title", "permalink": "/r/python/comments/xyz/",
                }]})
            return _session_get(status_code=404)
        mock_get.side_effect = side_effect
        resp = client.get("/api/user/suspendeduser/comments")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["archived"] is True
        comment = data["comments"][0]
        assert comment["body"] == "archived comment"
        assert comment["link_title"] == "Archived Post Title"
        assert comment["link_permalink"] == "https://www.reddit.com/r/python/comments/xyz/"


# ── /api/user/<username>/overview ────────────────────────────────────────────

class TestUserOverview:
    @patch.object(reddit_client.SESSION, "get")
    def test_mixed_post_and_comment(self, mock_get, client):
        mock_get.return_value = _session_get({"data": {"children": [
            {"kind": "t3", "data": _make_post()},
            {"kind": "t1", "data": {
                "id": "c1", "author": "u", "body": "hello", "score": 1,
                "created_utc": 0, "subreddit": "s", "link_title": "t",
                "link_permalink": "https://www.reddit.com/r/s/comments/1/",
                "link_id": "t3_1",
            }},
        ], "after": None}})
        resp = client.get("/api/user/testuser/overview")
        data = resp.get_json()
        types = [item["type"] for item in data["items"]]
        assert "post" in types
        assert "comment" in types


# ── /api/user/<username>/m/<multiname> ───────────────────────────────────────

class TestMultireddit:
    @patch.object(reddit_client.SESSION, "get")
    def test_happy_path(self, mock_get, client):
        meta_resp = MockResponse({"data": {"subreddits": [{"name": "python"}], "display_name": "MyMulti"}})
        feed_resp = MockResponse(_make_listing([_make_post()]))
        mock_get.side_effect = [meta_resp, feed_resp]
        resp = client.get("/api/user/testuser/m/mymulti")
        assert resp.status_code == 200
        assert resp.get_json()["title"] == "MyMulti"

    @patch.object(reddit_client.SESSION, "get")
    def test_empty_subs_returns_no_posts(self, mock_get, client):
        meta_resp = MockResponse({"data": {"subreddits": [], "display_name": "empty"}})
        mock_get.return_value = meta_resp
        resp = client.get("/api/user/testuser/m/empty")
        assert resp.status_code == 200
        assert resp.get_json()["posts"] == []

    @patch.object(reddit_client.SESSION, "get")
    def test_404(self, mock_get, client):
        mock_get.return_value = _session_get(status_code=404)
        resp = client.get("/api/user/testuser/m/notfound")
        assert resp.status_code == 404


# ── /api/r/<sub>/wiki ────────────────────────────────────────────────────────

class TestWiki:
    @patch.object(reddit_client.SESSION, "get")
    def test_happy_path(self, mock_get, client):
        mock_get.return_value = _session_get({"data": {
            "content_html": "&lt;p&gt;Hello&lt;/p&gt;",
            "revision_date": 1700000000,
        }})
        resp = client.get("/api/r/python/wiki/index")
        assert resp.status_code == 200
        assert "content_html" in resp.get_json()

    def test_invalid_page_name(self, client):
        resp = client.get("/api/r/python/wiki/%00evil")
        assert resp.status_code in (400, 404)

    @patch.object(reddit_client.SESSION, "get")
    def test_private_wiki_403(self, mock_get, client):
        mock_get.return_value = _session_get(status_code=403)
        resp = client.get("/api/r/private/wiki/index")
        assert resp.status_code == 403

    @patch.object(reddit_client.SESSION, "get")
    def test_sc_off_on_stripped(self, mock_get, client):
        mock_get.return_value = _session_get({"data": {
            "content_html": "<!-- SC_OFF -->&lt;p&gt;text&lt;/p&gt;<!-- SC_ON -->",
            "revision_date": None,
        }})
        resp = client.get("/api/r/python/wiki/index")
        html = resp.get_json()["content_html"]
        assert "SC_OFF" not in html
        assert "SC_ON" not in html


# ── /api/r/<sub>/duplicates/<id> ─────────────────────────────────────────────

class TestDuplicates:
    @patch.object(reddit_client.SESSION, "get")
    def test_happy_path(self, mock_get, client):
        orig = _make_post(post_id="abc123")
        orig["selftext"] = "some text"
        mock_get.return_value = _session_get([
            {"data": {"children": [{"kind": "t3", "data": orig}]}},
            {"data": {"children": [{"kind": "t3", "data": _make_post(post_id="dup1")}], "after": None}},
        ])
        resp = client.get("/api/r/testsubreddit/duplicates/abc123")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["post"]["id"] == "abc123"
        assert len(data["posts"]) == 1


# ── /api/live/<thread_id> ─────────────────────────────────────────────────────

class TestLiveThread:
    def _make_live_listing(self, updates=None):
        children = []
        for u in (updates or []):
            children.append({"kind": "LiveUpdate", "data": u})
        return {"data": {"children": children, "after": None}}

    @patch.object(reddit_client.SESSION, "get")
    def test_happy_path(self, mock_get, client):
        info = MockResponse({"data": {
            "title": "Live Event", "description": "desc",
            "state": "live", "viewer_count": 1234,
        }})
        updates = MockResponse(self._make_live_listing([{
            "id": "u1", "body": "update", "author": "reporter",
            "created_utc": 1700000000, "stricken": False,
        }]))
        mock_get.side_effect = [info, updates]
        resp = client.get("/api/live/abc123thread")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["title"] == "Live Event"
        assert len(data["updates"]) == 1

    def test_invalid_thread_id(self, client):
        resp = client.get("/api/live/../../etc/passwd")
        # Flask will normalize the URL before it reaches our handler,
        # but our regex check should reject any non-alphanumeric IDs
        assert resp.status_code in (400, 404)

    @patch.object(reddit_client.SESSION, "get")
    def test_404(self, mock_get, client):
        mock_get.return_value = _session_get(status_code=404)
        resp = client.get("/api/live/notfound123")
        assert resp.status_code == 404


# ── /api/live/<thread_id>/updates ────────────────────────────────────────────

class TestLiveUpdates:
    @patch.object(reddit_client.SESSION, "get")
    def test_happy_path(self, mock_get, client):
        mock_get.return_value = _session_get({
            "data": {"children": [], "after": None}
        })
        resp = client.get("/api/live/abc123/updates")
        assert resp.status_code == 200
        assert "updates" in resp.get_json()

    def test_invalid_id_rejected(self, client):
        resp = client.get("/api/live/<script>/updates")
        assert resp.status_code in (400, 404)


# ── /api/img (image proxy) ────────────────────────────────────────────────────

class TestImgProxy:
    @pytest.mark.parametrize("url", [
        "https://preview.redd.it/img.jpg",
        "https://i.redd.it/frvz3unolo1i1.png",
    ])
    @patch.object(reddit_client.SESSION, "get")
    def test_allowed_host(self, mock_get, client, url):
        mock_get.return_value = MockResponse(
            status_code=200,
            headers={"Content-Type": "image/jpeg"},
            raw_bytes=b"\xff\xd8\xff",
        )
        resp = client.get("/api/img", query_string={"url": url})
        assert resp.status_code == 200
        assert resp.data == b"\xff\xd8\xff"
        assert mock_get.call_args.args[0] == url

    def test_disallowed_host_rejected(self, client):
        resp = client.get("/api/img?url=https://evil.com/img.jpg")
        assert resp.status_code == 403

    def test_non_http_scheme_rejected(self, client):
        resp = client.get("/api/img?url=file:///etc/passwd")
        assert resp.status_code == 403

    def test_empty_url_rejected(self, client):
        resp = client.get("/api/img?url=")
        assert resp.status_code == 403

    @pytest.mark.parametrize("url", [
        "http://127.0.0.1:9101\\@i.redd.it/x.jpg",      # urlparse: i.redd.it, requests: 127.0.0.1
        "https://evil.com\\@preview.redd.it/x.jpg",
        "https://user@i.redd.it/x.jpg",
        "https://evil.com@i.redd.it/x.jpg",
        "https://i.redd.it\t/x.jpg",
    ])
    @patch.object(reddit_client.SESSION, "get")
    def test_ambiguous_url_rejected_without_fetch(self, mock_get, client, url):
        resp = client.get("/api/img", query_string={"url": url})
        assert resp.status_code == 403
        mock_get.assert_not_called()

    @patch.object(reddit_client.SESSION, "get")
    def test_redirect_off_allowlist_not_followed(self, mock_get, client):
        mock_get.return_value = MockResponse(status_code=302, headers={"Location": "http://127.0.0.1:9102/secret"})
        resp = client.get("/api/img?url=https://i.redd.it/x.jpg")
        assert resp.status_code == 502
        assert mock_get.call_count == 1
        assert mock_get.call_args.kwargs["allow_redirects"] is False

    @patch.object(reddit_client.SESSION, "get")
    def test_redirect_within_allowlist_followed(self, mock_get, client):
        mock_get.side_effect = [
            MockResponse(status_code=301, headers={"Location": "https://preview.redd.it/x.jpg"}),
            MockResponse(status_code=200, headers={"Content-Type": "image/jpeg"}, raw_bytes=b"img"),
        ]
        resp = client.get("/api/img?url=https://i.redd.it/x.jpg")
        assert resp.status_code == 200
        assert resp.data == b"img"
        assert mock_get.call_args.args[0] == "https://preview.redd.it/x.jpg"

    @pytest.mark.parametrize("length, status", [("2000001", 413), ("2000000", 200), (None, 200)])
    @patch.object(reddit_client.SESSION, "get")
    def test_size_cap(self, mock_get, client, length, status):
        headers = {"Content-Type": "image/gif", **({"Content-Length": length} if length else {})}
        mock_get.return_value = MockResponse(status_code=200, headers=headers, raw_bytes=b"gif")
        resp = client.get("/api/img", query_string={"url": "https://preview.redd.it/a.gif?width=108", "max": 2000000})
        assert resp.status_code == status

    @patch.object(reddit_client.SESSION, "get")
    def test_external_preview_host_allowed(self, mock_get, client):
        mock_get.return_value = MockResponse(
            status_code=200,
            headers={"Content-Type": "image/jpeg"},
            raw_bytes=b"data",
        )
        resp = client.get("/api/img?url=https://external-preview.redd.it/img.jpg")
        assert resp.status_code == 200

    @patch.object(reddit_client.SESSION, "get")
    def test_cf_preview_host_allowed(self, mock_get, client):
        mock_get.return_value = MockResponse(
            status_code=200,
            headers={"Content-Type": "image/jpeg"},
            raw_bytes=b"data",
        )
        resp = client.get("/api/img?url=https://cf.preview.redd.it/img.jpeg?width=3072")
        assert resp.status_code == 200


# ── /api/m/<host>/<path> (opt-in media proxy) ─────────────────────────────────

@pytest.fixture
def proxy_media_on():
    app.config["PROXY_MEDIA"] = True
    yield
    app.config["PROXY_MEDIA"] = False


class TestMediaProxy:
    @patch.object(reddit_client.SESSION, "get")
    def test_allowed_host_streams_and_forwards_range(self, mock_get, client):
        mock_get.return_value = MockResponse(
            status_code=206,
            headers={"Content-Type": "video/mp4", "Content-Range": "bytes 0-2/10", "Content-Length": "3"},
            raw_bytes=b"abc",
        )
        resp = client.get("/api/m/v.redd.it/xyz/CMAF_720.mp4?a=1", headers={"Range": "bytes=0-2"})
        assert resp.status_code == 206
        assert resp.data == b"abc"
        assert resp.headers["Content-Range"] == "bytes 0-2/10"
        assert mock_get.call_args.args[0] == "https://v.redd.it/xyz/CMAF_720.mp4?a=1"
        assert mock_get.call_args.kwargs["headers"]["Range"] == "bytes=0-2"
        assert mock_get.call_args.kwargs["allow_redirects"] is False

    @patch.object(reddit_client.SESSION, "get")
    def test_transient_failure_retried_and_validators_kept(self, mock_get, client):
        ok = MockResponse(status_code=206, headers={"Content-Type": "video/mp4", "ETag": '"v1"'}, raw_bytes=b"abc")
        for first in (ConnectionError("reset"), MockResponse(status_code=503)):
            mock_get.reset_mock()
            mock_get.side_effect = [first, ok]
            resp = client.get("/api/m/v.redd.it/xyz/a.ts", headers={"Range": "bytes=0-2", "If-Range": '"v1"'})
            assert resp.status_code == 206 and resp.headers["ETag"] == '"v1"'
            assert mock_get.call_count == 2
            assert mock_get.call_args.kwargs["headers"]["If-Range"] == '"v1"'

    def test_direct_video_opens_csp_and_tells_the_page(self, client):
        assert "v.redd.it" not in client.get("/settings").headers["Content-Security-Policy"]
        with patch.dict(app.config, DIRECT_VIDEO=True):
            resp = client.get("/settings")
            assert "connect-src 'self' https://v.redd.it;" in resp.headers["Content-Security-Policy"]
            assert "rdvwr-direct-video" in resp.get_data(as_text=True)

    def test_disallowed_host_rejected(self, client):
        assert client.get("/api/m/evil.com/x.jpg").status_code == 403

    @patch.object(reddit_client.SESSION, "get")
    def test_redirect_off_allowlist_not_followed(self, mock_get, client):
        mock_get.return_value = MockResponse(status_code=302, headers={"Location": "https://evil.com/x"})
        assert client.get("/api/m/i.redd.it/x.jpg").status_code == 502
        assert mock_get.call_count == 1

    @patch.object(reddit_client.SESSION, "get")
    def test_playlist_absolute_urls_rewritten(self, mock_get, client):
        # Streamed like the real (stream=True) response, which has no .text to read.
        r = MockResponse(status_code=200, headers={"Content-Type": "application/vnd.apple.mpegurl"},
                         raw_bytes=b"#EXTM3U\nHLS_720.m3u8\nhttps://v.redd.it/xyz/HLS_AUDIO.m3u8\n")
        mock_get.return_value = r
        body = client.get("/api/m/v.redd.it/xyz/HLSPlaylist.m3u8").get_data(as_text=True)
        assert "HLS_720.m3u8" in body
        assert "/api/m/v.redd.it/xyz/HLS_AUDIO.m3u8" in body
        assert "https://v.redd.it" not in body

    @patch.object(reddit_client.SESSION, "get")
    def test_api_urls_rewritten_when_enabled(self, mock_get, client, proxy_media_on):
        post = {**_make_post(), "url": "https://i.redd.it/pic.jpg", "domain": "i.redd.it",
                "selftext": "see https://i.redd.it/other.jpg"}
        mock_get.return_value = _session_get(_make_listing([post]))
        p = client.get("/api/r/python").get_json()["posts"][0]
        assert p["url"] == "/api/m/i.redd.it/pic.jpg"
        assert p["domain"] == "i.redd.it"

    def test_text_fields_and_arrays(self, client, proxy_media_on):
        from routes import mediaproxy
        body = (b'{"body":"https://preview.redd.it/a.png","selftext": "https://i.redd.it/b.jpg",'
                b'"url":"https://i.redd.it/c.jpg","urls":["https://i.imgur.com/d.png","https://i.redd.it/e.jpg"],'
                b'"content_html":"<img src=\\"https://i.redd.it/f.png\\">"}')
        out = mediaproxy._BODY_URL_RE.sub(mediaproxy._rewrite_match, body)
        d = json.loads(out)
        assert d["body"] == "https://preview.redd.it/a.png"
        assert d["selftext"] == "https://i.redd.it/b.jpg"
        assert d["url"] == "/api/m/i.redd.it/c.jpg"
        assert d["urls"] == ["/api/m/i.imgur.com/d.png", "/api/m/i.redd.it/e.jpg"]
        assert d["content_html"] == '<img src="/api/m/i.redd.it/f.png">'

    @patch.object(reddit_client.SESSION, "get")
    def test_api_urls_untouched_when_disabled(self, mock_get, client):
        post = {**_make_post(), "url": "https://i.redd.it/pic.jpg"}
        mock_get.return_value = _session_get(_make_listing([post]))
        assert client.get("/api/r/python").get_json()["posts"][0]["url"] == "https://i.redd.it/pic.jpg"

    def test_spa_meta_flag(self, client, proxy_media_on):
        html = client.get("/search").get_data(as_text=True)
        assert 'name="rdvwr-proxy-media"' in html
        assert 'name="referrer" content="same-origin"' in html
        assert "fonts.googleapis.com" not in html


# ── /api/resolve ──────────────────────────────────────────────────────────────

class TestResolve:
    @patch("reddit.client.SESSION.head")
    def test_valid_reddit_url(self, mock_head, client):
        mock_resp = MagicMock()
        mock_resp.url = "https://www.reddit.com/r/python/comments/abc123/title/"
        mock_head.return_value = mock_resp
        resp = client.get("/api/resolve?url=https://reddit.com/r/python")
        assert resp.status_code == 200
        assert "url" in resp.get_json()

    @patch("reddit.client.SESSION.head")
    def test_stops_at_off_reddit_redirect(self, mock_head, client):
        mock_head.side_effect = [
            MockResponse(status_code=302, headers={"Location": "/r/python/comments/abc/"}),
            MockResponse(status_code=301, headers={"Location": "http://192.168.1.1/admin"}),
        ]
        resp = client.get("/api/resolve?url=https://reddit.com/r/python/s/xyz")
        assert resp.get_json()["url"] == "http://192.168.1.1/admin"
        assert mock_head.call_count == 2
        assert all(c.kwargs["allow_redirects"] is False for c in mock_head.call_args_list)

    def test_non_reddit_url_rejected(self, client):
        resp = client.get("/api/resolve?url=https://evil.com/redirect")
        assert resp.status_code == 400

    @patch("reddit.client.SESSION.head")
    def test_backslash_userinfo_rejected(self, mock_head, client):
        resp = client.get("/api/resolve", query_string={"url": "http://127.0.0.1\\@www.reddit.com/"})
        assert resp.status_code == 400
        mock_head.assert_not_called()

    def test_empty_url_rejected(self, client):
        resp = client.get("/api/resolve?url=")
        assert resp.status_code == 400


# ── /api/download ────────────────────────────────────────────────────────────

class TestDownload:
    @patch.object(reddit_client.SESSION, "get")
    def test_allowed_host(self, mock_get, client):
        mock_get.return_value = MockResponse(
            status_code=200,
            headers={"Content-Type": "video/mp4", "Content-Length": "3"},
            raw_bytes=b"mp4",
        )
        resp = client.get("/api/download?url=https://v.redd.it/abc/DASH_720.mp4&filename=test.mp4")
        assert resp.status_code == 200

    def test_disallowed_host_rejected(self, client):
        resp = client.get("/api/download?url=https://evil.com/file.mp4")
        assert resp.status_code == 400

    def test_empty_url_rejected(self, client):
        resp = client.get("/api/download?url=")
        assert resp.status_code == 400


# ── /api/download/reddit-video ────────────────────────────────────────────────

class TestDownloadRedditVideo:
    def test_non_v_redd_it_rejected(self, client):
        resp = client.get("/api/download/reddit-video?hls=https://evil.com/hls.m3u8")
        assert resp.status_code == 400

    def test_empty_hls_rejected(self, client):
        resp = client.get("/api/download/reddit-video?hls=")
        assert resp.status_code == 400

    def test_ffmpeg_limited_to_network_protocols(self, client):
        from routes import downloads
        seen = {}

        def fake_run(cmd, **kw):
            seen['cmd'] = cmd
            return MagicMock(returncode=1)

        with patch.object(downloads.subprocess, 'run', side_effect=fake_run):
            resp = client.get("/api/download/reddit-video?hls=https://v.redd.it/abc/HLSPlaylist.m3u8")
        assert resp.status_code == 502
        cmd = seen['cmd']
        whitelist = cmd[cmd.index('-protocol_whitelist') + 1].split(',')
        assert 'file' not in whitelist and 'https' in whitelist
        assert cmd.index('-protocol_whitelist') < cmd.index('-i')
        # The slot is handed back after a failed merge.
        assert downloads._ffmpeg_slots.acquire(blocking=False)
        downloads._ffmpeg_slots.release()

    def test_busy_when_all_ffmpeg_slots_taken(self, client):
        import threading
        from routes import downloads
        with patch.object(downloads, '_ffmpeg_slots', threading.BoundedSemaphore(1)) as slots, \
             patch.object(downloads.subprocess, 'run') as run:
            slots.acquire()
            resp = client.get("/api/download/reddit-video?hls=https://v.redd.it/abc/HLSPlaylist.m3u8")
            slots.release()
        assert resp.status_code == 503
        assert resp.headers['Retry-After'] == '30'
        run.assert_not_called()


# ── /api/redgifs/<gif_id> ────────────────────────────────────────────────────

class TestRedgifs:
    def test_invalid_id_rejected(self, client):
        resp = client.get("/api/redgifs/../../etc/passwd")
        assert resp.status_code in (400, 404)

    @patch.object(reddit_client.SESSION, "get")
    def test_happy_path(self, mock_get, client):
        token_resp = MockResponse({"token": "fake_token"})
        gif_resp = MockResponse({"gif": {"urls": {"hd": "https://media.redgifs.com/Test.mp4", "sd": None}}})
        mock_get.side_effect = [token_resp, gif_resp]
        resp = client.get("/api/redgifs/TestGif123")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["hd"] is not None
        assert "/api/redgifs/media/" in data["hd"]

    @patch.object(reddit_client.SESSION, "get")
    def test_proxied_url_returned(self, mock_get, client):
        # Reset cached token so mock is called
        media_routes._rg_token = "cached_token"
        media_routes._rg_token_exp = float("inf")
        gif_resp = MockResponse({"gif": {"urls": {"hd": "https://media.redgifs.com/MyGif-mobile.mp4", "sd": None}}})
        mock_get.return_value = gif_resp
        resp = client.get("/api/redgifs/MyGif123")
        assert resp.status_code == 200
        assert resp.get_json()["hd"] == "/api/redgifs/media/MyGif-mobile.mp4"

    @patch.object(reddit_client.SESSION, "get")
    def test_poster_returned(self, mock_get, client):
        # Safari shows a blank box for an unplayed video without a poster.
        media_routes._rg_token = "cached_token"
        media_routes._rg_token_exp = float("inf")
        mock_get.return_value = MockResponse({"gif": {"urls": {
            "hd": "https://media.redgifs.com/MyGif.mp4",
            "poster": "https://media.redgifs.com/MyGif-poster.jpg"}}})
        resp = client.get("/api/redgifs/MyGif123")
        assert resp.get_json()["poster"] == "/api/redgifs/media/MyGif-poster.jpg"

    @patch.object(reddit_client.SESSION, "get")
    def test_poster_falls_back_to_thumbnail(self, mock_get, client):
        media_routes._rg_token = "cached_token"
        media_routes._rg_token_exp = float("inf")
        mock_get.return_value = MockResponse({"gifs": [{"id": "abc", "urls": {
            "hd": "https://media.redgifs.com/Abc.mp4",
            "thumbnail": "https://media.redgifs.com/Abc-mobile.jpg"}}]})
        resp = client.get("/api/redgifs/batch?ids=abc")
        assert resp.get_json()["abc"]["poster"] == "/api/redgifs/media/Abc-mobile.jpg"

    @patch.object(reddit_client.SESSION, "get")
    def test_404_from_redgifs(self, mock_get, client):
        media_routes._rg_token = "cached_token"
        media_routes._rg_token_exp = float("inf")
        mock_get.return_value = _session_get(status_code=404)
        resp = client.get("/api/redgifs/NotFoundGif")
        assert resp.status_code == 404


    @patch.object(reddit_client.SESSION, "get")
    def test_401_refreshes_token_and_retries(self, mock_get, client):
        media_routes._rg_token = "revoked_token"
        media_routes._rg_token_exp = float("inf")
        gif_resp = MockResponse({"gif": {"urls": {"hd": "https://media.redgifs.com/Ok.mp4", "sd": None}}})
        mock_get.side_effect = [_session_get(status_code=401), MockResponse({"token": "new_token"}), gif_resp]
        resp = client.get("/api/redgifs/RetryGif")
        assert resp.status_code == 200
        assert media_routes._rg_token == "new_token"
        assert mock_get.call_args_list[2].kwargs["headers"]["Authorization"] == "Bearer new_token"

# ── /api/redgifs/media/<filename> ────────────────────────────────────────────

class TestRedgifsMedia:
    @patch.object(reddit_client.SESSION, "get")
    def test_errors_are_not_cached(self, mock_get, client):
        mock_get.return_value = MockResponse(status_code=403)
        resp = client.get("/api/redgifs/media/MyGif.mp4")
        assert resp.status_code == 403
        assert resp.headers["Cache-Control"] == "no-store"

    def test_invalid_filename_rejected(self, client):
        resp = client.get("/api/redgifs/media/../../etc/passwd")
        assert resp.status_code in (400, 404)

    def test_invalid_extension_rejected(self, client):
        resp = client.get("/api/redgifs/media/malicious.exe")
        assert resp.status_code == 400

    @patch.object(reddit_client.SESSION, "get")
    def test_valid_filename_proxied(self, mock_get, client):
        mock_get.return_value = MockResponse(
            status_code=200,
            headers={"Content-Type": "video/mp4"},
            raw_bytes=b"video_data",
        )
        resp = client.get("/api/redgifs/media/TestGif123.mp4")
        assert resp.status_code == 200

    @patch.object(reddit_client.SESSION, "get")
    def test_mobile_variant_valid(self, mock_get, client):
        mock_get.return_value = MockResponse(
            status_code=200,
            headers={"Content-Type": "video/mp4"},
            raw_bytes=b"data",
        )
        resp = client.get("/api/redgifs/media/TestGif123-mobile.mp4")
        assert resp.status_code == 200

    @patch.object(reddit_client.SESSION, "get")
    def test_poster_image_proxied(self, mock_get, client):
        mock_get.return_value = MockResponse(status_code=200, headers={"Content-Length": "4"}, raw_bytes=b"jpeg")
        resp = client.get("/api/redgifs/media/TestGif123-poster.jpg")
        assert resp.status_code == 200
        assert resp.headers["Content-Type"] == "image/jpeg"

    def test_other_jpg_rejected(self, client):
        assert client.get("/api/redgifs/media/TestGif123.jpg").status_code == 400


# ── /api/imgur/album/<album_id> ───────────────────────────────────────────────

class TestImgurAlbum:
    def test_invalid_id_rejected(self, client):
        resp = client.get("/api/imgur/album/../../etc")
        assert resp.status_code in (400, 404)

    @patch.object(reddit_client.SESSION, "get")
    def test_happy_path_via_api(self, mock_get, client):
        old_id = media_routes.IMGUR_CLIENT_ID
        media_routes.IMGUR_CLIENT_ID = "fake_client_id"
        try:
            mock_get.return_value = _session_get({
                "data": [{"url": "https://i.imgur.com/Abc.jpg", "width": 800, "height": 600, "description": ""}]
            })
            resp = client.get("/api/imgur/album/AbCdEfG")
            assert resp.status_code == 200
            assert len(resp.get_json()["images"]) == 1
        finally:
            media_routes.IMGUR_CLIENT_ID = old_id


# ── /api/og-image ─────────────────────────────────────────────────────────────

class TestOgImage:
    def test_missing_url_returns_400(self, client):
        resp = client.get("/api/og-image?url=")
        assert resp.status_code == 400

    def test_non_http_scheme_returns_400(self, client):
        resp = client.get("/api/og-image?url=javascript:alert(1)")
        assert resp.status_code == 400

    @patch.object(embeds_routes, "_resolve_ssrf_safe", return_value="93.184.216.34")
    @patch.object(reddit_client.SESSION, "get")
    def test_backslash_userinfo_rejected(self, mock_get, mock_resolve, client):
        resp = client.get("/api/og-image", query_string={"url": "http://127.0.0.1:9102\\@example.com/"})
        assert resp.status_code == 400
        mock_resolve.assert_not_called()
        mock_get.assert_not_called()

    @patch.object(embeds_routes, "_resolve_ssrf_safe", return_value="93.184.216.34")
    @patch.object(reddit_client.SESSION, "get")
    def test_http_fetch_pins_resolved_ip(self, mock_get, _resolve, client):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.iter_content.return_value = iter([b""])
        mock_get.return_value = mock_resp
        embeds_routes._og_cache.clear()
        client.get("/api/og-image?url=http://example.com:8080/a?b=1")
        assert mock_get.call_args.args[0] == "http://93.184.216.34:8080/a?b=1"
        assert mock_get.call_args.kwargs["headers"]["Host"] == "example.com:8080"

    @patch.object(embeds_routes, "_resolve_ssrf_safe", return_value="93.184.216.34")
    @patch.object(reddit_client.SESSION, "get")
    def test_idn_link_preview(self, mock_get, mock_resolve, client):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.iter_content.return_value = iter([b'<meta property="og:image" content="https://x.example/i.jpg">'])
        mock_get.return_value = mock_resp
        embeds_routes._og_cache.clear()
        resp = client.get("/api/og-image", query_string={"url": "http://bücher.de/artikel"})
        assert resp.get_json()["url"] == "https://x.example/i.jpg"
        mock_resolve.assert_called_with("xn--bcher-kva.de")
        assert mock_get.call_args.kwargs["headers"]["Host"] == "xn--bcher-kva.de"

    @patch.object(embeds_routes, "_resolve_ssrf_safe", return_value="93.184.216.34")
    @patch.object(reddit_client.SESSION, "get")
    def test_og_tag_extracted(self, mock_get, _resolve, client):
        html = b'<meta property="og:image" content="https://example.com/thumb.jpg">'
        mock_resp = MagicMock()
        mock_resp.iter_content.return_value = iter([html])
        mock_resp.close = MagicMock()
        mock_get.return_value = mock_resp
        # Clear cache first
        embeds_routes._og_cache.clear()
        resp = client.get("/api/og-image?url=https://example.com/article")
        assert resp.status_code == 200
        assert resp.get_json()["url"] == "https://example.com/thumb.jpg"

    @patch.object(embeds_routes, "_resolve_ssrf_safe", return_value="93.184.216.34")
    @patch.object(reddit_client.SESSION, "get")
    def test_no_og_tag_returns_none(self, mock_get, _resolve, client):
        mock_resp = MagicMock()
        mock_resp.iter_content.return_value = iter([b"<html><body>no og tag</body></html>"])
        mock_resp.close = MagicMock()
        mock_get.return_value = mock_resp
        embeds_routes._og_cache.clear()
        resp = client.get("/api/og-image?url=https://example.com/plain")
        assert resp.status_code == 200
        assert resp.get_json()["url"] is None


    @patch.object(embeds_routes, "_resolve_ssrf_safe", side_effect=lambda h: None if h == "internal.test" else "93.184.216.34")
    @patch.object(reddit_client.SESSION, "get")
    def test_redirect_to_private_host_blocked(self, mock_get, _resolve, client):
        mock_get.return_value = MockResponse(status_code=302, headers={"Location": "http://internal.test/"})
        embeds_routes._og_cache.clear()
        resp = client.get("/api/og-image?url=https://example.com/redir")
        assert resp.status_code == 403
        assert mock_get.call_count == 1

    @patch.object(embeds_routes, "_resolve_ssrf_safe", return_value="93.184.216.34")
    @patch.object(reddit_client.SESSION, "get", side_effect=TimeoutError)
    def test_failure_cached_briefly(self, _get, _resolve, client):
        embeds_routes._og_cache.clear()
        with patch.object(embeds_routes._og_cache, "set") as cache_set:
            client.get("/api/og-image?url=https://example.com/slow")
        assert cache_set.call_args.args[2] == embeds_routes.OG_FAIL_CACHE_TTL

    @pytest.mark.parametrize("ip", ["127.0.0.1", "192.168.1.5", "100.100.1.1", "0.0.0.0", "::ffff:10.0.0.1", "fe80::1"])
    def test_non_public_ips_disallowed(self, ip):
        import ipaddress
        assert not embeds_routes._ip_allowed(ipaddress.ip_address(ip))

    def test_public_ip_allowed(self):
        import ipaddress
        assert embeds_routes._ip_allowed(ipaddress.ip_address("93.184.216.34"))

# ── Helper functions ──────────────────────────────────────────────────────────

class TestImgurHelpers:
    def test_imgur_items_gifv_converted(self):
        from routes.media import _imgur_items_to_images
        items = [{"url": "https://i.imgur.com/abc.gifv", "width": 0, "height": 0}]
        result = _imgur_items_to_images(items)
        assert result[0]["url"].endswith(".mp4")

    def test_imgur_items_skips_missing_url(self):
        from routes.media import _imgur_items_to_images
        items = [{"width": 0, "height": 0}]  # no url or link
        result = _imgur_items_to_images(items)
        assert result == []


class TestParseCommentFields:
    def test_basic_fields(self):
        from routes.comments import _parse_comment_fields
        d = {
            "id": "c1", "author": "user", "body": "hello", "score": 42,
            "created_utc": 1700000000, "edited": False, "depth": 2,
            "distinguished": None, "stickied": False,
            "author_flair_text": None, "author_flair_richtext": [],
            "author_flair_type": "text", "author_flair_background_color": None,
            "author_flair_text_color": None, "all_awardings": [],
        }
        result = _parse_comment_fields(d)
        assert result["id"] == "c1"
        assert result["score"] == 42
        assert result["edited_utc"] is None
        assert result["replies"] == []

    def test_edited_utc_numeric(self):
        from routes.comments import _parse_comment_fields
        d = {
            "id": "c2", "body": "x", "score": 0, "created_utc": 0,
            "edited": 1700000000.0, "depth": 0, "distinguished": None,
            "stickied": False, "author_flair_text": None,
            "author_flair_richtext": [], "author_flair_type": "text",
            "author_flair_background_color": None,
            "author_flair_text_color": None, "all_awardings": [],
        }
        result = _parse_comment_fields(d)
        assert result["edited_utc"] == 1700000000.0


class TestParseShredditCrosspost:
    def _post_el(self, inner_html, **attrs):
        attr_str = " ".join(f'{k}="{v}"' for k, v in attrs.items())
        html = f'''<shreddit-post permalink="/r/dest/comments/xpid/some_title/"
            content-href="/r/orig/comments/origid/orig_title/" post-type="crosspost"
            is-crosspost domain="v.redd.it" id="t3_xpid" post-title="some title"
            subreddit-name="dest" author="poster" score="10" comment-count="2"
            created-timestamp="2026-01-01T00:00:00.000000+0000" {attr_str}>
            {inner_html}
        </shreddit-post>'''
        from parsing.shreddit import parse_html
        return parse_html(html).css_first('shreddit-post')

    def test_video_crosspost_media_populated(self):
        from parsing.shreddit import _parse_shreddit_post
        inner = '''
        <div slot="post-media-container">
          <div class="crosspost-credit-bar"><a href="/r/orig/">r/orig</a></div>
          <div class="crosspost-title"><a href="/r/orig/comments/origid/orig_title/">Orig Title</a></div>
          <shreddit-player src="https://v.redd.it/abc123/HLSPlaylist.m3u8?f=sd" poster="https://external-preview.redd.it/x.png?s=1"></shreddit-player>
        </div>'''
        post = _parse_shreddit_post(self._post_el(inner))
        assert post["crosspost_from"] is not None
        xp = post["crosspost_from"]
        assert xp["subreddit"] == "orig"
        assert xp["id"] == "origid"
        assert xp["title"] == "Orig Title"
        assert xp["is_video"] is True
        assert xp["hls_url"] == "/api/m/v.redd.it/abc123/HLSPlaylist.m3u8?f=hd%2CsubsAll"
        assert xp["audio_url"] == "https://v.redd.it/abc123/DASH_audio.mp4"
        assert xp["preview_img"].startswith("/api/img?url=")
        # outer post's own url/linked_post must not be corrupted by the crosspost link
        assert post["url"] == "https://www.reddit.com/r/dest/comments/xpid/some_title/"
        assert post["linked_post"] is None

    def test_image_crosspost_media_populated(self):
        from parsing.shreddit import _parse_shreddit_post
        inner = '''
        <div slot="post-media-container">
          <div class="crosspost-credit-bar"><a href="/r/orig/">r/orig</a></div>
          <div class="crosspost-title"><a href="/r/orig/comments/origid/orig_title/">Orig Title</a></div>
          <img data-post-media-primary src="https://preview.redd.it/y.jpeg?s=2">
        </div>'''
        post = _parse_shreddit_post(self._post_el(inner, domain="i.redd.it"))
        xp = post["crosspost_from"]
        assert xp is not None
        assert xp["is_video"] is False
        assert xp["preview_img"].startswith("/api/img?url=")
        assert xp["gallery"] == []

    def test_non_crosspost_untouched(self):
        from parsing.shreddit import _parse_shreddit_post, parse_html
        html = '''<shreddit-post permalink="/r/dest/comments/id1/t/" post-type="text"
            domain="self.dest" id="t3_id1" post-title="t" subreddit-name="dest"
            author="a" score="1" comment-count="0"
            created-timestamp="2026-01-01T00:00:00.000000+0000"></shreddit-post>'''
        el = parse_html(html).css_first('shreddit-post')
        post = _parse_shreddit_post(el)
        assert post["crosspost_from"] is None


class TestParseShredditPostLinkThumbnail:
    def test_link_post_thumbnail_proxied(self):
        from parsing.shreddit import _parse_shreddit_post, parse_html
        html = '''<shreddit-post permalink="/r/dest/comments/id1/t/" post-type="link"
            content-href="https://example.com/article" domain="example.com"
            id="t3_id1" post-title="t" subreddit-name="dest"
            author="a" score="1" comment-count="0"
            created-timestamp="2026-01-01T00:00:00.000000+0000">
            <div slot="thumbnail"><a href="https://example.com/article">
                <img src="https://external-preview.redd.it/thumb.png?s=1">
            </a></div>
        </shreddit-post>'''
        el = parse_html(html).css_first('shreddit-post')
        post = _parse_shreddit_post(el)
        assert post["preview_img"].startswith("/api/img?url=")

    def test_link_post_no_thumbnail(self):
        from parsing.shreddit import _parse_shreddit_post, parse_html
        html = '''<shreddit-post permalink="/r/dest/comments/id1/t/" post-type="link"
            content-href="https://example.com/article" domain="example.com"
            id="t3_id1" post-title="t" subreddit-name="dest"
            author="a" score="1" comment-count="0"
            created-timestamp="2026-01-01T00:00:00.000000+0000"></shreddit-post>'''
        el = parse_html(html).css_first('shreddit-post')
        post = _parse_shreddit_post(el)
        assert post["preview_img"] is None


class TestParseShredditTextBody:
    """Shreddit wraps post text in a permalink <a> around text with links of its own;
    the wrapper must not split the text when it's parsed (as HTML5 does to nested <a>s)."""
    HEAD = ('<shreddit-post id="t3_tb1" post-type="text" permalink="/r/s/comments/tb1/t/" '
            'subreddit-name="s" post-title="t">')
    LINKED = '<div class="md"><p>Hello <strong>world</strong> and <a href="https://ex.com/z">a link</a>.</p><p>Two</p></div>'

    def _post(self, body):
        from parsing.shreddit import _parse_shreddit_post, parse_html
        html = f'<article>{self.HEAD}{body}<div slot="credit-bar"><button>99</button></div></shreddit-post></article>'
        return _parse_shreddit_post(parse_html(html).css_first('shreddit-post'))

    def test_permalink_wrapper_slot(self):
        post = self._post(f'<a slot="text-body" href="/r/s/comments/tb1/t/">{self.LINKED}</a>')
        assert post["selftext_html"].startswith('<p>Hello <strong>world</strong> and <a href="https://ex.com/z"')
        assert post["selftext_html"].endswith('<p>Two</p>')
        assert post["selftext"] == "Hello  world  and  a link . Two"

    def test_permalink_link_inside_slot(self):
        post = self._post(f'<div slot="text-body"><a href="/r/s/comments/tb1/t/">{self.LINKED}</a></div>')
        assert post["selftext_html"].startswith('<p>Hello')
        assert '/comments/tb1' not in post["selftext_html"] and post["selftext_html"].endswith('<p>Two</p>')


class TestParseLiveUpdates:
    def test_filters_non_live_update(self):
        from routes.live import _parse_live_updates
        children = [
            {"kind": "LiveUpdate", "data": {
                "id": "u1", "body": "msg", "author": "user",
                "created_utc": 0, "stricken": False,
            }},
            {"kind": "Other", "data": {}},
        ]
        result = _parse_live_updates(children)
        assert len(result) == 1
        assert result[0]["id"] == "u1"


# ── TTLCache ──────────────────────────────────────────────────────────────────

class TestTTLCache:
    def test_expired_entries_swept_before_live_ones_evicted(self):
        c = cache.TTLCache(3)
        with patch("core.cache.time.time", return_value=1000.0):
            c.set("live", 1, 5000)
            c.set("old1", 2, 10)
            c.set("old2", 3, 10)
        with patch("core.cache.time.time", return_value=2000.0):
            c.set("new", 4, 600)
            assert c.get("live") == 1
            assert c.get("new") == 4
            assert len(c) == 2

    def test_expired_get_is_miss_and_removed(self):
        c = cache.TTLCache(10)
        with patch("core.cache.time.time", return_value=1000.0):
            c.set("k", "v", 5)
        with patch("core.cache.time.time", return_value=1010.0):
            assert c.get("k") is cache.CACHE_MISS
        assert len(c) == 0

    def test_oldest_evicted_when_nothing_expired(self):
        c = cache.TTLCache(2)
        c.set("a", 1, 600)
        c.set("b", 2, 600)
        c.set("c", 3, 600)
        assert c.get("a") is cache.CACHE_MISS
        assert c.get("c") == 3


# ── server_cache ──────────────────────────────────────────────────────────────

class TestServerCache:
    def _app(self):
        from flask import Flask, jsonify
        calls = []
        mini = Flask("server_cache_test")

        @mini.route("/x")
        @cache.server_cache(60)
        def view():
            calls.append(1)
            return jsonify({"n": len(calls), "s": "é"})

        return mini, calls

    def test_hit_serves_identical_bytes_without_calling_view(self):
        mini, calls = self._app()
        with mini.test_client() as c:
            first = c.get("/x?a=1")
            second = c.get("/x?a=1")
        assert len(calls) == 1
        assert second.data == first.data
        assert second.is_json and second.get_json() == {"n": 1, "s": "é"}
        assert second.headers["Cache-Control"] == "public, max-age=60"

    def test_distinct_query_is_separate_entry(self):
        mini, calls = self._app()
        with mini.test_client() as c:
            c.get("/x?a=1")
            c.get("/x?a=2")
        assert len(calls) == 2


# ── Reddit login ──────────────────────────────────────────────────────────────

class TestRedditLogin:
    LOCAL = {'REMOTE_ADDR': '127.0.0.1'}
    SAME = {'Sec-Fetch-Site': 'same-origin'}

    def test_disabled_by_default(self):
        c = app.test_client()
        assert c.post('/auth/reddit/login', environ_base=self.LOCAL, headers=self.SAME).status_code == 404

    def test_non_local_and_proxied_requests_rejected(self):
        from reddit import login as reddit_login
        with patch.object(reddit_login, 'ENABLED', True):
            c = app.test_client()
            assert c.post('/auth/reddit/login', environ_base={'REMOTE_ADDR': '10.0.0.5'}, headers=self.SAME).status_code == 404
            assert c.post('/auth/reddit/login', environ_base=self.LOCAL,
                          headers={**self.SAME, 'X-Forwarded-For': '1.2.3.4'}).status_code == 404

    def test_cross_site_post_rejected(self):
        from reddit import login as reddit_login
        with patch.object(reddit_login, 'ENABLED', True):
            r = app.test_client().post('/auth/reddit/login', environ_base=self.LOCAL, headers={'Sec-Fetch-Site': 'cross-site'})
        assert r.status_code == 403

    def test_rejects_garbage_and_signed_out_cookies(self, tmp_path):
        from reddit import login as reddit_login
        with patch.object(reddit_login, 'ENABLED', True), patch.object(reddit_login, 'STORE_PATH', str(tmp_path / 'l.json')), \
             patch.object(reddit_login, '_whoami', return_value=None):
            c = app.test_client()
            for raw in ('not a cookie', 'reddit_session=abc'):
                r = c.post('/auth/reddit/login', data={'cookies': raw}, environ_base=self.LOCAL, headers=self.SAME)
                assert r.status_code == 400
            assert reddit_login.username() is None

    def test_login_stores_cookies_locally_and_logout_removes_them(self, tmp_path):
        from reddit import login as reddit_login
        store = str(tmp_path / 'l.json')
        with patch.object(reddit_login, 'ENABLED', True), patch.object(reddit_login, 'STORE_PATH', store), \
             patch.object(reddit_login, '_whoami', return_value='someone'):
            c = app.test_client()
            r = c.post('/auth/reddit/login', data={'cookies': 'Cookie: reddit_session=abc; token_v2=xyz'},
                       environ_base=self.LOCAL, headers=self.SAME)
            assert r.status_code == 302
            assert reddit_login.username() == 'someone'
            assert reddit_login.cookie_header() == 'reddit_session=abc; token_v2=xyz'
            assert oct(os.stat(store).st_mode & 0o777) == '0o600'
            c.post('/auth/reddit/logout', environ_base=self.LOCAL, headers=self.SAME)
            assert reddit_login.username() is None and not os.path.exists(store)


class TestPersonalizedHomeViaLogin:
    LOCAL = {'REMOTE_ADDR': '127.0.0.1'}
    SAME = {'Sec-Fetch-Site': 'same-origin'}

    def _logged_in(self, tmp_path):
        from reddit import login as reddit_login
        store = tmp_path / 'l.json'
        store.write_text(json.dumps({'username': 'someone', 'cookies': 'reddit_session=abc'}))
        return (patch.object(reddit_login, 'ENABLED', True), patch.object(reddit_login, 'STORE_PATH', str(store)))

    def test_login_flag_uses_stored_cookies_for_local_requests(self, tmp_path):
        from routes import home
        p1, p2 = self._logged_in(tmp_path)
        feed = {'posts': [], 'after': None, 'via': 'shreddit'}
        with p1, p2, patch.object(home, 'fetch_personalized_home', return_value=feed) as f:
            r = app.test_client().get('/api/home?login=1', environ_base=self.LOCAL, headers=self.SAME)
        assert r.status_code == 200 and r.get_json()['via'] == 'shreddit'
        assert f.call_args.args[0] == 'reddit_session=abc'

    def test_login_cookies_not_used_without_flag_or_off_machine(self, tmp_path):
        from routes import home
        p1, p2 = self._logged_in(tmp_path)
        anon = {'posts': [], 'after': None}
        with p1, p2, patch.object(home, 'fetch_personalized_home') as f, \
             patch.object(home, 'fetch_frontpage', return_value=anon):
            c = app.test_client()
            c.get('/api/home', environ_base=self.LOCAL, headers=self.SAME)
            c.get('/api/home?login=1', environ_base={'REMOTE_ADDR': '10.0.0.5'}, headers=self.SAME)
            c.get('/api/home?login=1', environ_base=self.LOCAL, headers={**self.SAME, 'X-Forwarded-For': '1.2.3.4'})
        f.assert_not_called()

    def test_noscript_home_personalized_unless_pref_off(self, tmp_path):
        from routes import page_data
        p1, p2 = self._logged_in(tmp_path)
        feed = {'posts': [], 'after': None}
        with p1, p2, patch.object(page_data, 'fetch_personalized_home', return_value=feed) as f:
            c = app.test_client()
            c.get('/home', environ_base=self.LOCAL)
            assert f.call_count == 1
            c.set_cookie('ns_personalized_home', '0')
            c.get('/home', environ_base=self.LOCAL)
            assert f.call_count == 1


class TestFetchPersonalizedHome:
    HTML = (
        '<article><shreddit-post id="t3_abc123" permalink="/r/python/comments/abc123/hi/" post-type="text" '
        'post-title="Hello" subreddit-prefixed-name="r/python" author="someone" score="5" comment-count="2"></shreddit-post></article>'
        '<article><shreddit-post id="t3_ad1" promoted permalink="/r/x/comments/ad1/ad/"></shreddit-post></article>'
        '<faceplate-partial id="feed-next-page-partial" src="/svc/shreddit/feeds/home-feed?after=t3_zzz&amp;distance=4"></faceplate-partial>'
    )

    def _resp(self, text, status=200):
        r = MockResponse(status_code=status)
        r.text = text
        return r

    def test_parses_posts_skips_promoted_and_finds_next_cursor(self):
        from routes import home
        with patch.object(home.cffi_requests, 'get', return_value=self._resp(self.HTML)) as g, \
             patch.object(home, 'reddit_get', return_value=MockResponse(status_code=500)):
            out = home.fetch_personalized_home('reddit_session=abc', 'best')
        assert out['via'] == 'shreddit' and out['after'] == 't3_zzz'
        assert [p['id'] for p in out['posts']] == ['abc123']
        assert g.call_args.kwargs['headers']['Cookie'] == 'reddit_session=abc'
        assert g.call_args.kwargs['allow_redirects'] is False

    def test_non_200_raises_upstream_error(self):
        from routes import home
        with patch.object(home.cffi_requests, 'get', return_value=self._resp('Blocked', 403)):
            with pytest.raises(helpers.UpstreamError):
                home.fetch_personalized_home('reddit_session=abc', 'best')


class TestAccountReads:
    LOCAL = {'REMOTE_ADDR': '127.0.0.1'}
    SAME = {'Sec-Fetch-Site': 'same-origin'}

    def _jwt(self, exp):
        import base64
        b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip('=')
        return f"{b({'alg': 'none'})}.{b({'exp': exp})}.sig"

    def _logged_in(self, tmp_path):
        from reddit import login as reddit_login
        store = tmp_path / 'l.json'
        store.write_text(json.dumps({'username': 'someone', 'cookies': 'reddit_session=abc'}))
        reddit_login._token.update(cookies=None, value=None, exp=0.0)
        return (patch.object(reddit_login, 'ENABLED', True), patch.object(reddit_login, 'STORE_PATH', str(store)))

    def test_access_token_minted_from_home_page_set_cookie_and_cached(self, tmp_path):
        import time
        from reddit import login as reddit_login
        tok = self._jwt(time.time() + 86400)
        resp = MagicMock(status_code=200)
        resp.headers.get_list.return_value = ['session_tracker=x; Path=/', f'token_v2={tok}; Domain=.reddit.com']
        p1, p2 = self._logged_in(tmp_path)
        with p1, p2, patch.object(reddit_login.cffi_requests, 'get', return_value=resp) as g:
            assert reddit_login.access_token() == tok
            assert reddit_login.access_token() == tok          # cached, no second mint
        assert g.call_count == 1 and g.call_args.kwargs['headers']['Cookie'] == 'reddit_session=abc'

    def test_access_token_none_when_cookies_dead(self, tmp_path):
        from reddit import login as reddit_login
        resp = MagicMock(status_code=200)
        resp.headers.get_list.return_value = ['session_tracker=x']
        p1, p2 = self._logged_in(tmp_path)
        with p1, p2, patch.object(reddit_login.cffi_requests, 'get', return_value=resp):
            assert reddit_login.access_token() is None

    def test_request_token_only_for_local_requests(self, tmp_path):
        from reddit import login as reddit_login
        p1, p2 = self._logged_in(tmp_path)
        with p1, p2, patch.object(reddit_login, 'access_token', return_value='T'):
            with app.test_request_context('/', environ_base=self.LOCAL):
                assert reddit_login.request_token() == 'T'
            with app.test_request_context('/', environ_base={'REMOTE_ADDR': '10.0.0.5'}):
                assert reddit_login.request_token() is None
            with app.test_request_context('/', environ_base=self.LOCAL, headers={'X-Forwarded-For': '1.2.3.4'}):
                assert reddit_login.request_token() is None
            assert reddit_login.request_token() is None   # no request context (e.g. background thread)

    def test_reddit_get_uses_bearer_token_against_oauth_host(self):
        with patch.object(reddit_client, 'USER_TOKEN_PROVIDER', lambda: 'T'), \
             patch.object(reddit_client.cffi_requests, 'get', return_value=MagicMock(status_code=200)) as g:
            reddit_client.reddit_get('https://www.reddit.com/r/test/new.json', params={'a': 1}, timeout=5)
        assert g.call_args.args[0] == 'https://oauth.reddit.com/r/test/new.json'
        assert g.call_args.kwargs['headers']['Authorization'] == 'Bearer T'
        assert g.call_args.kwargs['params'] == {'a': 1}

    def test_account_reads_bypass_and_never_populate_shared_cache(self, tmp_path):
        from routes import home
        from reddit import login as reddit_login
        p1, p2 = self._logged_in(tmp_path)
        with p1, p2, patch.object(home, 'fetch_frontpage', return_value={'posts': [], 'after': None}), \
             patch.object(reddit_login, 'access_token', return_value='T'):
            r = app.test_client().get('/api/home?sort=hot', environ_base=self.LOCAL, headers=self.SAME)
        assert r.headers['Cache-Control'] == 'private, no-store'

    def test_parallel_propagates_request_context(self):
        with app.test_request_context('/x?y=1'):
            from flask import request
            assert helpers.parallel(lambda: request.args.get('y'))[0] == '1'


class TestVoting:
    LOCAL = {'REMOTE_ADDR': '127.0.0.1'}
    SAME = {'Sec-Fetch-Site': 'same-origin'}

    def _login(self, tmp_path):
        from reddit import login as reddit_login
        store = tmp_path / 'l.json'
        store.write_text(json.dumps({'username': 'someone', 'cookies': 'reddit_session=abc'}))
        return (patch.object(reddit_login, 'ENABLED', True), patch.object(reddit_login, 'STORE_PATH', str(store)),
                patch.object(reddit_login, 'access_token', return_value='T'))

    def test_vote_posts_to_reddit_as_account(self, tmp_path):
        from reddit import actions as reddit_actions
        a, b, c = self._login(tmp_path)
        resp = MagicMock(ok=True, status_code=200)
        resp.json.return_value = {}
        with a, b, c, patch.object(reddit_actions.cffi_requests, 'post', return_value=resp) as post:
            r = app.test_client().post('/api/vote', json={'id': 't3_abc', 'dir': 1},
                                       environ_base=self.LOCAL, headers=self.SAME)
        assert r.status_code == 200 and r.get_json() == {'ok': True}
        assert post.call_args.args[0] == 'https://oauth.reddit.com/api/vote'
        assert post.call_args.kwargs['data']['id'] == 't3_abc' and post.call_args.kwargs['data']['dir'] == 1
        assert post.call_args.kwargs['headers']['Authorization'] == 'Bearer T'

    def test_vote_hidden_unless_local_and_logged_in(self, tmp_path):
        a, b, c = self._login(tmp_path)
        with a, b, c:
            cl = app.test_client()
            assert cl.post('/api/vote', json={'id': 't3_abc', 'dir': 1}, environ_base={'REMOTE_ADDR': '10.0.0.5'},
                           headers=self.SAME).status_code == 404
            assert cl.post('/api/vote', json={'id': 't3_abc', 'dir': 1}, environ_base=self.LOCAL,
                           headers={**self.SAME, 'X-Forwarded-For': '1.1.1.1'}).status_code == 404
        assert app.test_client().post('/api/vote', json={'id': 't3_abc', 'dir': 1}, environ_base=self.LOCAL,
                                      headers=self.SAME).status_code == 404   # login disabled

    def test_vote_rejects_cross_site_and_bad_input(self, tmp_path):
        a, b, c = self._login(tmp_path)
        with a, b, c:
            cl = app.test_client()
            assert cl.post('/api/vote', json={'id': 't3_abc', 'dir': 1}, environ_base=self.LOCAL,
                           headers={'Sec-Fetch-Site': 'cross-site'}).status_code == 403
            for bad in ({'id': 't2_abc', 'dir': 1}, {'id': 't3_abc', 'dir': 5}, {'id': '../x', 'dir': 1}):
                assert cl.post('/api/vote', json=bad, environ_base=self.LOCAL, headers=self.SAME).status_code == 400

    def test_reddit_errors_are_reported(self, tmp_path):
        from reddit import actions as reddit_actions
        a, b, c = self._login(tmp_path)
        resp = MagicMock(ok=False, status_code=429)
        with a, b, c, patch.object(reddit_actions.cffi_requests, 'post', return_value=resp):
            r = app.test_client().post('/api/vote', json={'id': 't3_abc', 'dir': 1}, environ_base=self.LOCAL, headers=self.SAME)
        assert r.status_code == 429 and 'rate limiting' in r.get_json()['error']

    def test_noscript_form_vote_redirects_back_and_buttons_render_only_when_logged_in(self, tmp_path):
        from reddit import actions as reddit_actions
        from routes import page_data
        a, b, c = self._login(tmp_path)
        resp = MagicMock(ok=True, status_code=200)
        resp.json.return_value = {}
        post = {'id': 'abc', 'title': 'T', 'author': 'a', 'subreddit': 's', 'score': 3, 'upvote_ratio': 90,
                'num_comments': 0, 'created_utc': 0, 'url': 'https://x', 'likes': True}
        feed = {'posts': [post], 'after': None}
        with a, b, c, patch.object(reddit_actions.cffi_requests, 'post', return_value=resp), \
             patch.object(page_data, 'fetch_personalized_home', return_value=feed):
            cl = app.test_client()
            r = cl.post('/actions/vote', data={'id': 't3_abc', 'dir': '0', 'next': '/r/x?y=1'},
                        environ_base=self.LOCAL, headers=self.SAME)
            assert r.status_code == 302 and r.headers['Location'] == '/r/x?y=1'
            html = cl.get('/home', environ_base=self.LOCAL).get_data(as_text=True)
            assert 'action="/actions/vote"' in html and 'name="dir" value="0"' in html   # already upvoted -> clears
        with patch.object(page_data, 'fetch_frontpage', return_value=feed):
            assert 'action="/actions/vote"' not in app.test_client().get('/home').get_data(as_text=True)


class TestJoinSubreddit:
    LOCAL = {'REMOTE_ADDR': '127.0.0.1'}
    SAME = {'Sec-Fetch-Site': 'same-origin'}

    def _login(self, tmp_path):
        return TestVoting()._login(tmp_path)

    def test_join_and_leave_post_to_reddit(self, tmp_path):
        from reddit import actions as reddit_actions
        a, b, c = self._login(tmp_path)
        resp = MagicMock(ok=True, status_code=200)
        resp.json.return_value = {}
        with a, b, c, patch.object(reddit_actions.cffi_requests, 'post', return_value=resp) as post:
            cl = app.test_client()
            assert cl.post('/api/subscribe', json={'sub': 'test', 'action': 'sub'},
                           environ_base=self.LOCAL, headers=self.SAME).status_code == 200
            assert post.call_args.args[0] == 'https://oauth.reddit.com/api/subscribe'
            assert post.call_args.kwargs['data']['action'] == 'sub' and post.call_args.kwargs['data']['sr_name'] == 'test'
            cl.post('/api/subscribe', json={'sub': 'test', 'action': 'unsub'}, environ_base=self.LOCAL, headers=self.SAME)
            assert post.call_args.kwargs['data']['action'] == 'unsub'

    def test_rejects_multis_bad_input_and_non_local(self, tmp_path):
        a, b, c = self._login(tmp_path)
        with a, b, c:
            cl = app.test_client()
            for bad in ({'sub': 'a+b', 'action': 'sub'}, {'sub': 'test', 'action': 'ban'}, {'sub': '../x', 'action': 'sub'}):
                assert cl.post('/api/subscribe', json=bad, environ_base=self.LOCAL, headers=self.SAME).status_code == 400
            assert cl.post('/api/subscribe', json={'sub': 'test', 'action': 'sub'},
                           environ_base={'REMOTE_ADDR': '10.0.0.5'}, headers=self.SAME).status_code == 404

    def test_noscript_subreddit_shows_join_form_only_when_logged_in(self, tmp_path):
        from routes import page_data
        a, b, c = self._login(tmp_path)
        about = {'title': 'Test', 'description': '', 'sidebar': '', 'sidebar_html': '', 'subscribers': 1,
                 'active': 0, 'icon': '', 'state': None, 'user_is_subscriber': False}
        feed = {'posts': [], 'after': None}
        patches = (patch.object(page_data, 'fetch_feed', return_value=feed), patch.object(page_data, 'fetch_about', return_value=about),
                   patch.object(page_data, 'fetch_rules', return_value=[]),
                   patch.object(page_data, 'fetch_widgets', return_value=[]))
        from contextlib import ExitStack
        with ExitStack() as st:
            for p in patches: st.enter_context(p)
            with a, b, c:
                html = app.test_client().get('/r/test', environ_base=self.LOCAL).get_data(as_text=True)
                assert 'action="/actions/subscribe"' in html and 'value="sub"' in html and '>join<' in html
            assert 'action="/actions/subscribe"' not in app.test_client().get('/r/test').get_data(as_text=True)


class TestCommenting:
    LOCAL = {'REMOTE_ADDR': '127.0.0.1'}
    SAME = {'Sec-Fetch-Site': 'same-origin'}
    NEW = {'id': 'zzz111', 'author': 'someone', 'body': 'hello', 'body_html': '<div class="md"><p>hello</p></div>',
           'score': 1, 'created_utc': 1700000000, 'likes': True}

    def _reddit(self):
        resp = MagicMock(ok=True, status_code=200)
        resp.json.return_value = {'json': {'errors': [], 'data': {'things': [{'kind': 't1', 'data': self.NEW}]}}}
        return resp

    def test_comment_posts_and_returns_normalized_comment(self, tmp_path):
        from reddit import actions as reddit_actions
        a, b, c = TestVoting()._login(tmp_path)
        with a, b, c, patch.object(reddit_actions.cffi_requests, 'post', return_value=self._reddit()) as post:
            r = app.test_client().post('/api/comment', json={'parent': 't3_abc', 'text': '  hello  '},
                                       environ_base=self.LOCAL, headers=self.SAME)
        assert r.status_code == 200
        cm = r.get_json()['comment']
        assert cm['id'] == 'zzz111' and cm['author'] == 'someone' and cm['likes'] is True and cm['replies'] == []
        assert post.call_args.args[0] == 'https://oauth.reddit.com/api/comment'
        assert post.call_args.kwargs['data']['thing_id'] == 't3_abc' and post.call_args.kwargs['data']['text'] == 'hello'

    def test_comment_validation_and_reddit_errors(self, tmp_path):
        from reddit import actions as reddit_actions
        a, b, c = TestVoting()._login(tmp_path)
        cl = app.test_client()
        err = MagicMock(ok=True, status_code=200)
        err.json.return_value = {'json': {'errors': [['THREAD_LOCKED', 'That thread is locked.', 'parent']]}}
        with a, b, c:
            for bad in ({'parent': 't2_abc', 'text': 'x'}, {'parent': 't3_abc', 'text': '   '},
                        {'parent': 't3_abc', 'text': 'x' * 10001}):
                assert cl.post('/api/comment', json=bad, environ_base=self.LOCAL, headers=self.SAME).status_code == 400
            with patch.object(reddit_actions.cffi_requests, 'post', return_value=err):
                r = cl.post('/api/comment', json={'parent': 't3_abc', 'text': 'x'}, environ_base=self.LOCAL, headers=self.SAME)
            assert r.status_code == 400 and 'locked' in r.get_json()['error']
            assert cl.post('/api/comment', json={'parent': 't3_abc', 'text': 'x'},
                           environ_base={'REMOTE_ADDR': '10.0.0.5'}, headers=self.SAME).status_code == 404

    def test_noscript_form_comment_redirects_back(self, tmp_path):
        from reddit import actions as reddit_actions
        a, b, c = TestVoting()._login(tmp_path)
        with a, b, c, patch.object(reddit_actions.cffi_requests, 'post', return_value=self._reddit()):
            r = app.test_client().post('/actions/comment', data={'parent': 't1_abc', 'text': 'hi', 'next': '/r/x/comments/y'},
                                       environ_base=self.LOCAL, headers=self.SAME)
        assert r.status_code == 302 and r.headers['Location'] == '/r/x/comments/y'


class TestSubmitPost:
    LOCAL = {'REMOTE_ADDR': '127.0.0.1'}
    SAME = {'Sec-Fetch-Site': 'same-origin'}

    def _reddit(self, url='https://www.reddit.com/r/test/comments/abc123/hello/'):
        resp = MagicMock(ok=True, status_code=200)
        resp.json.return_value = {'json': {'errors': [], 'data': {'url': url, 'id': 'abc123', 'name': 't3_abc123'}}}
        return resp

    def test_text_post_submits_and_returns_local_path(self, tmp_path):
        from reddit import actions as reddit_actions
        a, b, c = TestVoting()._login(tmp_path)
        with a, b, c, patch.object(reddit_actions.cffi_requests, 'post', return_value=self._reddit()) as post:
            r = app.test_client().post('/api/submit', json={'sub': 'r/test', 'title': ' Hello ', 'kind': 'self', 'body': 'body'},
                                       environ_base=self.LOCAL, headers=self.SAME)
        assert r.status_code == 200 and r.get_json() == {'path': '/r/test/comments/abc123/hello/'}
        d = post.call_args.kwargs['data']
        assert post.call_args.args[0] == 'https://oauth.reddit.com/api/submit'
        assert (d['sr'], d['title'], d['kind'], d['text']) == ('test', 'Hello', 'self', 'body')

    def test_link_post_needs_a_url(self, tmp_path):
        from reddit import actions as reddit_actions
        a, b, c = TestVoting()._login(tmp_path)
        cl = app.test_client()
        with a, b, c, patch.object(reddit_actions.cffi_requests, 'post', return_value=self._reddit()) as post:
            bad = cl.post('/api/submit', json={'sub': 'test', 'title': 't', 'kind': 'link', 'body': 'not a url'},
                          environ_base=self.LOCAL, headers=self.SAME)
            ok = cl.post('/api/submit', json={'sub': 'test', 'title': 't', 'kind': 'link', 'body': 'https://example.com/x'},
                         environ_base=self.LOCAL, headers=self.SAME)
        assert bad.status_code == 400 and ok.status_code == 200
        assert post.call_args.kwargs['data']['kind'] == 'link' and post.call_args.kwargs['data']['url'] == 'https://example.com/x'

    def test_validation_and_local_only(self, tmp_path):
        a, b, c = TestVoting()._login(tmp_path)
        cl = app.test_client()
        with a, b, c:
            for bad in ({'sub': 'a+b', 'title': 't', 'kind': 'self'}, {'sub': '', 'title': 't', 'kind': 'self'},
                        {'sub': 'test', 'title': '', 'kind': 'self'}, {'sub': 'test', 'title': 'x' * 301, 'kind': 'self'},
                        {'sub': 'test', 'title': 't', 'kind': 'poll'}):
                assert cl.post('/api/submit', json=bad, environ_base=self.LOCAL, headers=self.SAME).status_code == 400
            assert cl.post('/api/submit', json={'sub': 'test', 'title': 't', 'kind': 'self'},
                           environ_base={'REMOTE_ADDR': '10.0.0.5'}, headers=self.SAME).status_code == 404
            assert cl.get('/submit', environ_base={'REMOTE_ADDR': '10.0.0.5'}).status_code == 404
        assert app.test_client().get('/submit', environ_base=self.LOCAL).status_code == 404   # login disabled

    def test_noscript_form_redirects_and_redisplays_errors(self, tmp_path):
        from reddit import actions as reddit_actions
        a, b, c = TestVoting()._login(tmp_path)
        locked = MagicMock(ok=True, status_code=200)
        locked.json.return_value = {'json': {'errors': [['SUBREDDIT_NOTALLOWED', 'You are not allowed to post there.', 'sr']]}}
        with a, b, c:
            cl = app.test_client()
            assert 'action="/submit"' in cl.get('/submit?sub=test', environ_base=self.LOCAL).get_data(as_text=True)
            with patch.object(reddit_actions.cffi_requests, 'post', return_value=self._reddit()):
                r = cl.post('/submit', data={'sub': 'test', 'title': 'T', 'kind': 'self', 'body': ''}, environ_base=self.LOCAL, headers=self.SAME)
                assert r.status_code == 302 and r.headers['Location'] == '/r/test/comments/abc123/hello/'
            with patch.object(reddit_actions.cffi_requests, 'post', return_value=locked):
                r = cl.post('/submit', data={'sub': 'test', 'title': 'Keep me', 'kind': 'self', 'body': ''}, environ_base=self.LOCAL, headers=self.SAME)
                html = r.get_data(as_text=True)
                assert r.status_code == 400 and 'not allowed to post there' in html and 'Keep me' in html


class TestSubscribedFeed:
    LOCAL = {'REMOTE_ADDR': '127.0.0.1'}
    SAME = {'Sec-Fetch-Site': 'same-origin'}

    def test_subscriptions_lists_all_pages_sorted(self, tmp_path):
        from routes import home
        a, b, c = TestVoting()._login(tmp_path)
        page = lambda names, after: MockResponse({'data': {'children': [{'data': {'display_name': n}} for n in names], 'after': after}})
        with a, b, c, patch.object(home, 'reddit_get', side_effect=[page(['zeta', 'Alpha'], 't5_x'), page(['beta'], None)]) as g:
            r = app.test_client().get('/api/subscriptions', environ_base=self.LOCAL, headers=self.SAME)
        assert r.get_json() == {'subs': ['Alpha', 'beta', 'zeta']}
        assert g.call_args_list[1].kwargs['params']['after'] == 't5_x'
        assert r.headers['Cache-Control'] == 'private, no-store'

    def test_subscribed_feed_is_the_account_front_page(self, tmp_path):
        from routes import home
        a, b, c = TestVoting()._login(tmp_path)
        with a, b, c, patch.object(home, 'fetch_frontpage', return_value={'posts': [], 'after': None}) as f:
            r = app.test_client().get('/api/subscribed?sort=new&after=t3_x', environ_base=self.LOCAL, headers=self.SAME)
        assert r.status_code == 200 and f.call_args.args == ('new', '', 't3_x')

    def test_account_only(self, tmp_path):
        a, b, c = TestVoting()._login(tmp_path)
        cl = app.test_client()
        for path in ('/api/subscriptions', '/api/subscribed'):
            assert cl.get(path, environ_base=self.LOCAL, headers=self.SAME).status_code == 404   # login off
            with a, b, c:
                assert cl.get(path, environ_base={'REMOTE_ADDR': '10.0.0.5'}, headers=self.SAME).status_code == 404

    def test_noscript_subscribed_page(self, tmp_path):
        from routes import page_data
        a, b, c = TestVoting()._login(tmp_path)
        post = {'id': 'abc', 'title': 'Hello there', 'author': 'a', 'subreddit': 's', 'score': 3, 'upvote_ratio': 90,
                'num_comments': 0, 'created_utc': 0, 'url': 'https://x'}
        with a, b, c, patch.object(page_data, 'fetch_subscriptions', return_value=['s']), \
             patch.object(page_data, 'fetch_frontpage', return_value={'posts': [post], 'after': 't3_n'}):
            html = app.test_client().get('/subscribed', environ_base=self.LOCAL).get_data(as_text=True)
        assert 'Hello there' in html and 'href="/subscribed/hot?after=t3_n"' in html
        with a, b, c, patch.object(page_data, 'fetch_subscriptions', return_value=[]):
            assert "haven&#39;t joined any" in app.test_client().get('/subscribed', environ_base=self.LOCAL).get_data(as_text=True)
        assert 'JavaScript' in app.test_client().get('/subscribed').get_data(as_text=True)   # public: unchanged


class TestMediaAndFlair:
    LOCAL = {'REMOTE_ADDR': '127.0.0.1'}
    SAME = {'Sec-Fetch-Site': 'same-origin'}
    UP = 'https://reddit-uploaded-media.s3-accelerate.amazonaws.com/'
    VID = 'https://reddit-uploaded-video.s3-accelerate.amazonaws.com/'

    def _lease(self, asset='abc123xyz'):
        r = MagicMock(ok=True, status_code=200)
        r.json.return_value = {'args': {'action': '//reddit-uploaded-media.s3-accelerate.amazonaws.com',
                                        'fields': [{'name': 'key', 'value': asset}, {'name': 'acl', 'value': 'private'}]},
                               'asset': {'asset_id': asset}}
        return r

    def _ok(self, body=None):
        r = MagicMock(ok=True, status_code=200)
        r.json.return_value = body if body is not None else {}
        return r

    def test_upload_image_returns_asset_and_url(self, tmp_path):
        import io
        from reddit import actions as reddit_actions, media as reddit_media
        a, b, c = TestVoting()._login(tmp_path)
        with a, b, c, patch.object(reddit_actions.cffi_requests, 'post', return_value=self._lease()) as lease, \
             patch.object(reddit_media.SESSION, 'post', return_value=MagicMock(status_code=201)) as s3, \
             patch.object(reddit_media, 'CurlMime') as mime:
            r = app.test_client().post('/api/upload', data={'file': (io.BytesIO(b'\x89PNG data'), 'pic.png', 'image/png')},
                                       content_type='multipart/form-data', environ_base=self.LOCAL, headers=self.SAME)
        assert r.status_code == 200
        assert r.get_json() == {'asset_id': 'abc123xyz', 'url': self.UP + 'abc123xyz', 'type': 'image'}
        assert lease.call_args.args[0] == 'https://oauth.reddit.com/api/media/asset.json'
        assert s3.call_args.args[0] == 'https://reddit-uploaded-media.s3-accelerate.amazonaws.com'
        mime.return_value.addpart.assert_any_call('key', data=b'abc123xyz')
        assert s3.call_args.kwargs['multipart'] is mime.return_value

    def test_upload_rejects_bad_types_and_non_local(self, tmp_path):
        import io
        a, b, c = TestVoting()._login(tmp_path)
        with a, b, c:
            cl = app.test_client()
            r = cl.post('/api/upload', data={'file': (io.BytesIO(b'x'), 'a.exe', 'application/x-msdownload')},
                        content_type='multipart/form-data', environ_base=self.LOCAL, headers=self.SAME)
            assert r.status_code == 415
            assert cl.post('/api/upload', environ_base=self.LOCAL, headers=self.SAME).status_code == 400
            assert cl.post('/api/upload', data={'file': (io.BytesIO(b'x'), 'a.png', 'image/png')}, content_type='multipart/form-data',
                           environ_base={'REMOTE_ADDR': '10.0.0.5'}, headers=self.SAME).status_code == 404

    def test_video_upload_also_uploads_a_poster_frame(self, tmp_path):
        import io
        from reddit import actions as reddit_actions, media as reddit_media
        a, b, c = TestVoting()._login(tmp_path)
        with a, b, c, patch.object(reddit_actions.cffi_requests, 'post', side_effect=[self._lease('vid111'), self._lease('pos222')]), \
             patch.object(reddit_media.SESSION, 'post', return_value=MagicMock(status_code=201)), \
             patch.object(reddit_media, 'video_poster', return_value=b'jpegbytes'):
            r = app.test_client().post('/api/upload', data={'file': (io.BytesIO(b'mp4'), 'clip.mp4', 'video/mp4')},
                                       content_type='multipart/form-data', environ_base=self.LOCAL, headers=self.SAME)
        j = r.get_json()
        assert j['type'] == 'video' and j['asset_id'] == 'vid111' and j['poster_url'].endswith('/pos222')

    def test_flairs_lookup_hides_mod_only_and_reports_required(self, tmp_path):
        from routes import posting
        a, b, c = TestVoting()._login(tmp_path)
        flairs = MockResponse([{'id': 'aaaaaaaa-1', 'text': 'News', 'text_editable': False},
                               {'id': 'bbbbbbbb-2', 'text': 'Mods', 'mod_only': True},
                               {'id': 'cccccccc-3', 'text': '', 'text_editable': True}])
        reqs = MockResponse({'is_flair_required': True})
        with a, b, c, patch.object(posting, 'reddit_get', side_effect=[flairs, reqs]):
            r = app.test_client().get('/api/r/test/flairs', environ_base=self.LOCAL, headers=self.SAME)
        j = r.get_json()
        assert [f['text'] for f in j['flairs']] == ['News', ''] and j['flairs'][1]['editable'] and j['required'] is True

    def test_flairs_lookup_survives_a_non_list_reply(self, tmp_path):
        from routes import posting
        a, b, c = TestVoting()._login(tmp_path)
        with a, b, c, patch.object(posting, 'reddit_get', return_value=MockResponse({'error': 'x'})):
            r = app.test_client().get('/api/r/test/flairs', environ_base=self.LOCAL, headers=self.SAME)
        assert r.status_code == 502

    def test_submit_with_flair_and_each_media_kind(self, tmp_path):
        from reddit import actions as reddit_actions
        a, b, c = TestVoting()._login(tmp_path)
        img = {'asset_id': 'img111', 'url': self.UP + 'img111'}
        img2 = {'asset_id': 'img222', 'url': self.UP + 'img222'}
        vid = {'asset_id': 'vid111', 'url': self.VID + 'vid111', 'poster_url': self.UP + 'pos111'}
        gallery_ok = self._ok({'json': {'errors': [], 'data': {'url': 'https://www.reddit.com/r/test/comments/g1/x/'}}})
        posted = self._ok({'json': {'errors': [], 'data': {'websocket_url': 'wss://x'}}})
        found = self._ok({'data': {'children': [{'data': {'title': 'T', 'created_utc': 4102444800, 'permalink': '/r/test/comments/m1/t/'}}]}})
        cl = app.test_client()
        with a, b, c, patch.object(reddit_actions.time, 'sleep'), patch.object(reddit_actions, 'reddit_get', return_value=found), \
             patch.object(reddit_actions.time, 'time', return_value=4102444800):
            with patch.object(reddit_actions.cffi_requests, 'post', return_value=gallery_ok) as post:
                r = cl.post('/api/submit', json={'sub': 'test', 'title': 'T', 'kind': 'gallery', 'media': [img, img2],
                            'flair_id': 'aaaaaaaa-1', 'flair_text': 'Custom'}, environ_base=self.LOCAL, headers=self.SAME)
                assert r.get_json() == {'path': '/r/test/comments/g1/x/'}
                assert post.call_args.args[0].endswith('/api/submit_gallery_post.json')
                sent = post.call_args.kwargs['json']
                assert [i['media_id'] for i in sent['items']] == ['img111', 'img222'] and sent['flair_id'] == 'aaaaaaaa-1' and sent['flair_text'] == 'Custom'
            with patch.object(reddit_actions.cffi_requests, 'post', return_value=posted) as post:
                r = cl.post('/api/submit', json={'sub': 'test', 'title': 'T', 'kind': 'image', 'media': [img]}, environ_base=self.LOCAL, headers=self.SAME)
                assert r.get_json() == {'path': '/r/test/comments/m1/t/'} and post.call_args.kwargs['data']['kind'] == 'image'
                r = cl.post('/api/submit', json={'sub': 'test', 'title': 'T', 'kind': 'video', 'media': [vid]}, environ_base=self.LOCAL, headers=self.SAME)
                assert r.status_code == 200 and post.call_args.kwargs['data']['video_poster_url'] == self.UP + 'pos111'

    def test_submit_media_validation(self, tmp_path):
        a, b, c = TestVoting()._login(tmp_path)
        good = {'asset_id': 'img111', 'url': self.UP + 'img111'}
        bad_url = {'asset_id': 'img111', 'url': 'https://evil.example/x.png'}
        cl = app.test_client()
        with a, b, c:
            for body in ({'kind': 'gallery', 'media': [good]}, {'kind': 'image', 'media': [bad_url]}, {'kind': 'image', 'media': []},
                         {'kind': 'video', 'media': [good]}, {'kind': 'gallery', 'media': [good] * 21},
                         {'kind': 'self', 'media': [], 'flair_id': 'not a flair!'}):
                r = cl.post('/api/submit', json={'sub': 'test', 'title': 'T', **body}, environ_base=self.LOCAL, headers=self.SAME)
                assert r.status_code == 400, body

    def test_comment_with_image_uses_richtext(self, tmp_path):
        from reddit import actions as reddit_actions
        a, b, c = TestVoting()._login(tmp_path)
        made = self._ok({'json': {'errors': [], 'data': {'things': [{'data': {'id': 'c1', 'name': 't1_c1', 'author': 'me', 'body': 'x',
                                                                              'body_html': '', 'score': 1, 'created_utc': 0}}]}}})
        with a, b, c, patch.object(reddit_actions.cffi_requests, 'post', return_value=made) as post:
            r = app.test_client().post('/api/comment', json={'parent': 't3_abc', 'text': 'look', 'media_id': 'img111'},
                                       environ_base=self.LOCAL, headers=self.SAME)
            assert r.status_code == 200
            import json as _json
            doc = _json.loads(post.call_args.kwargs['data']['richtext_json'])['document']
            assert doc[0]['c'][0]['t'] == 'look' and doc[-1] == {'e': 'img', 'id': 'img111', 'c': ''}
            assert 'text' not in post.call_args.kwargs['data']
            r = app.test_client().post('/api/comment', json={'parent': 't3_abc', 'text': '', 'media_id': 'img111'}, environ_base=self.LOCAL, headers=self.SAME)
            assert r.status_code == 200                                    # an image alone is enough
            r = app.test_client().post('/api/comment', json={'parent': 't3_abc', 'text': '', 'media_id': 'bad id'}, environ_base=self.LOCAL, headers=self.SAME)
            assert r.status_code == 400

    def test_noscript_form_uploads_attached_file_then_posts(self, tmp_path):
        import io
        from reddit import actions as reddit_actions, media as reddit_media
        a, b, c = TestVoting()._login(tmp_path)
        posted = self._ok({'json': {'errors': [], 'data': {'websocket_url': 'wss://x'}}})
        found = self._ok({'data': {'children': [{'data': {'title': 'Pic', 'created_utc': 4102444800, 'permalink': '/r/test/comments/m1/pic/'}}]}})
        with a, b, c, patch.object(reddit_actions.time, 'sleep'), patch.object(reddit_actions, 'reddit_get', return_value=found), \
             patch.object(reddit_actions.time, 'time', return_value=4102444800), \
             patch.object(reddit_actions.cffi_requests, 'post', side_effect=[self._lease('img111'), posted]) as post, \
             patch.object(reddit_media.SESSION, 'post', return_value=MagicMock(status_code=201)):
            r = app.test_client().post('/submit', data={'sub': 'test', 'title': 'Pic', 'kind': 'self', 'body': '',
                                                        'files': (io.BytesIO(b'png'), 'p.png', 'image/png')},
                                       content_type='multipart/form-data', environ_base=self.LOCAL, headers=self.SAME)
        assert r.status_code == 302 and r.headers['Location'] == '/r/test/comments/m1/pic/'
        assert post.call_args.kwargs['data']['kind'] == 'image'

    def test_noscript_form_lists_flairs(self, tmp_path):
        from routes import posting
        a, b, c = TestVoting()._login(tmp_path)
        with a, b, c, patch.object(posting, 'fetch_flairs', return_value={'flairs': [{'id': 'aaaaaaaa-1', 'text': 'News', 'editable': False}], 'required': True}):
            html = app.test_client().get('/submit?sub=test&title=Keep', environ_base=self.LOCAL).get_data(as_text=True)
        assert 'value="aaaaaaaa-1"' in html and 'required' in html and 'No flair' not in html and 'value="Keep"' in html and 'enctype="multipart/form-data"' in html


class TestImageCommentFinishes:
    def test_placeholder_replaced_by_processed_comment(self):
        from reddit import actions as reddit_actions
        placeholder = {'name': 't1_c1', 'body': 'hi\n\n*Processing img abc...*'}
        done = MockResponse({'data': {'children': [{'data': {'name': 't1_c1', 'body': 'hi\n\nhttps://preview.redd.it/abc.png'}}]}})
        with patch.object(reddit_actions.time, 'sleep'), patch.object(reddit_actions, 'reddit_get', side_effect=[MockResponse({'data': {'children': []}}), done]):
            out = reddit_actions._finished_comment(placeholder)
        assert 'preview.redd.it' in out['body'] and out['likes'] is True

    def test_gives_up_but_still_returns_the_comment(self):
        from reddit import actions as reddit_actions
        placeholder = {'name': 't1_c1', 'body': '*Processing img abc...*'}
        with patch.object(reddit_actions.time, 'sleep'), patch.object(reddit_actions, 'reddit_get', return_value=MockResponse({'data': {'children': []}})):
            assert reddit_actions._finished_comment(placeholder, tries=3) == placeholder


class TestAccountPage:
    LOCAL, SAME = TestVoting.LOCAL, TestVoting.SAME

    def _ok(self, body=None):
        resp = MagicMock(ok=True, status_code=200)
        resp.json.return_value = body or {}
        return resp

    def test_edit_and_delete_post_to_reddit(self, tmp_path):
        from reddit import actions as reddit_actions
        a, b, c = TestVoting()._login(tmp_path)
        with a, b, c, patch.object(reddit_actions.cffi_requests, 'post', return_value=self._ok()) as post:
            cl = app.test_client()
            assert cl.post('/api/account/edit', json={'id': 't1_abc', 'text': ' new '}, environ_base=self.LOCAL, headers=self.SAME).status_code == 200
            assert post.call_args.args[0] == 'https://oauth.reddit.com/api/editusertext'
            assert post.call_args.kwargs['data']['thing_id'] == 't1_abc' and post.call_args.kwargs['data']['text'] == 'new'
            assert cl.post('/api/account/delete', json={'id': 't3_abc'}, environ_base=self.LOCAL, headers=self.SAME).status_code == 200
            assert post.call_args.args[0] == 'https://oauth.reddit.com/api/del'
            for bad in ({'id': 't5_abc', 'text': 'x'}, {'id': 't1_abc', 'text': ' '}):
                assert cl.post('/api/account/edit', json=bad, environ_base=self.LOCAL, headers=self.SAME).status_code == 400

    def test_only_for_local_logged_in_requests(self, tmp_path):
        a, b, c = TestVoting()._login(tmp_path)
        with a, b, c:
            cl = app.test_client()
            for path in ('/api/account', '/api/account/posts', '/account'):
                assert cl.get(path, environ_base={'REMOTE_ADDR': '10.0.0.5'}, headers=self.SAME).status_code == 404
            assert cl.post('/api/account/delete', json={'id': 't3_abc'}, environ_base=self.LOCAL,
                           headers={'Sec-Fetch-Site': 'cross-site'}).status_code == 403
        assert app.test_client().get('/account', environ_base=self.LOCAL).status_code == 404   # login disabled

    def test_avatar_upload_and_removal(self, tmp_path):
        import io
        from reddit import actions as reddit_actions
        a, b, c = TestVoting()._login(tmp_path)
        with a, b, c, patch.object(reddit_actions.cffi_requests, 'post', return_value=self._ok({'errors': []})) as post:
            cl = app.test_client()
            r = cl.post('/api/account/avatar', data={'file': (io.BytesIO(b'png'), 'me.png', 'image/png')},
                        environ_base=self.LOCAL, headers=self.SAME)
            assert r.status_code == 200 and post.call_args.args[0] == 'https://oauth.reddit.com/r/u_someone/api/upload_sr_img'
            assert post.call_args.kwargs['data']['upload_type'] == 'icon' and post.call_args.kwargs['multipart'] is not None
            r = cl.post('/api/account/avatar', data={'file': (io.BytesIO(b'gif'), 'me.gif', 'image/gif')},
                        environ_base=self.LOCAL, headers=self.SAME)
            assert r.status_code == 415
            assert cl.post('/api/account/avatar/remove', environ_base=self.LOCAL, headers=self.SAME).status_code == 200
            assert post.call_args.args[0].endswith('/r/u_someone/api/delete_sr_icon')

    def test_page_lists_items_with_full_post_text(self, tmp_path):
        from routes import page_data
        a, b, c = TestVoting()._login(tmp_path)
        posts = {'posts': [{'id': 'p1', 'title': 'Mine', 'subreddit': 'test', 'score': 3, 'num_comments': 1,
                            'created_utc': 0, 'is_self': True, 'selftext': 'cut…'}], 'after': None}
        with a, b, c, patch.object(page_data, 'fetch_user_about', return_value={'name': 'someone', 'icon': '', 'karma_post': 1,
                                                                                 'karma_comment': 2, 'created_utc': 0}), \
                patch.object(page_data, 'fetch_user_posts', return_value=posts), \
                patch.object(page_data, 'fetch_full_texts', return_value={'t3_p1': 'the whole text'}):
            html = app.test_client().get('/account', environ_base=self.LOCAL).get_data(as_text=True)
        assert 'Mine' in html and 'the whole text' in html and 'value="t3_p1"' in html and '/auth/reddit/logout' in html


class TestGqlHashes:
    @staticmethod
    def _apk(tmp_path, loads):
        """A tiny APK whose one dex class loads the strings at indexes `loads` of
        ["PostComments", <64-hex>, "other"] via const-string."""
        import struct
        import zipfile
        strings = [b"PostComments", b"a" * 64, b"other"]
        insns = [x for idx in loads for x in (0x001A, idx)] + [0x000E]
        code = struct.pack("<HHHHII", 1, 0, 0, 0, 0, len(insns)) + struct.pack(f"<{len(insns)}H", *insns)
        uleb = lambda n: bytes([n]) if n < 0x80 else bytes([n & 0x7F | 0x80, n >> 7])
        str_ids_off = 0x70
        class_defs_off = str_ids_off + 4 * len(strings)
        blob_off = class_defs_off + 32
        blobs, str_offs = b"", []
        for st in strings:
            str_offs.append(blob_off + len(blobs))
            blobs += bytes([len(st)]) + st + b"\0"
        class_data_off = blob_off + len(blobs)
        # class_data_item: no fields, one direct method (idx_diff, access, code_off as uleb128)
        class_data = bytes([0, 0, 1, 0, 0, 0]) + uleb(class_data_off + 8)
        class_data = bytes([0, 0, 1, 0, 0, 0]) + uleb(class_data_off + len(class_data))
        class_def = struct.pack("<8I", 0, 0, 0, 0, 0, 0, class_data_off, 0)
        dex = bytearray(0x70) + b"".join(struct.pack("<I", o) for o in str_offs) + class_def + blobs
        dex += class_data + code
        struct.pack_into("<II", dex, 0x38, len(strings), str_ids_off)
        struct.pack_into("<II", dex, 0x60, 1, class_defs_off)
        apk = tmp_path / "a.apk"
        with zipfile.ZipFile(apk, "w") as z:
            z.writestr("classes2.dex", bytes(dex))
        return apk

    def test_update_script_finds_hash_in_class_that_loads_operation_name(self, tmp_path):
        from scripts import update_gql_hash
        assert update_gql_hash.find_hash([self._apk(tmp_path, [0, 1])], "PostComments") == "a" * 64
        assert update_gql_hash.find_hash([self._apk(tmp_path, [0, 1])], "Missing") is None

    def test_update_script_ignores_class_without_operation_name(self, tmp_path):
        from scripts import update_gql_hash
        assert update_gql_hash.find_hash([self._apk(tmp_path, [1, 2])], "PostComments") is None

    def test_update_script_keeps_existing_hash_when_one_operation_is_missing(self, tmp_path, capsys):
        from scripts import update_gql_hash
        hashes_file = tmp_path / "gql_hashes.json"
        hashes_file.write_text(json.dumps({"PostComments": "a" * 64, "SubmittedComments": "b" * 64}) + "\n")
        with patch.object(update_gql_hash, "HASHES_FILE", hashes_file), \
                patch.object(update_gql_hash, "find_hash", side_effect=["c" * 64, None]):
            assert update_gql_hash.main(["dummy.apk"]) == 0
        assert json.loads(hashes_file.read_text()) == {"PostComments": "c" * 64, "SubmittedComments": "b" * 64}
        assert "SubmittedComments: no unique hash found" in capsys.readouterr().err

    def test_update_script_fails_only_when_no_hashes_are_found(self, tmp_path):
        from scripts import update_gql_hash
        hashes_file = tmp_path / "gql_hashes.json"
        hashes_file.write_text(json.dumps({"PostComments": "a" * 64}) + "\n")
        with patch.object(update_gql_hash, "HASHES_FILE", hashes_file), \
                patch.object(update_gql_hash, "find_hash", return_value=None):
            assert update_gql_hash.main(["dummy.apk"]) == 1
        assert json.loads(hashes_file.read_text()) == {"PostComments": "a" * 64}

    def test_refresh_adopts_valid_hash_from_github(self):
        from gql import client as gql_client
        fresh = {"PostComments": "c" * 64}
        with patch.object(gql_client, "_hashes", {"PostComments": "d" * 64}), \
                patch.object(gql_client, "_last_refresh", 0.0), \
                patch.object(gql_client.SESSION, "get", return_value=MockResponse(fresh)):
            assert gql_client._refresh_hashes() is True
            assert gql_client._hashes["PostComments"] == "c" * 64

    def test_refresh_rejects_malformed_hashes(self):
        from gql import client as gql_client
        with patch.object(gql_client, "_hashes", {"PostComments": "d" * 64}), \
                patch.object(gql_client, "_last_refresh", 0.0), \
                patch.object(gql_client.SESSION, "get", return_value=MockResponse({"PostComments": "nope"})):
            assert gql_client._refresh_hashes() is False
            assert gql_client._hashes["PostComments"] == "d" * 64

    def test_failure_dispatches_hash_workflow_once_when_token_set(self, monkeypatch):
        from gql import client as gql_client
        monkeypatch.setenv("GITHUB_DISPATCH_TOKEN", "tok")
        monkeypatch.setattr(gql_client, "_last_dispatch", 0.0)
        monkeypatch.setattr(gql_client.threading, "Thread",
                            lambda target, daemon: type("T", (), {"start": staticmethod(target)})())
        with patch.object(gql_client.SESSION, "post", return_value=MockResponse({}, status_code=204)) as post:
            gql_client._dispatch_workflow()
            gql_client._dispatch_workflow()   # throttled
        assert post.call_count == 1
        assert post.call_args.kwargs["headers"]["Authorization"] == "Bearer tok"

    def test_failure_without_token_dispatches_nothing(self, monkeypatch):
        from gql import client as gql_client
        monkeypatch.delenv("GITHUB_DISPATCH_TOKEN", raising=False)
        monkeypatch.setattr(gql_client, "_last_dispatch", 0.0)
        with patch.object(gql_client.SESSION, "post") as post:
            gql_client._dispatch_workflow()
        post.assert_not_called()


class TestGqlCommentScores:
    def _node(self, **kw):
        return {"id": "t1_abc", "score": 42, "voteState": "NONE", "content": {"markdown": "hi"}, **kw}

    def test_score_and_vote_state_map_to_rest_fields(self):
        from gql import client as gql_client
        assert gql_client._comment(self._node(), 0)["score"] == 42
        assert gql_client._comment(self._node(voteState="UPVOTE"), 0)["likes"] is True
        assert gql_client._comment(self._node(voteState="DOWNVOTE"), 0)["likes"] is False
        assert gql_client._comment(self._node(), 0)["likes"] is None

    def test_missing_score_is_zero(self):
        from gql import client as gql_client
        assert gql_client._comment(self._node(score=None), 0)["score"] == 0

    def test_gql_app_account_is_a_bot(self):
        from gql import client as gql_client
        app_node = self._node(authorInfo={"name": "flair-helper", "accountType": "APP"})
        assert gql_client._comment(app_node, 0)["is_bot"] is True
        assert gql_client._comment(self._node(), 0)["is_bot"] is False

    def test_hidden_score_flag(self):
        from gql import client as gql_client
        assert gql_client._comment(self._node(isScoreHidden=True), 0)["score_hidden"] is True
        assert gql_client._comment(self._node(), 0)["score_hidden"] is False
        assert comments_routes._parse_comment_fields({"id": "a", "score_hidden": True})["score_hidden"] is True
        assert comments_routes._parse_comment_fields({"id": "a"})["score_hidden"] is False


# ── /healthz ──────────────────────────────────────────────────────────────────

def test_healthz_reports_state_without_secrets():
    r = app.test_client().get("/healthz")
    assert r.status_code == 200
    d = r.get_json()
    assert d["status"] == "ok"
    assert set(d) == {"status", "reasons", "warnings", "uptime_secs", "version", "build", "commit", "python",
                      "oauth", "waf", "gql", "parsed", "cache"}
    assert d["reasons"] == [] and isinstance(d["oauth"]["tokens"], list)
    assert set(d["waf"]) == {"cooling", "cooldown_secs_left", "blocked_endpoints"}
    assert d["cache"]["backend"] == "memory"
    assert r.headers["Cache-Control"] == "no-store"


def test_healthz_degraded_when_every_token_expired():
    import time
    with patch.object(reddit_client, "REDDIT_OAUTH", True), \
         patch.object(reddit_client, "_device_pool", [MagicMock(token="t", expires_at=time.time() - 5, acquired_at=1.0)]):
        r = app.test_client().get("/healthz")
    assert r.status_code == 503
    assert r.get_json()["status"] == "degraded"
    assert r.get_json()["reasons"] == ["no valid OAuth tokens"]


class TestFeedTimeDefault:
    def test_top_and_controversial_default_to_configured_time(self):
        assert helpers.feed_time("top", "") == config.DEFAULT_SETTINGS["subTime"]
        assert helpers.feed_time("controversial", "bogus") == config.DEFAULT_SETTINGS["subTime"]
        assert helpers.feed_time("top", "week") == "week"
        assert helpers.feed_time("hot", "") == ""

    @patch.object(reddit_client.SESSION, "get")
    def test_missing_t_is_sent_as_default(self, mock_get, client):
        mock_get.return_value = _session_get({"data": {"children": [], "after": None}})
        client.get("/api/r/python?sort=top")
        assert mock_get.call_args.kwargs["params"]["t"] == config.DEFAULT_SETTINGS["subTime"]
