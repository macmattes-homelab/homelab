#!/usr/bin/env python3
"""
Portainer Daily Monitor.

Taegliche Routine (via daily-monitor-flow, 08:00 Uhr):
- Prueft Portainer Stack-Compliance und Woodpecker-Agent-Health
- Bei kritischen/hohen Verstoessen: Issue fuer den CTO erstellen

Usage:
  python3 scripts/portainer_daily_monitor.py
  python3 scripts/portainer_daily_monitor.py --dry-run
"""

from __future__ import annotations

import os
import sys
from datetime import UTC, datetime
from typing import Any

import requests

from homelab.monitor.portainer import PortainerStackMonitor

COMPANY_ID = "0f4d3f13-60cd-4a42-8857-e05849a94fe7"
CTO_AGENT_ID = "77a62f9b-e4c6-486e-b43c-d9d2b4bf2ace"
GOAL_ID = "fb8a7fdd-d3f5-4f47-b613-f48af41bd67e"
PARENT_ISSUE_ID = "92eb5f06-6b58-4388-a491-d062d88fd085"

PAPERCLIP_API_URL = os.getenv("PAPERCLIP_API_URL", "http://localhost:3100")
PAPERCLIP_API_KEY = os.getenv("PAPERCLIP_API_KEY", "")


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
    violation: dict[str, Any],
    summary: str,
    dry_run: bool,
) -> str | None:
    sev = violation.get("severity", "unknown")
    vtype = violation.get("type", "unknown")
    msg = violation.get("message", "No details")
    stack = violation.get("stack_name", "unknown")

    title = f"[PORTAINER] {vtype} - {stack} - {sev}"

    existing = find_open_issue(title)
    if existing:
        print(f"  Dedup: open issue already exists ({existing}) — skipping")
        return existing

    description_parts = [
        "## Portainer Monitor Alert: Verstoss erkannt",
        "",
        f"**Type:** {vtype}",
        f"**Severity:** {sev}",
        f"**Stack:** {stack}",
        f"**Message:** {msg}",
        f"**Summary:** {summary}",
        "",
        f"**Zeit:** {datetime.now(tz=UTC).isoformat()}",
        "",
        "### Erforderliche Aktion",
        f"Portainer-Stack-Verstoss erkannt ({sev}): {msg}",
        "Bitte untersuchen und beheben.",
        "",
        "---",
        "Automatisch erstellt vom Portainer Daily Monitor.",
    ]

    payload = {
        "title": title,
        "description": "\n".join(description_parts),
        "status": "todo",
        "priority": "critical" if sev in ("critical", "high") else "medium",
        "assigneeAgentId": CTO_AGENT_ID,
        "parentId": PARENT_ISSUE_ID,
        "goalId": GOAL_ID,
        "billingCode": "HOM-2427",
    }

    if dry_run:
        print("  [DRY-RUN] Would create issue for CTO:")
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
    print(f"  Created CTO issue: {issue_id}")
    return issue_id


def main() -> int:
    dry_run = "--dry-run" in sys.argv

    print(f"[Portainer Daily Monitor] {datetime.now(tz=UTC).isoformat()}")

    if dry_run:
        print("  DRY-RUN MODE — no issues will be created")

    try:
        monitor = PortainerStackMonitor.from_env()
    except (AssertionError, ValueError, KeyError) as e:
        print(f"  Portainer nicht konfiguriert ({e}) — skipping")
        return 0
    except Exception as e:  # noqa: BLE001  # Init kann vielfältig fehlschlagen; Skript soll sauber mit Fehler enden
        print(f"  ERROR: PortainerStackMonitor init failed: {e}")
        return 1

    try:
        result = monitor.scan()
    except Exception as e:  # noqa: BLE001  # Scan kann vielfältig fehlschlagen; Skript soll sauber mit Fehler enden
        print(f"  ERROR: Portainer scan failed: {e}")
        return 1

    print(f"  Scan result: {result.summary}")
    print(f"  Healthy: {result.healthy}")
    print(f"  Violations: {len(result.violations)}")

    if not result.violations:
        print("  No violations — all green")
        return 0

    critical_violations = [v for v in result.violations if v.get("severity") in ("critical", "high")]
    if not critical_violations:
        print("  No critical/high violations — no issues needed")
        return 0

    print(f"  Found {len(critical_violations)} critical/high violation(s) — creating issues")

    any_failure = False
    for violation in critical_violations:
        try:
            create_cto_issue(violation, result.summary, dry_run=dry_run)
        except requests.RequestException as e:
            print(f"  ERROR: failed to create issue: {e}")
            any_failure = True

    print("\n[Portainer Daily Monitor] Done.")
    if any_failure:
        print("  Result: Some issues could not be created")
        return 1
    if critical_violations:
        print(f"  Result: {len(critical_violations)} violation(s) — CTO notified")
        return 0
    print("  Result: All green")
    return 0


if __name__ == "__main__":
    sys.exit(main())
