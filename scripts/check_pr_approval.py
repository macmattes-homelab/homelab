#!/usr/bin/env python3
"""Check if a PR against main has been approved (reviewed) via Gitea API.

Usage:
  python3 scripts/check_pr_approval.py [--require-reviews 1]

Environment:
  GITEA_TOKEN     — Gitea API token (required)
  CI_REPO_OWNER   — Gitea org (default: HomeLab)
  CI_REPO_NAME    — repo name (default: homelab)
  CI_COMMIT_BRANCH — current branch

Returns exit code 0 if approved, 1 if not approved or error.
"""

import json
import os
import sys
from urllib.request import HTTPError, Request, urlopen

GITEA_BASE = "https://github.com/macmattes-homelab/api/v1"


def get_token() -> str:
    token = os.environ.get("GITEA_TOKEN", "")
    if not token:
        print("ERROR: GITEA_TOKEN environment variable is required")
        sys.exit(1)
    return token


def api_get(path: str) -> list:
    token = get_token()
    url = f"{GITEA_BASE}{path}"
    req = Request(url, headers={"Authorization": f"token {token}", "Accept": "application/json"})
    try:
        resp = json.loads(urlopen(req, timeout=30).read().decode())
        return resp if isinstance(resp, list) else [resp]
    except HTTPError as e:
        body = e.read().decode()[:500]
        print(f"  API GET {url} failed: {e.code} {body}")
        return []


def find_open_pr(owner: str, repo: str, branch: str) -> dict | None:
    path = f"/repos/{owner}/{repo}/pulls?state=open&head={owner}:{branch}"
    pulls = api_get(path)
    if not pulls:
        return None
    return pulls[0]


def get_reviews(owner: str, repo: str, pr_index: int) -> list:
    path = f"/repos/{owner}/{repo}/pulls/{pr_index}/reviews"
    return api_get(path)


def check_approval(owner: str, repo: str, branch: str, require_reviews: int = 1) -> bool:
    pr = find_open_pr(owner, repo, branch)
    if pr is None:
        print(f"No open PR found for {owner}/{repo}:{branch}")
        return False

    pr_index = pr.get("number", pr.get("index", 0))
    pr_title = pr.get("title", "unknown")
    print(f"Found PR #{pr_index}: {pr_title}")

    reviews = get_reviews(owner, repo, pr_index)

    approved_by = set()
    changes_requested_by = set()

    for review in reviews:
        state = review.get("state", "").lower()
        reviewer = review.get("user", {}).get("login", "")
        if not reviewer:
            continue
        if state == "approved":
            approved_by.add(reviewer)
        elif state == "changes_requested":
            changes_requested_by.add(reviewer)

    print(f"  Approvals: {len(approved_by)} ({', '.join(approved_by) if approved_by else 'none'})")
    print(f"  Changes requested: {len(changes_requested_by)} ({', '.join(changes_requested_by) if changes_requested_by else 'none'})")

    effective_approvals = len(approved_by - changes_requested_by)

    if effective_approvals >= require_reviews:
        print(f"PR #{pr_index} is APPROVED ({effective_approvals}/{require_reviews} approvals)")
        return True
    else:
        print(f"PR #{pr_index} NOT APPROVED ({effective_approvals}/{require_reviews} approvals needed)")
        return False


def main():
    owner = os.environ.get("CI_REPO_OWNER", "HomeLab")
    repo = os.environ.get("CI_REPO_NAME", "homelab")
    branch = os.environ.get("CI_COMMIT_BRANCH", "")
    require_reviews = int(os.environ.get("REQUIRED_REVIEWS", "1"))

    if not branch:
        print("ERROR: CI_COMMIT_BRANCH is not set")
        sys.exit(1)

    approved = check_approval(owner, repo, branch, require_reviews)
    sys.exit(0 if approved else 1)


if __name__ == "__main__":
    main()
