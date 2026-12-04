"""Search from the Reddit Android app's GraphQL endpoint, for when Reddit's WAF blocks the REST
search (see gql_posts.py). Results are the dicts routes/search.py builds.

The anonymous device identity the app uses never sees NSFW posts in SearchPosts, whatever
the filters; DynamicSearch (the app's search tabs) does return them with safe search off,
for posts and communities alike."""
from gql.client import gql_query
from gql.posts import POSTS_FLAGS, posts_from_nodes
from core.helpers import FEED_LIMIT
from core.config import TIME_FILTERS
from parsing.media_detection import clean_url
from datetime import datetime
import uuid

SURFACE = "android"   # SearchPosts / SearchPeople's required productSurface
DYNAMIC_PAGES = 2     # DynamicSearch pages (7 posts each) per page of NSFW-inclusive results


def _page(connection):
    """(nodes, next cursor) of a GraphQL connection."""
    info = connection.get("pageInfo") or {}
    nodes = [e["node"] for e in connection.get("edges") or [] if e.get("node")]
    return nodes, (info.get("endCursor") or None) if info.get("hasNextPage") else None


def scoped_query(q, sub):
    """The query text restricted to `sub`: one subreddit, or each of a multi's `a+b`. r/all
    and r/popular aren't subreddits a post is in, so a search in them searches everything."""
    subs = [s for s in sub.split("+") if s and s.lower() not in ("all", "popular")]
    if len(subs) > 1:
        return "(" + " OR ".join(f"subreddit:{s}" for s in subs) + f") {q}"
    return f"subreddit:{subs[0]} {q}" if subs else q


def fetch_gql_search_posts(q, sort="relevance", t="all", sub="", after="", timeout=15):
    """{"posts", "after"} for a post search, optionally restricted to one subreddit."""
    variables = {"query": scoped_query(q, sub), "productSurface": SURFACE,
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


def _dynamic_main(data):
    return ((((data.get("data") or {}).get("search") or {}).get("dynamic") or {})
            .get("components") or {}).get("main") or {}


def fetch_gql_search_posts_nsfw(q, sort="relevance", t="all", sub="", after="", timeout=15):
    """{"posts", "after"} for a post search that includes NSFW posts, which SearchPosts never
    returns: the app's DynamicSearch posts tab does with safe search off. Its pages hold 7
    posts, so one of ours is up to DYNAMIC_PAGES of them, fetched in turn (each needs the
    last one's cursor)."""
    filters = [{"key": "sort", "value": sort}]
    if t in TIME_FILTERS:
        filters.append({"key": "time_range", "value": t})
    nodes, cursor = {}, after or ""   # by id: relevance ranking can repeat a post a page later
    for _ in range(DYNAMIC_PAGES):
        variables = _dynamic_search_variables(scoped_query(q, sub), "posts", cursor, True)
        variables["filters"] += filters
        main = _dynamic_main(gql_query("DynamicSearch", variables, timeout))
        for edge in main.get("edges") or []:
            for child in (edge.get("node") or {}).get("children") or []:
                if child.get("__typename") == "SearchPost" and child.get("post"):
                    nodes.setdefault(child["post"].get("id"), child["post"])
        info = main.get("pageInfo") or {}
        cursor = (info.get("endCursor") or None) if info.get("hasNextPage") else None
        if not cursor or len(nodes) >= FEED_LIMIT:
            break
    return {"posts": posts_from_nodes(list(nodes.values())), "after": cursor}


def fetch_gql_search_communities(q, after="", nsfw=False, timeout=15):
    """{"communities", "after"} from the app's DynamicSearch communities tab (CommunitySearch
    asks for a logged-in account). Unlike post search, NSFW communities do come back when
    `nsfw` turns safe search off. The app has no community title, so it is the name."""
    data = gql_query("DynamicSearch", _dynamic_search_variables(q, "communities", after, nsfw), timeout)
    main = _dynamic_main(data)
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
