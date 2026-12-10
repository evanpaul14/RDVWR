"""A subreddit's about info and rules from the Reddit Android app's GraphQL endpoint, for when
Reddit's WAF blocks the REST about.json / rules.json (see gql_posts.py for the feeds).
Results are the dicts routes/subreddit.fetch_about and fetch_rules build."""
import html as html_lib
from datetime import datetime
from gql.client import gql_query
from gql.richtext import richtext_html
from core.helpers import UpstreamError
from parsing.media_detection import clean_url, banner_url
from parsing.reddit_html import clean_reddit_html

# UnavailableSubreddit.forbiddenReason -> (state, message, status), matching
# routes/subreddit._SUBREDDIT_ERROR_MESSAGES. Anything else that isn't public is "private".
_UNAVAILABLE = {
    "BANNED":      ("banned", "This subreddit has been banned", 404),
    "QUARANTINED": ("quarantined", "This subreddit is quarantined", 403),
}


def _unavailable(node, fallback_message="This subreddit is private"):
    state, message, status = _UNAVAILABLE.get(
        node.get("forbiddenReason"), ("private", fallback_message, 403))
    return UpstreamError(message, status, state)


def community_extras(node):
    """What only GraphQL knows about a subreddit: Reddit's weekly visitors and contributions
    (posts + comments), which replaced its "online now" count, its topic ranking
    ("#1 in History") and whether its wiki is turned on. Zeros / "" when the node has none;
    has_wiki is None when unknown, False only when Reddit says the wiki is disabled."""
    node = node or {}
    stats = node.get("communityStats") or {}
    topics = (node.get("taxonomy") or {}).get("taxonomyTopics") or []
    wiki_status = ((node.get("wiki") or {}).get("indexPage") or {}).get("status")
    return {"weekly_visitors":      int(stats.get("weeklyActiveUsersCount") or 0),
            "weekly_contributions": int(stats.get("weeklyContributionsCount") or 0),
            "ranking":              next((t.get("displayCopy") for t in topics if t.get("displayCopy")), ""),
            "has_wiki":             None if not wiki_status else wiki_status != "WIKI_DISABLED"}


def _created_utc(iso):
    """Epoch seconds from GraphQL's "2011-08-28T05:07:30.574000+0000", 0 if unparseable."""
    try:
        return int(datetime.strptime(iso, "%Y-%m-%dT%H:%M:%S.%f%z").timestamp())
    except (TypeError, ValueError):
        return 0


def _info(subreddit, timeout):
    data = gql_query("SubredditInfoByName", {"subredditName": subreddit, "includeRecapFields": False,
                                             "includeDevvitData": False,
                                             "includeUnavailableMessage": False}, timeout)
    return (data.get("data") or {}).get("subredditInfoByName")


def fetch_gql_extras(subreddit, timeout=10):
    """community_extras, for fetch_about (the REST about.json lacks them); empty on any failure."""
    try:
        return community_extras(_info(subreddit, timeout))
    except Exception:
        return community_extras(None)


def fetch_gql_about(subreddit, timeout=15):
    """The dict fetch_about returns. Raises UpstreamError for missing / banned / private
    subreddits. The app has no "online now" count, so `active` is 0 (the UI hides it)."""
    node = _info(subreddit, timeout)
    if not node:
        raise UpstreamError("Subreddit not found", 404, "not_found")
    if node.get("__typename") == "UnavailableSubreddit":
        raise _unavailable(node)
    styles = node.get("styles") or {}
    description = node.get("description") or {}
    sub_type = (node.get("type") or "public").lower()
    state = "quarantined" if node.get("isQuarantined") else (sub_type if sub_type != "public" else None)
    return {
        "title":        node.get("title") or subreddit,
        "description":  node.get("publicDescriptionText") or "",
        "sidebar":      description.get("markdown") or "",
        "sidebar_html": clean_reddit_html(html_lib.escape(richtext_html(description.get("richtext")))),
        "subscribers":  int(node.get("subscribersCount") or 0),
        "user_is_subscriber": node.get("isSubscribed"),
        "active":       0,
        "icon":         clean_url((styles.get("legacyIcon") or {}).get("url") or styles.get("icon") or ""),
        "state":        state,
        "created_utc":  _created_utc(node.get("createdAt")),
        "banner":       banner_url(styles.get("bannerBackgroundImage") or styles.get("legacyBannerBackgroundImage")),
        "banner_mobile": banner_url(styles.get("mobileBannerImage")),
        **community_extras(node),
    }


def fetch_gql_rules(subreddit, timeout=15):
    """[{"short_name", "description"}] like fetch_rules; [] when the subreddit has none."""
    data = gql_query("GetRulesBySubredditName", {"subredditName": subreddit}, timeout)
    node = (data.get("data") or {}).get("subredditInfoByName") or {}
    return [{"short_name": r.get("name", ""), "description": (r.get("content") or {}).get("markdown", "")}
            for r in node.get("rules") or []]
