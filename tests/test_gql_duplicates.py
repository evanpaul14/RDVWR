"""The duplicates page's GraphQL source: a search for the post's link (gql/duplicates.py)."""
from unittest.mock import patch
import pytest
from core.helpers import UpstreamError
from gql.duplicates import fetch_gql_duplicates, link_key
from reddit import client as reddit_client
from tests.test_routes import MockResponse, _make_post, client  # noqa: F401 (fixture)


@pytest.mark.parametrize("a,b", [
    ("https://youtu.be/dQw4w9WgXcQ?si=x", "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=5"),
    ("https://www.example.com/a/?utm_source=x#top", "http://example.com/a"),
])
def test_link_key_same(a, b):
    assert link_key(a) == link_key(b) != ""


def test_link_key_differs():
    assert link_key("https://example.com/a?id=1") != link_key("https://example.com/a?id=2")
    assert link_key("/r/x/comments/1") == link_key(None) == ""


def test_keeps_only_other_posts_of_the_same_link():
    post = {"id": "orig", "url": "https://www.example.com/a", "is_self": False}
    found = {"posts": [{"id": "orig", "url": "https://example.com/a"},
                       {"id": "dup", "url": "https://example.com/a?utm_source=x"},
                       {"id": "longer", "url": "https://example.com/a/b"}], "after": "cur"}
    with patch("gql.duplicates.fetch_gql_post", return_value=post), \
         patch("gql.duplicates.fetch_gql_search_posts", return_value=found) as search:
        data = fetch_gql_duplicates("orig")
    assert search.call_args.args[0] == 'url:"example.com/a"'
    assert [p["id"] for p in data["posts"]] == ["dup"]
    assert data["after"] == "cur"


def test_text_post_has_none_and_is_not_searched():
    with patch("gql.duplicates.fetch_gql_post", return_value={"id": "x", "url": "https://r", "is_self": True}), \
         patch("gql.duplicates.fetch_gql_search_posts") as search:
        assert fetch_gql_duplicates("x")["posts"] == []
    search.assert_not_called()


def test_route_uses_gql_first(client):  # noqa: F811
    found = {"post": _make_post(post_id="abc123"), "posts": [], "after": None}
    with patch("core.helpers.gql_first", return_value=True), \
         patch("routes.subreddit.fetch_gql_duplicates", return_value=found), \
         patch.object(reddit_client.SESSION, "get") as rest:
        resp = client.get("/api/r/testsubreddit/duplicates/abc123")
    assert resp.status_code == 200 and resp.get_json()["post"]["id"] == "abc123"
    rest.assert_not_called()


def test_route_blocked_rest_reports_the_missing_post(client):  # noqa: F811
    blocked = MockResponse({}, status_code=403)
    blocked.headers = {"content-type": "text/html"}
    with patch("routes.subreddit.fetch_gql_duplicates", side_effect=UpstreamError("Post not found", 404)), \
         patch.object(reddit_client.SESSION, "get", return_value=blocked):
        assert client.get("/api/r/testsubreddit/duplicates/missing1").status_code == 404


def test_over_18_post_uses_the_search_that_returns_them():
    post = {"id": "x", "url": "https://example.com/a", "over_18": True}
    with patch("gql.duplicates.fetch_gql_post", return_value=post), \
         patch("gql.duplicates.fetch_gql_search_posts") as plain, \
         patch("gql.duplicates.fetch_gql_search_posts_nsfw", return_value={"posts": [], "after": None}) as other:
        fetch_gql_duplicates("x")
    other.assert_called_once()
    plain.assert_not_called()
