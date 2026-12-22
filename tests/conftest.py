import pytest
from unittest.mock import patch

# Every GraphQL fallback the routes import. They run when a test mocks Reddit's block page,
# and must not reach the real API. test_gql_feed.py patches them itself where it needs them.
GQL_FALLBACKS = (
    "routes.comments.fetch_gql_post", "routes.comments.fetch_gql_comments", "routes.users.fetch_gql_user_comments", "routes.users.fetch_gql_user_overview", "routes.subreddit.fetch_gql_multireddit", "routes.avatars.fetch_gql_user_about", "routes.users.fetch_gql_user_about",
    "routes.subreddit.fetch_gql_feed", "routes.subreddit.fetch_gql_about", "routes.subreddit.fetch_gql_rules", "routes.subreddit.fetch_gql_duplicates",
    "routes.home.fetch_gql_frontpage", "routes.users.fetch_gql_user_posts",
    "routes.search.fetch_gql_search_posts", "routes.search.fetch_gql_search_posts_nsfw", "routes.search.fetch_gql_search_users",
    "routes.search.fetch_gql_search_communities", "core.helpers._gql_posts_by_id",
)


@pytest.fixture(autouse=True)
def _no_gql_network():
    patches = [patch(name, side_effect=RuntimeError("GraphQL disabled in tests")) for name in GQL_FALLBACKS]
    # Fetched alongside every about.json, so it answers (with no counts) instead of raising.
    patches.append(patch("routes.subreddit.fetch_gql_extras",
                         return_value={"weekly_visitors": 0, "weekly_contributions": 0, "ranking": ""}))
    for p in patches:
        p.start()
    yield
    for p in patches:
        p.stop()


@pytest.fixture
def rest_first():
    """Requests made as the logged-in account: REST answers first, GraphQL only on a WAF block."""
    with patch("core.helpers.gql_first", return_value=False):
        yield


@pytest.fixture(autouse=True)
def _reset_waf_guard():
    """Each test starts with no WAF cooldown or blocked endpoints carried over."""
    from reddit import waf
    waf._waf_hits.clear()
    waf._waf_endpoints.clear()
    waf._waf_until = 0.0
    yield
    waf._waf_hits.clear()
    waf._waf_endpoints.clear()
    waf._waf_until = 0.0


@pytest.fixture(autouse=True)
def _reset_drift():
    """Each test starts with no parsed-field counts carried over."""
    from parsing import drift
    drift.reset()
    yield
