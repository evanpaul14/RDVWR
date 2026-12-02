"""Search from the Reddit Android app's GraphQL endpoint, for when Reddit's WAF blocks the REST
search (see gql_posts.py). Results are the dicts routes/search.py builds.

The anonymous device identity the app uses never sees NSFW posts, whatever the filters, so
post search here is SFW only; community search (DynamicSearch) does return NSFW communities."""
from gql.client import gql_query
from gql.posts import POSTS_FLAGS, posts_from_nodes
from core.helpers import FEED_LIMIT
from core.config import TIME_FILTERS
from parsing.media_detection import clean_url
from datetime import datetime
import uuid

SURFACE = "android"   # SearchPosts / SearchPeople's required productSurface


def _page(connection):
    """(nodes, next cursor) of a GraphQL connection."""
    info = connection.get("pageInfo") or {}
    nodes = [e["node"] for e in connection.get("edges") or [] if e.get("node")]
    return nodes, (info.get("endCursor") or None) if info.get("hasNextPage") else None


def fetch_gql_search_posts(q, sort="relevance", t="all", sub="", after="", timeout=15):
    """{"posts", "after"} for a post search, optionally restricted to one subreddit."""
    variables = {"query": f"subreddit:{sub} {q}" if sub else q, "productSurface": SURFACE,
                 "pageSize": FEED_LIMIT, "sort": sort.upper(), **POSTS_FLAGS}
    if t in TIME_FILTERS:
        variables["filters"] = [{"key": "time_range", "value": t}]
    if after:
        variables["afterCursor"] = after
    data = gql_query("SearchPosts", variables, timeout)
    nodes, cursor = _page((((data.get("data") or {}).get("search") or {}).get("general") or {}).get("posts") or {})
    return {"posts": posts_from_nodes(nodes), "after": cursor}


def fetch_gql_search_users(q, after="", timeout=15):
    """{"users", "after"}. The app reports one total karma, not post / comment karma, so the
    users carry `karma_total` and zeroes for the split (the UI prints the total when present)."""
    variables = {"query": q, "productSurface": SURFACE, "pageSize": FEED_LIMIT}
    if after:
        variables["afterCursor"] = after
    data = gql_query("SearchPeople", variables, timeout)
    nodes, cursor = _page((((data.get("data") or {}).get("search") or {}).get("general") or {}).get("authors") or {})
    users = []
    for n in nodes:
        profile = n.get("profile") or {}
        try:
            created = datetime.fromisoformat(profile.get("createdAt")).timestamp()
        except (TypeError, ValueError):
            created = 0
        users.append({
            "name":          n.get("name", ""),
            "icon":          clean_url(((profile.get("styles") or {}).get("legacyIcon") or {}).get("url") or "") or "",
            "karma_post":    0,
            "karma_comment": 0,
            "karma_total":   (n.get("karma") or {}).get("total") or 0,
            "created_utc":   created,
        })
    return {"users": users, "after": cursor}


def _dynamic_search_variables(q, pane, after, nsfw):
    """Variables of the app's DynamicSearch for one search tab (`pane`). The app gives each
    query text one id that all its pages share, so the id is derived from the text."""
    options = {"page_type": "search_results", "pane": pane, "pref_allow_nsfw": "1" if nsfw else "0",
               "is_eligible_for_kwf": "0", "after": after or "", "treatment": "default"}
    return {"query": q, "queryId": str(uuid.uuid5(uuid.NAMESPACE_URL, q)),
            "filters": [{"key": "safe_search", "value": "off" if nsfw else "on"}],
            "options": [{"key": k, "value": v} for k, v in options.items()],
            "includeSubredditUnit": True}


def fetch_gql_search_communities(q, after="", nsfw=False, timeout=15):
    """{"communities", "after"} from the app's DynamicSearch communities tab (CommunitySearch
    asks for a logged-in account). Unlike post search, NSFW communities do come back when
    `nsfw` turns safe search off. The app has no community title, so it is the name."""
    data = gql_query("DynamicSearch", _dynamic_search_variables(q, "communities", after, nsfw), timeout)
    main = ((((data.get("data") or {}).get("search") or {}).get("dynamic") or {})
            .get("components") or {}).get("main") or {}
    communities = []
    for edge in main.get("edges") or []:
        for child in (edge.get("node") or {}).get("children") or []:
            c = child.get("community") or {} if child.get("__typename") == "SearchCommunity" else {}
            name = c.get("name")
            if not name or (c.get("isNsfw") and not nsfw):
                continue
            communities.append({"name": name, "title": name, "description": c.get("publicDescriptionText") or "",
                                "subscribers": int(c.get("subscribersCount") or 0), "over_18": bool(c.get("isNsfw")),
                                "icon": clean_url((c.get("styles") or {}).get("icon") or "") or ""})
    info = main.get("pageInfo") or {}
    return {"communities": communities, "after": (info.get("endCursor") or None) if info.get("hasNextPage") else None}
