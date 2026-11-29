#!/usr/bin/env python3
"""Cleanup stale branches across HomeLab repos via Gitea API.

Usage:
  python3 scripts/cleanup_stale_branches.py [--apply] [--stale-days 14]

Environment:
  GITEA_TOKEN       — Gitea API token (required)
  GITEA_USERNAME    — Gitea username (optional, used for API auth)
  CI_REPO_OWNER     — Gitea org/user that owns the repos (optional, default: HomeLab)

Default repos: homelab, homelab-frontend, homelab-template
Dry-run by default. Pass --apply to actually delete.
"""

import json
import os
import sys
import time
from urllib.parse import quote
from urllib.request import HTTPError, Request, urlopen

GITEA_BASE = "https://github.com/macmattes-homelab/api/v1"
PROTECTED_BRANCHES = {"main", "master", "develop"}
DEFAULT_REPOS = ["homelab", "homelab-frontend", "homelab-template"]
STALE_DAYS = 14


def get_owner() -> str:
    return os.environ.get("CI_REPO_OWNER", "HomeLab")


def get_token() -> str:
    token = os.environ.get("GITEA_TOKEN", "")
    if not token:
        print("ERROR: GITEA_TOKEN environment variable is required")
        sys.exit(1)
    return token


def api_get(path: str) -> list | dict:
    token = get_token()
    url = f"{GITEA_BASE}{path}"
    req = Request(url, headers={"Authorization": f"token {token}", "Accept": "application/json"})
    try:
        with urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode())
    except HTTPError as e:
        body = e.read().decode()[:500]
        print(f"  API GET {url} failed: {e.code} {body}")
        return []


def api_delete(path: str) -> bool:
    token = get_token()
    url = f"{GITEA_BASE}{path}"
    req = Request(url, method="DELETE", headers={"Authorization": f"token {token}"})
    try:
        with urlopen(req, timeout=30):
            return True
    except HTTPError as e:
        print(f"  API DELETE {url} failed: {e.code} {e.read().decode()[:200]}")
        return False


def get_open_pr_branches(owner: str, repo: str) -> set[str]:
    """Return set of branch names that currently have an open PR."""
    branches = set()
    page = 1
    while True:
        data = api_get(f"/repos/{owner}/{repo}/pulls?state=open&page={page}&limit=50")
        if not data:
            break
        for pr in data:
            head = pr.get("head", {}) or {}
            ref = head.get("ref", "")
            if ref:
                branches.add(ref)
        if len(data) < 50:
            break
        page += 1
    return branches


def get_merged_pr_branches(owner: str, repo: str) -> set[str]:
    """Return set of branch names whose PR was merged."""
    branches = set()
    page = 1
    while True:
        data = api_get(f"/repos/{owner}/{repo}/pulls?state=closed&page={page}&limit=50")
        if not data:
            break
        for pr in data:
            if pr.get("merged_at"):
                head = pr.get("head", {}) or {}
                ref = head.get("ref", "")
                if ref:
                    branches.add(ref)
        if len(data) < 50:
            break
        page += 1
    return branches


def list_branches(owner: str, repo: str) -> list[dict]:
    """List all branches via Gitea API. Returns list of {name, timestamp}."""
    result = []
    page = 1
    while True:
        data = api_get(f"/repos/{owner}/{repo}/branches?page={page}&limit=100")
        if not data:
            break
        for b in data:
            commit = b.get("commit", {}) or {}
            ts_str = None
            author = commit.get("author", {}) or {}
            if author:
                ts_str = author.get("date") or commit.get("timestamp")
            result.append({
                "name": b["name"],
                "timestamp": ts_str,
            })
        if len(data) < 100:
            break
        page += 1
    return result


def parse_timestamp(ts_str: str | None) -> float:
    if not ts_str:
        return 0
    for fmt in (
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S.%fZ",
        "%Y-%m-%dT%H:%M:%S.%f%z",
    ):
        try:
            dt = time.strptime(ts_str[:19], "%Y-%m-%dT%H:%M:%S")
            return time.mktime(dt)
        except ValueError:
            continue
    return 0


def cleanup_repo(owner: str, repo: str, stale_days: int, apply: bool) -> list[str]:
    """Clean up stale branches in a single repo. Returns list of deleted branch names."""
    print(f"\n=== {owner}/{repo} ===")

    open_prs = get_open_pr_branches(owner, repo)
    print(f"  Open PR branches ({len(open_prs)}): {sorted(open_prs) if open_prs else 'none'}")

    merged = get_merged_pr_branches(owner, repo)
    print(f"  Merged PR branches ({len(merged)}): {sorted(merged) if merged else 'none'}")

    branches = list_branches(owner, repo)
    print(f"  Total branches: {len(branches)}")

    now = time.time()
    stale = []
    for b in branches:
        name = b["name"]
        if name in PROTECTED_BRANCHES:
            continue
        if name in open_prs:
            continue
        ts = parse_timestamp(b["timestamp"])
        age_days = (now - ts) / 86400 if ts else 9999
        if age_days >= stale_days:
            stale.append(name)

    if not stale:
        print("  No stale branches found.")
        return []

    print(f"\n  Stale branches ({len(stale)}):")
    for name in stale:
        reason = "merged PR" if name in merged else f"last commit >{stale_days} days"
        print(f"    - {name} ({reason})")

    if not apply:
        print("\n  DRY-RUN — no branches deleted. Pass --apply to delete.")
        return []

    print(f"\n  Deleting {len(stale)} branch(es)...")
    deleted = []
    for name in stale:
        encoded = quote(name, safe="")
        ok = api_delete(f"/repos/{owner}/{repo}/branches/{encoded}")
        if ok:
            print(f"    ✓ Deleted {name}")
            deleted.append(name)
        else:
            print(f"    ✗ Failed to delete {name}")
    return deleted


def main():
    apply = "--apply" in sys.argv
    stale_days = STALE_DAYS
    for i, arg in enumerate(sys.argv):
        if arg == "--stale-days" and i + 1 < len(sys.argv):
            stale_days = int(sys.argv[i + 1])

    owner = get_owner()
    repos = DEFAULT_REPOS

    print(f"Stale Branch Cleanup — owner={owner}, repos={repos}, stale_days={stale_days}, apply={apply}")
    print(f"Gitea API: {GITEA_BASE}")

    total_deleted = 0
    all_deleted = {}
    for repo in repos:
        deleted = cleanup_repo(owner, repo, stale_days, apply)
        all_deleted[repo] = deleted
        total_deleted += len(deleted)
        print(f"  → {repo}: {len(deleted)} branch(es) deleted")

    print(f"\n{'='*50}")
    print(f"Summary: {total_deleted} total branch(es) deleted across {len(repos)} repos")
    for repo, deleted in all_deleted.items():
        if deleted:
            print(f"  {repo}: {', '.join(deleted)}")
        else:
            print(f"  {repo}: (none)")
    print(f"{'='*50}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001  # Top-Level-Fehler sollen sauber mit Exit-Code 1 enden
        print(f"FATAL: {e}", file=sys.stderr)
        sys.exit(1)
