#!/usr/bin/env python3
"""Setup daily-monitor cron job in Woodpecker.

Creates the "daily-monitor" cron job (0 8 * * *) for configured repos.
Run as one-time setup after the daily-monitor-flow.yml is merged to main.

Usage:
  PYTHONPATH=src python3 scripts/setup_daily_monitor_cron.py
  PYTHONPATH=src python3 scripts/setup_daily_monitor_cron.py --dry-run
"""

from __future__ import annotations

import os
import sys
from typing import Any

import requests

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from homelab.connect.woodpecker.client import WoodpeckerClient

REPO_NAMES = ["homelab"]
CRON_JOB_NAME = "daily-monitor"
CRON_SCHEDULE = "0 8 * * *"
CRON_BRANCH = "main"


def find_repo_ids(client: WoodpeckerClient, names: list[str]) -> dict[str, str]:
    repos = client.list_repos()
    result: dict[str, str] = {}
    for repo in repos:
        rname = repo.get("name", "")
        if rname in names:
            result[rname] = str(repo["id"])
    for name in names:
        if name not in result:
            print(f"WARNING: Repository '{name}' not found in Woodpecker")
    return result


def existing_cron_jobs(client: WoodpeckerClient, repo_id: str) -> list[dict[str, Any]]:
    url = f"{client.url}/api/repos/{repo_id}/cron"
    resp = requests.get(url, headers=client._headers, timeout=30)
    resp.raise_for_status()
    return resp.json()


def create_cron_job(
    client: WoodpeckerClient, repo_id: str, name: str, schedule: str, branch: str
) -> bool:
    url = f"{client.url}/api/repos/{repo_id}/cron"
    payload = {"name": name, "schedule": schedule, "branch": branch}
    resp = requests.post(url, json=payload, headers=client._headers, timeout=30)
    if resp.status_code in (200, 201, 204):
        print(f"  Created cron job '{name}' ({schedule}, branch={branch})")
        return True
    print(f"  Failed to create cron job: HTTP {resp.status_code} — {resp.text[:200]}")
    return False


def main() -> int:
    dry_run = "--dry-run" in sys.argv

    print("=" * 60)
    print("[Setup Daily Monitor Cron] Starting")
    if dry_run:
        print("[DRY-RUN MODE] No changes will be made")
    print("=" * 60)

    client = WoodpeckerClient.from_env()

    repos = find_repo_ids(client, REPO_NAMES)
    if not repos:
        print("ERROR: No matching repositories found")
        return 1

    for repo_name, repo_id in repos.items():
        print(f"\n[{repo_name}] (id={repo_id})")

        existing = existing_cron_jobs(client, repo_id)
        existing_names = [c.get("name") for c in existing]
        print(f"  Existing cron jobs: {existing_names}")

        if CRON_JOB_NAME in existing_names:
            print(f"  Cron job '{CRON_JOB_NAME}' already exists — nothing to do")
            continue

        if dry_run:
            print(f"  [DRY-RUN] Would create cron job '{CRON_JOB_NAME}' "
                  f"(schedule={CRON_SCHEDULE}, branch={CRON_BRANCH})")
            continue

        if create_cron_job(client, repo_id, CRON_JOB_NAME, CRON_SCHEDULE, CRON_BRANCH):
            print(f"  Successfully created '{CRON_JOB_NAME}' for {repo_name}")
        else:
            print(f"  ERROR: Failed to create cron job for {repo_name}")
            return 1

    print("\nDone.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
