#!/usr/bin/env python3
"""
Woodpecker CI Health Status (HOM-2402).

Reports structured CI health status using the CiMonitor library.
Designed for use in Woodpecker monitor-flow pipelines.

Usage:
  PYTHONPATH=src python3 scripts/woodpecker_ci_status.py
  PYTHONPATH=src python3 scripts/woodpecker_ci_status.py --json
  PYTHONPATH=src python3 scripts/woodpecker_ci_status.py --dry-run
"""

from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime
from typing import Any

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from homelab.monitor.ci import CiMonitor


def format_status(status: Any) -> str:
    lines: list[str] = []
    lines.append(f"Timestamp: {status.timestamp}")
    lines.append(f"Health: {'OK' if status.healthy else 'ISSUES DETECTED'}")
    lines.append(f"Summary: {status.summary}")
    lines.append("")

    lines.append("Agents:")
    if status.agents.error:
        lines.append(f"  Error: {status.agents.error}")
    else:
        lines.append(f"  Total: {status.agents.total} | Alive: {status.agents.alive} | Stale: {status.agents.stale}")
        for a in status.agents.agents:
            icon_map = {"alive": "OK", "stale": "STALE", "unknown": "?"}
            icon = icon_map.get(a.status, "?")
            lines.append(f"  [{icon}] {a.name} (id={a.id})")
            if a.last_contact_seconds_ago is not None:
                lines.append(f"       last_contact: {a.last_contact_seconds_ago:.0f}s ago")
            if a.capacity is not None:
                lines.append(f"       capacity: {a.capacity}")

    lines.append("")
    lines.append("Repos:")
    for r in status.repos:
        if r.error:
            lines.append(f"  [ERR] {r.name}: {r.error}")
            continue
        if r.latest_pipeline:
            icon_map = {"success": "OK", "failure": "FAIL", "error": "ERR", "running": "RUN"}
            icon = icon_map.get(r.latest_pipeline.status, "?")
            lines.append(f"  [{icon}] {r.name} (#{r.latest_pipeline.number} {r.latest_pipeline.status})")
        else:
            lines.append(f"  [--] {r.name}: no pipelines")
        lines.append(f"       pending={r.pending_count} running={r.running_count} failures={r.failure_count}")

    return "\n".join(lines)


def to_json(status: Any) -> str:
    data = {
        "timestamp": status.timestamp,
        "healthy": status.healthy,
        "summary": status.summary,
        "agents": {
            "total": status.agents.total,
            "alive": status.agents.alive,
            "stale": status.agents.stale,
            "error": status.agents.error,
            "list": [
                {
                    "id": a.id,
                    "name": a.name,
                    "status": a.status,
                    "last_contact_seconds_ago": a.last_contact_seconds_ago,
                    "last_work_seconds_ago": a.last_work_seconds_ago,
                    "capacity": a.capacity,
                }
                for a in status.agents.agents
            ],
        },
        "repos": [
            {
                "name": r.name,
                "owner": r.owner,
                "repo_id": r.repo_id,
                "error": r.error,
                "latest_pipeline": {
                    "number": r.latest_pipeline.number,
                    "status": r.latest_pipeline.status,
                    "event": r.latest_pipeline.event,
                    "branch": r.latest_pipeline.branch,
                } if r.latest_pipeline else None,
                "pending_count": r.pending_count,
                "running_count": r.running_count,
                "failure_count": r.failure_count,
            }
            for r in status.repos
        ],
    }
    return json.dumps(data, indent=2, default=str)


def main() -> int:
    dry_run = "--dry-run" in sys.argv
    json_output = "--json" in sys.argv

    if not json_output:
        print(f"[Woodpecker CI Status] {datetime.now(UTC).isoformat()}")
    if dry_run:
        print("[DRY-RUN] No changes will be made")

    try:
        monitor = CiMonitor.from_env()
    except Exception as e:  # noqa: BLE001  # Init kann vielfältig fehlschlagen; Skript soll sauber mit Fehler enden
        print(f"[FAIL] CiMonitor init error: {e}", file=sys.stderr)
        return 1

    try:
        status = monitor.get_status()
    except Exception as e:  # noqa: BLE001  # Status-Abfrage kann vielfältig fehlschlagen; sauber mit Fehler enden
        print(f"[FAIL] Status check error: {e}", file=sys.stderr)
        return 1

    if json_output:
        print(to_json(status))
    else:
        print(format_status(status))
        if not status.healthy:
            print(f"\n[RESULT] Unhealthy — agent_stale={status.agents.stale}, agent_error={status.agents.error is not None}")
        else:
            print("\n[RESULT] All healthy")

    return 0 if status.healthy else 1


if __name__ == "__main__":
    sys.exit(main())
