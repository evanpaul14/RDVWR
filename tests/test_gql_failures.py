"""GraphQL refusals: a rejected variable is recorded (for /healthz and scripts/check_gql.py)
without a pointless hash refresh, and a later answer clears it. All network access is mocked."""

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest
from unittest.mock import patch, MagicMock

from app import app
from gql import client as gql_client


def _resp(status, body):
    r = MagicMock(status_code=status, headers={"content-type": "application/json"})
    r.json.return_value = body
    return r


REJECTED = _resp(400, {"errors": [{"message": "Invalid input", "path": ["variable", "newFlag"],
                                   "extensions": {"code": "INVALID_INPUT"}}]})


@pytest.fixture(autouse=True)
def clear_failing():
    gql_client.failing.clear()
    yield
    gql_client.failing.clear()


def test_rejected_variable_is_recorded_without_refresh_or_dispatch():
    with patch.object(gql_client, "_post", return_value=REJECTED), \
         patch.object(gql_client, "_refresh_hashes") as refresh, \
         patch.object(gql_client, "_dispatch_workflow") as dispatch:
        with pytest.raises(RuntimeError):
            gql_client.gql_query("SubredditInfoByName", {"subredditName": "pics"})
    assert "newFlag" in gql_client.failing["SubredditInfoByName"]
    refresh.assert_not_called()
    dispatch.assert_not_called()


def test_comment_fetch_records_rejected_variable():
    with patch.object(gql_client, "_post", return_value=REJECTED), \
         patch.object(gql_client, "_refresh_hashes") as refresh:
        with pytest.raises(RuntimeError):
            gql_client.fetch_gql_comments("abc123")
    assert "newFlag" in gql_client.failing["PostComments"]
    refresh.assert_not_called()


def test_other_refusal_still_refreshes_and_dispatches():
    gone = _resp(400, {"errors": [{"message": "PersistedQueryNotFound"}]})
    with patch.object(gql_client, "_post", return_value=gone), \
         patch.object(gql_client, "_refresh_hashes", return_value=False), \
         patch.object(gql_client, "_dispatch_workflow") as dispatch:
        with pytest.raises(RuntimeError):
            gql_client.gql_query("SubredditInfoByName", {"subredditName": "pics"})
    assert "PersistedQueryNotFound" in gql_client.failing["SubredditInfoByName"]
    dispatch.assert_called_once()


def test_waf_block_is_not_recorded():
    blocked = MagicMock(status_code=403, headers={"content-type": "text/html"})
    blocked.json.side_effect = ValueError
    with patch.object(gql_client, "_post", return_value=blocked):
        with pytest.raises(RuntimeError):
            gql_client.gql_query("SubredditInfoByName", {"subredditName": "pics"})
    assert gql_client.failing == {}


def test_answer_clears_the_failure():
    gql_client.failing["SubredditInfoByName"] = "old"
    with patch.object(gql_client, "_post", return_value=_resp(200, {"data": {"x": 1}})):
        gql_client.gql_query("SubredditInfoByName", {"subredditName": "pics"})
    assert gql_client.failing == {}


def test_healthz_warns_about_a_failing_operation():
    gql_client.failing["PostComments"] = "Reddit rejects variable newFlag"
    body = app.test_client().get("/healthz").get_json()
    assert "GraphQL PostComments failing: Reddit rejects variable newFlag" in body["warnings"]
    assert body["gql"]["failing"] == {"PostComments": "Reddit rejects variable newFlag"}
