#!/usr/bin/env python3
"""
Woodpecker Daily Main-Pipeline Monitor.

Taegliche Routine (via Paperclip, 08:00 Uhr):
- Prueft die Main-Pipeline beider Repos (homelab, homelab-frontend)
- Bei rotem Status: kritisches Issue fuer den CTO erstellen

Usage:
  python3 scripts/woodpecker_daily_monitor.py
  python3 scripts/woodpecker_daily_monitor.py --dry-run
"""

from __future__ import annotations

import os
import sys
from datetime import UTC, datetime
from typing import Any

import requests

from homelab.connect.woodpecker.client import WoodpeckerClient

COMPANY_ID = "0f4d3f13-60cd-4a42-8857-e05849a94fe7"
CTO_AGENT_ID = "77a62f9b-e4c6-486e-b43c-d9d2b4bf2ace"
GOAL_ID = "fb8a7fdd-d3f5-4f47-b613-f48af41bd67e"
PARENT_ISSUE_ID = "92eb5f06-6b58-4388-a491-d062d88fd085"

PAPERCLIP_API_URL = os.getenv("PAPERCLIP_API_URL", "http://localhost:3100")
PAPERCLIP_API_KEY = os.getenv("PAPERCLIP_API_KEY", "")

REPO_NAMES = ["homelab", "homelab-frontend"]


def _resolve_repos(client: WoodpeckerClient) -> dict[str, str]:
    repos = client.list_repos()
    mapping: dict[str, str] = {}
    for r in repos:
        name = r.get("name", "")
        rid = str(r.get("id", ""))
        if name and rid:
            mapping[name] = rid
    print(f"  Resolved {len(mapping)} repo(s) from Woodpecker API")
    return mapping


def find_open_issue(title: str) -> str | None:
    if not PAPERCLIP_API_KEY:
        return None
    try:
        resp = requests.get(
            f"{PAPERCLIP_API_URL}/api/companies/{COMPANY_ID}/issues",
            params={"q": title, "status": "todo,in_progress,in_review,blocked"},
            headers={
                "Authorization": f"Bearer {PAPERCLIP_API_KEY}",
                "Content-Type": "application/json",
            },
            timeout=30,
        )
        resp.raise_for_status()
        issues = resp.json()
        if isinstance(issues, list):
            for issue in issues:
                if issue.get("title") == title:
                    return str(issue.get("id", issue.get("identifier", "")))
    except requests.RequestException as e:
        print(f"  WARNING: dedup search failed: {e}")
    return None


def create_cto_issue(
    repo_name: str,
    pipeline: dict[str, Any],
    dry_run: bool,
    wp_url: str,
) -> str | None:
    number = pipeline.get("number", 0)
    status = pipeline.get("status", "unknown")
    commit = (pipeline.get("commit") or "?")[:8]

    title = f"[WOODPECKER] {repo_name} main pipeline #{number} is {status}"

    existing = find_open_issue(title)
    if existing:
        print(f"  Dedup: open issue already exists ({existing}) — skipping")
        return existing

    description_parts = [
        "## CI Monitor Alert: Main-Pipeline fehlgeschlagen",
        "",
        f"**Repo:** {repo_name}",
        f"**Pipeline #{number}** status: `{status}`",
        f"**Commit:** `{commit}`",
        "**Branch:** main",
        f"**Event:** {pipeline.get('event', '?')}",
        f"**Zeit:** {datetime.now(tz=UTC).isoformat()}",
        "",
        "### Erforderliche Aktion",
        f"Die Main-Pipeline von **{repo_name}** ist rot (`{status}`). Bitte untersuchen und beheben.",
        "",
        f"Link: {wp_url}/repos/{pipeline.get('repo_id', '?')}/pipeline/{number}",
        "",
        "---",
        "Automatisch erstellt vom Woodpecker Daily Monitor (HOM-1446).",
    ]

    payload = {
        "title": title,
        "description": "\n".join(description_parts),
        "status": "todo",
        "priority": "critical",
        "assigneeAgentId": CTO_AGENT_ID,
        "parentId": PARENT_ISSUE_ID,
        "goalId": GOAL_ID,
        "billingCode": "HOM-1446",
    }

    if dry_run:
        print("  [DRY-RUN] Would create critical issue for CTO:")
        print(f"    Title: {title}")
        return None

    resp = requests.post(
        f"{PAPERCLIP_API_URL}/api/companies/{COMPANY_ID}/issues",
        json=payload,
        headers={
            "Authorization": f"Bearer {PAPERCLIP_API_KEY}",
            "Content-Type": "application/json",
        },
        timeout=30,
    )
    resp.raise_for_status()
    result = resp.json()
    issue_id = result.get("id", result.get("identifier", "unknown"))
    print(f"  Created critical CTO issue: {issue_id}")
    return issue_id


def main() -> int:
    dry_run = "--dry-run" in sys.argv

    print(f"[Woodpecker Daily Monitor] {datetime.now(tz=UTC).isoformat()}")

    if dry_run:
        print("  DRY-RUN MODE — no issues will be created")

    if not PAPERCLIP_API_KEY and not dry_run:
        print("  ERROR: No PAPERCLIP_API_KEY set")
        return 1

    try:
        client = WoodpeckerClient.from_env()
    except Exception as e:  # noqa: BLE001  # Init kann vielfältig fehlschlagen; Skript soll sauber mit Fehler enden
        print(f"  ERROR: WoodpeckerClient init failed: {e}")
        return 1

    wp_url = client.url
    print(f"  Woodpecker: {wp_url}")

    id_map = _resolve_repos(client)
    if not id_map:
        print("  ERROR: No repos resolved from Woodpecker API")
        return 1

    any_failure = False

    for name in REPO_NAMES:
        repo_id = id_map.get(name)
        if not repo_id:
            print(f"\n[{name}] WARNING: No Woodpecker ID found — skipping")
            continue

        print(f"\n[{name}] Checking main pipeline (id={repo_id})...")

        try:
            pipeline = client.get_latest_pipeline(repo_id, branch="main")
            if pipeline is None:
                print("  No pipelines found for main branch — skipping")
                continue

            number = pipeline.get("number", 0)
            status = pipeline.get("status", "unknown")
            print(f"  Pipeline #{number}: [{status}]")

            if status == "success":
                print("  OK — main is green")
                continue

            print(f"  FAILURE — main pipeline is {status}")
            any_failure = True
            create_cto_issue(name, pipeline, dry_run=dry_run, wp_url=wp_url)

        except requests.RequestException as e:
            print(f"  ERROR: API request failed: {e}")
            any_failure = True

    print("\n[Woodpecker Daily Monitor] Done.")
    if any_failure:
        print("  Result: Failures detected — CTO notified")
        return 1
    else:
        print("  Result: All green")
        return 0


if __name__ == "__main__":
    sys.exit(main())
