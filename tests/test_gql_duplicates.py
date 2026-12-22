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


def _found(*posts, after=None):
    return {"posts": [{"id": i, "url": u, "num_comments": n} for i, u, n in posts], "after": after}


@pytest.fixture
def searches():
    post = {"id": "orig", "url": "https://www.example.com/a", "is_self": False}
    with patch("gql.duplicates.fetch_gql_post", return_value=post), \
         patch("gql.duplicates.fetch_gql_search_posts", return_value=_found()) as main, \
         patch("gql.duplicates.fetch_gql_search_posts_nsfw", return_value=_found()) as over_18:
        yield main, over_18


def test_keeps_only_other_posts_of_the_same_link(searches):
    main, _ = searches
    main.return_value = _found(("orig", "https://example.com/a", 9), ("dup", "https://example.com/a?utm_source=x", 1),
                               ("longer", "https://example.com/a/b", 5))
    data = fetch_gql_duplicates("orig")
    assert main.call_args.args[0] == 'url:"example.com/a"'
    assert [p["id"] for p in data["posts"]] == ["dup"]
    assert data["after"] is None


def test_merges_the_searches_most_commented_first(searches):
    main, over_18 = searches
    main.return_value = _found(("a", "https://example.com/a", 2))
    over_18.side_effect = lambda q, sort, *_: {
        "comments": _found(("b", "https://example.com/a", 7)),
        "relevance": _found(("b", "https://example.com/a", 7), ("c", "https://example.com/a", 1)),
        "top": _found()}[sort]
    assert [p["id"] for p in fetch_gql_duplicates("orig")["posts"]] == ["b", "a", "c"]
    assert over_18.call_args.args[0] == 'url:"example.com/a" nsfw:yes'


def test_next_page_only_asks_the_searches_with_more(searches):
    main, over_18 = searches
    main.return_value = _found(after="next")
    after = fetch_gql_duplicates("orig")["after"]
    over_18.reset_mock()
    fetch_gql_duplicates("orig", after)
    assert main.call_args.args[4] == "next"
    over_18.assert_not_called()


def test_one_failed_search_is_survived_but_not_all(searches):
    main, over_18 = searches
    main.side_effect = RuntimeError("x")
    over_18.return_value = _found(("b", "https://example.com/a", 7))
    assert [p["id"] for p in fetch_gql_duplicates("orig")["posts"]] == ["b"]
    over_18.side_effect = RuntimeError("x")
    with pytest.raises(RuntimeError):
        fetch_gql_duplicates("orig")


@pytest.mark.parametrize("after", ["junk", "[1]", "{}", '{"other":"x"}', '{"main":1}'])
def test_bad_cursor(after):
    with pytest.raises(UpstreamError):
        fetch_gql_duplicates("orig", after)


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
