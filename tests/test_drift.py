"""parsing.drift: counting fields Reddit stopped sending, and surfacing them in /healthz."""
from unittest.mock import patch
from app import app
from parsing import drift
from parsing.media_detection import extract_posts
from gql.posts import gql_post_to_rest, posts_from_nodes

FIELDS = ("id", "title")


def test_counts_absent_and_none_fields():
    drift.note("src", {"id": "a", "title": None}, FIELDS)
    drift.note("src", {"title": "t"}, FIELDS)
    drift.note("src", {"id": "b", "title": ""}, FIELDS)   # empty isn't missing
    assert drift.drift_status() == {"src": {"seen": 3, "missing": {"id": 1, "title": 1}}}


def test_non_dict_item_lacks_everything():
    drift.note("src", None, FIELDS)
    assert drift.drift_status()["src"]["missing"] == {"id": 1, "title": 1}


def test_warns_only_when_most_items_lack_a_field():
    for i in range(drift.MIN_SEEN):
        drift.note("src", {"id": str(i), "title": "t" if i % 4 else None}, FIELDS)   # title missing from 1 in 4
    assert drift.drift_warnings() == []
    drift.reset()
    for i in range(drift.MIN_SEEN):
        drift.note("src", {"id": str(i)}, FIELDS)
    [warning] = drift.drift_warnings()
    assert warning.startswith("src: title missing from most")


def test_too_few_items_to_judge():
    for _ in range(drift.MIN_SEEN - 1):
        drift.note("src", {}, FIELDS)
    assert drift.drift_warnings() == []


def test_old_buckets_drop_out_of_the_window():
    with patch("parsing.drift.time.monotonic", return_value=10_000.0):
        drift.note("src", {}, FIELDS)
    with patch("parsing.drift.time.monotonic", return_value=10_000.0 + drift.WINDOW_SECS + 2 * drift.BUCKET_SECS):
        drift.note("src", {"id": "a", "title": "t"}, FIELDS)
        assert drift.drift_status() == {"src": {"seen": 1, "missing": {}}}


def test_rest_listing_is_counted():
    extract_posts({"children": [{"kind": "t3", "data": {"id": "a", "title": "x"}}]})
    missing = drift.drift_status()["rest_post"]["missing"]
    assert "title" not in missing and missing["permalink"] == 1


def test_graphql_posts_count_once_as_graphql():
    node = {"id": "t3_a", "postTitle": "x", "permalink": "/r/a/comments/a/x/",
            "createdAt": "2026-01-01T00:00:00+00:00", "score": 1, "commentCount": 0}
    posts_from_nodes([node])
    assert drift.drift_status() == {"gql_post": {"seen": 1, "missing": {}}}
    gql_post_to_rest({"id": "t3_b", "title": "renamed"})
    assert drift.drift_status()["gql_post"]["missing"]["postTitle"] == 1


def test_healthz_reports_drift():
    for i in range(drift.MIN_SEEN):
        drift.note("gql_post", {"id": str(i)}, ("id", "postTitle"))
    body = app.test_client().get("/healthz").get_json()
    assert body["parsed"]["gql_post"] == {"seen": drift.MIN_SEEN, "missing": {"postTitle": drift.MIN_SEEN}}
    assert any(w.startswith("gql_post: postTitle missing") for w in body["warnings"])
