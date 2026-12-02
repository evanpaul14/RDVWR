"""A post Reddit no longer returns is recovered from the Arctic Shift archive."""
from unittest.mock import MagicMock, patch

import pytest

from core.helpers import UpstreamError
from reddit import archive
from routes import comments as comments_routes

RAW = {"id": "abc123", "name": "t3_abc123", "title": "Gone", "author": "someone", "subreddit": "x",
       "permalink": "/r/x/comments/abc123/gone/", "created_utc": 1.0, "is_self": True, "selftext": "orig"}


def _resp(data):
    r = MagicMock()
    r.json.return_value = {"data": data}
    return r


def test_fetch_archived_post_flags_it():
    with patch.object(archive, "arctic_shift_get", return_value=_resp([RAW])):
        post = archive.fetch_archived_post("abc123")
    assert post["_archived"] is True and post["title"] == "Gone"


@pytest.mark.parametrize("data", [[], [{"id": "other"}]])
def test_fetch_archived_post_missing_is_404(data):
    with patch.object(archive, "arctic_shift_get", return_value=_resp(data)):
        with pytest.raises(UpstreamError) as e:
            archive.fetch_archived_post("abc123")
    assert e.value.status == 404


def test_archive_failure_is_404():
    with patch.object(archive, "arctic_shift_get", side_effect=RuntimeError("down")):
        with pytest.raises(UpstreamError) as e:
            archive.fetch_archived_post("abc123")
    assert e.value.status == 404


def test_by_id_post_falls_back_to_archive_on_404():
    with patch.object(comments_routes, "_reddit_post", side_effect=UpstreamError("Post not found", 404)), \
         patch.object(comments_routes, "fetch_archived_post", return_value={**RAW, "_archived": True}):
        assert comments_routes._by_id_post("abc123")["_archived"] is True


def test_by_id_post_keeps_the_original_404_when_archive_has_nothing():
    with patch.object(comments_routes, "_reddit_post", side_effect=UpstreamError("Post not found", 404)), \
         patch.object(comments_routes, "fetch_archived_post", side_effect=UpstreamError("nope", 404)):
        with pytest.raises(UpstreamError) as e:
            comments_routes._by_id_post("abc123")
    assert e.value.message == "Post not found"


def test_other_errors_do_not_reach_the_archive():
    """A private or blocked subreddit must not be served from the archive."""
    with patch.object(comments_routes, "_reddit_post", side_effect=UpstreamError("private", 403)), \
         patch.object(comments_routes, "fetch_archived_post") as arch:
        with pytest.raises(UpstreamError):
            comments_routes._by_id_post("abc123")
    arch.assert_not_called()


def test_stub_post_gets_author_and_body_from_archive():
    stub = {**RAW, "author": "[deleted]", "selftext": "[deleted]", "selftext_html": None, "score": 7}
    with patch.object(comments_routes, "fetch_archived_post", return_value={**RAW, "_archived": True}):
        out = comments_routes._restore_from_archive(stub)
    assert out["author"] == "someone" and out["selftext"] == "orig" and out["_archived"] and out["score"] == 7


def test_stub_stays_when_archive_also_lacks_the_author():
    stub = {**RAW, "author": "[deleted]", "selftext": "[deleted]"}
    with patch.object(comments_routes, "fetch_archived_post", return_value={**RAW, "author": "[deleted]"}):
        assert comments_routes._restore_from_archive(stub) is stub
    with patch.object(comments_routes, "fetch_archived_post", side_effect=UpstreamError("x", 404)):
        assert comments_routes._restore_from_archive(stub) is stub


def test_live_posts_never_touch_the_archive():
    with patch.object(comments_routes, "fetch_archived_post") as arch:
        assert comments_routes._restore_from_archive(RAW) is RAW
    arch.assert_not_called()


def test_title_only_post_gets_an_empty_body_not_deleted():
    stub = {**RAW, "author": "[deleted]", "selftext": "[deleted]"}
    with patch.object(comments_routes, "fetch_archived_post", return_value={**RAW, "selftext": ""}):
        assert comments_routes._restore_from_archive(stub)["selftext"] == ""




LINK = {**RAW, "is_self": False, "selftext": "", "url": "https://v.redd.it/abc", "post_hint": "hosted:video",
        "media": {"reddit_video": {"hls_url": "x"}}, "title": "Real title"}


def test_removed_post_gets_its_content_back_but_keeps_live_counts():
    stub = {**RAW, "title": "[ Removed by moderator ]", "is_self": False, "selftext": "",
            "url": "https://www.reddit.com/r/x/comments/abc123/removed_by_moderator/",
            "post_hint": "", "media": None, "score": 42, "num_comments": 9}
    with patch.object(comments_routes, "fetch_archived_post",
                      return_value={**LINK, "selftext": "body", "score": 1, "_archived": True}):
        out = comments_routes._restore_from_archive(stub)
    assert out["title"] == "Real title" and out["url"] == "https://v.redd.it/abc"
    assert out["media"] == LINK["media"] and out["selftext"] == "body" and out["_archived"]
    assert out["score"] == 42 and out["num_comments"] == 9 and out["author"] == "someone"


@pytest.mark.parametrize("stub", [
    {**RAW, "selftext": "[removed]"},
    {**RAW, "removed_by_category": "moderator"},
    {**RAW, "title": "[ Removed by Reddit ]"},
])
def test_each_removal_marker_triggers_a_restore(stub):
    with patch.object(comments_routes, "fetch_archived_post", return_value={**RAW, "title": "T", "selftext": "orig"}):
        out = comments_routes._restore_from_archive(stub)
    assert out["title"] == "T" and out["selftext"] == "orig" and out["_archived"]


def test_removed_post_stays_when_archive_only_has_the_removed_copy():
    stub = {**RAW, "title": "[ Removed by moderator ]", "selftext": "[removed]"}
    with patch.object(comments_routes, "fetch_archived_post", return_value=dict(stub)):
        assert comments_routes._restore_from_archive(stub) is stub


@pytest.mark.parametrize("stub,who", [
    ({**RAW, "title": "[ Removed by moderator ]"}, "moderator"),
    ({**RAW, "title": "About reddit", "selftext": "[removed]"}, "moderator"),
    ({**RAW, "title": "[ Removed by Reddit ]"}, "Reddit"),
    ({**RAW, "removed_by_category": "anti_evil_ops"}, "Reddit"),
])
def test_restored_removed_post_says_who_removed_it(stub, who):
    with patch.object(comments_routes, "fetch_archived_post", return_value={**RAW, "title": "T", "selftext": "orig"}):
        assert comments_routes._restore_from_archive(stub)["_removed_by"] == who


def test_deleted_post_has_no_removed_label():
    stub = {**RAW, "author": "[deleted]", "selftext": "[deleted]"}
    with patch.object(comments_routes, "fetch_archived_post", return_value=RAW):
        assert "_removed_by" not in comments_routes._restore_from_archive(stub)
