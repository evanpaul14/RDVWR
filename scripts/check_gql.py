#!/usr/bin/env python3
"""Run every GraphQL operation in gql/gql_hashes.json once through the fetchers the app
uses, with the variables the app sends, and fail when Reddit refuses any of them.

A new Reddit app release can add a required variable to a query: its new hash then answers
400 INVALID_INPUT until our code sends that variable, and no hash refresh can fix it. The
update-gql-hash workflow runs this before committing new hashes, so such a release fails the
workflow (and the old, still-working hashes stay) instead of breaking the live app:
    python3 scripts/check_gql.py
Reddit checks variables before it looks anything up, so the sample names need not exist.
Exit 1 when Reddit refused at least one operation; a probe that failed without a verdict
on the query (a WAF 403, say) only prints a warning."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.helpers import UpstreamError  # noqa: E402
from gql import client, posts, search, subreddit, user, wiki  # noqa: E402

SUB, USER, POST = "AskReddit", "spez", "1yga1c6"

# Each operation in gql_hashes.json, and one call that sends it.
PROBES = {
    "PostComments": lambda: client.fetch_gql_comments(POST),
    "UserProfile": lambda: client.fetch_gql_user_about(USER),
    "SubredditFeedSdui": lambda: posts.fetch_gql_feed(SUB, "hot"),
    "PostsByIds": lambda: posts.fetch_gql_post(POST),
    "SubredditInfoByName": lambda: subreddit.fetch_gql_about(SUB),
    "GetRulesBySubredditName": lambda: subreddit.fetch_gql_rules(SUB),
    "PopularFeedElements": lambda: posts.fetch_gql_frontpage("hot"),
    "SubmittedPostsFeedSdui": lambda: posts.fetch_gql_user_posts(USER),
    "SearchPosts": lambda: search.fetch_gql_search_posts("cats"),
    "SearchPeople": lambda: search.fetch_gql_search_users("cats"),
    "DynamicSearch": lambda: search.fetch_gql_search_communities("cats"),
    "CustomFeedSdui": lambda: posts.fetch_gql_multireddit(USER, "check"),
    "SubmittedComments": lambda: user.fetch_gql_user_comments(USER),
    "SubredditWiki": lambda: wiki.fetch_gql_wiki(SUB, "index"),
}


def main():
    # Test the local gql_hashes.json as it is: a refused query must not be "healed" by
    # re-reading the published hashes from GitHub, nor dispatch the workflow.
    client._refresh_hashes = lambda: False
    client._dispatch_workflow = lambda: None
    operations = json.loads(client.HASHES_FILE.read_text())
    missing = sorted(set(operations) - set(PROBES))
    if missing:
        print(f"no probe for {', '.join(missing)}: add one to PROBES in {Path(__file__).name}")
        return 1
    unverified = []
    for operation in operations:
        try:
            PROBES[operation]()
            print(f"ok    {operation}")
        except Exception as e:
            if isinstance(e, UpstreamError) and e.status == 404:
                print(f"ok    {operation} (ran; the sample target doesn't exist)")
            elif operation in client.failing:
                print(f"FAIL  {operation}: {client.failing[operation]}")
            else:
                # Refused without a verdict on the query (a WAF 403, a missing sample target).
                unverified.append(operation)
                print(f"????  {operation}: {type(e).__name__}: {e}")
    if unverified:
        print(f"::warning::not verified: {', '.join(unverified)}")
    return 1 if client.failing else 0


if __name__ == "__main__":
    sys.exit(main())
