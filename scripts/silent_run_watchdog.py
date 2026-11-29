#!/usr/bin/env python3
"""
Silent-Run-Watchdog (HOM-2514).

Erkennt Silent Runs (>2h, <1000B stdout) pro Agent und eskaliert
per DCO-Issue mit Deduplication. Verwendet 4-Wege-Klassifikation.

CI-Status: Aktiv (HOM-2720)

Usage:
  python3 scripts/silent_run_watchdog.py
  python3 scripts/silent_run_watchdog.py --dry-run
  python3 scripts/silent_run_watchdog.py --verbose
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from typing import Any

import requests

COMPANY_ID = os.getenv("PAPERCLIP_COMPANY_ID", "")
PAPERCLIP_API_URL = os.getenv("PAPERCLIP_API_URL", "http://localhost:3100")
PAPERCLIP_API_KEY = os.getenv("PAPERCLIP_API_KEY", "")

INSTANCE_DIR = "/home/paperclip/.paperclip/instances/default"
RUN_LOGS_DIR = f"{INSTANCE_DIR}/data/run-logs"
SERVER_LOG = f"{INSTANCE_DIR}/logs/server.log"

SILENT_THRESHOLD_BYTES = 1000
SILENT_THRESHOLD_SECONDS = 7200
SERVER_LOG_WINDOW_SECONDS = 7200

DCO_AGENT_ID = "3b48fa2c-4462-4f12-a496-9e4f47bb8229"
CEO_AGENT_ID = "e0210eb8-42c7-4804-8b9d-b6d70d54c585"
PARENT_ISSUE_ID = "92eb5f06-6b58-4388-a491-d062d88fd085"
GOAL_ID = "fb8a7fdd-d3f5-4f47-b613-f48af41bd67e"
BILLING_CODE = "HOM-2514"

STATE_FILE = os.getenv("SILENT_WATCHDOG_STATE", "/tmp/silent_run_watchdog_state.json")
SILENT_API_CONSECUTIVE_LIMIT = 2

DISPOSITION_COMMENT_RE = re.compile(
    r"(?i)(done|resolved|abgeschlossen|disposition|run released)"
)
INELIGIBLE_AUTO_RESOLVE_STATUSES = {"in_progress"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _age_seconds(started_at_str: str) -> float:
    try:
        start = datetime.fromisoformat(started_at_str.replace("Z", "+00:00"))
        return (_now() - start).total_seconds()
    except (ValueError, AttributeError):
        return 0.0


def _load_state() -> list[dict[str, Any]]:
    try:
        with open(STATE_FILE) as f:
            data = json.load(f)
            return data.get("classifications", [])
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return []


def _save_state(classifications: list[dict[str, Any]]) -> None:
    try:
        with open(STATE_FILE, "w") as f:
            json.dump({
                "classifications": classifications,
                "updated_at": _now().isoformat(),
            }, f)
    except OSError:
        pass


def _detect_consecutive_silent_api(
    current: list[dict[str, Any]],
    previous: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    prev_by_agent: dict[str, dict[str, Any]] = {
        c["agent_id"]: c for c in previous
    }
    warnings: list[dict[str, Any]] = []
    for curr in current:
        if curr.get("classification") != "silent_api":
            continue
        prev = prev_by_agent.get(curr["agent_id"])
        if prev and prev.get("classification") == "silent_api":
            warnings.append(curr)
    return warnings


def create_ceo_loop_warning(
    run_id: str,
    agent_name: str,
    agent_id: str,
    stdout_bytes: int,
    dry_run: bool,
) -> str | None:
    title = f"[LOOP-WARNING] {agent_name} — silent_api in 2 aufeinanderfolgenden Zyklen"

    description = "\n".join([
        "## Silent-API Loop-Warning",
        "",
        f"**Run-ID:** `{run_id}`",
        f"**Agent:** {agent_name} ({agent_id})",
        f"**Stdout-Grösse:** {stdout_bytes} Bytes",
        "",
        "### Klassifikation",
        "`silent_api` in **2 aufeinanderfolgenden** Watchdog-Zyklen.",
        "Der Run schreibt aktiv stdout (>1000B), aber tätigt keine API-Calls mit eigener run-id.",
        "",
        "**Verdacht:** Der Agent könnte in einer Endlos-Reflection-Schleife stecken.",
        "",
        "### Erforderliche Aktion",
        "Bitte untersuchen und Massnahmen ergreifen (z. B. Run terminieren, Agent neustarten).",
        "",
        "---",
        "Automatisch erstellt vom Silent-Run-Watchdog (HOM-2514).",
    ])

    payload = {
        "title": title,
        "description": description,
        "status": "todo",
        "priority": "medium",
        "assigneeAgentId": CEO_AGENT_ID,
        "parentId": PARENT_ISSUE_ID,
        "goalId": GOAL_ID,
        "billingCode": BILLING_CODE,
    }

    if dry_run:
        print(f"  [DRY-RUN] Would create CEO Loop-Warning issue: {title}")
        return None

    try:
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
        print(f"  Created CEO Loop-Warning issue: {issue_id}")
        return issue_id
    except requests.RequestException as e:
        print(f"    [FAIL] CEO Loop-Warning issue creation error: {e}", file=sys.stderr)
        return None


def fetch_live_runs() -> list[dict[str, Any]]:
    resp = requests.get(
        f"{PAPERCLIP_API_URL}/api/companies/{COMPANY_ID}/live-runs",
        headers={
            "Authorization": f"Bearer {PAPERCLIP_API_KEY}",
            "Content-Type": "application/json",
        },
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    if isinstance(data, list):
        return data
    return []


def get_stdout_bytes(run_id: str, agent_id: str) -> int:
    log_path = f"{RUN_LOGS_DIR}/{COMPANY_ID}/{agent_id}/{run_id}.ndjson"
    try:
        return os.path.getsize(log_path)
    except FileNotFoundError:
        return 0
    except OSError:
        return 0


def check_api_activity(run_id: str) -> bool:
    try:
        snippet = f'x-paperclip-run-id":"{run_id}"'
        result = subprocess.run(
            ["grep", "-c", snippet, SERVER_LOG],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if result.returncode == 0 and result.stdout.strip():
            count = int(result.stdout.strip())
            return count > 0
        return False
    except (FileNotFoundError, subprocess.TimeoutExpired, ValueError):
        return False


def classify_run(
    run_id: str,
    agent_id: str,
    age_sec: float,
    stdout_bytes: int,
    api_active: bool,
) -> str:
    stdout_low = stdout_bytes < SILENT_THRESHOLD_BYTES

    if stdout_low and not api_active:
        return "silent_both"
    elif stdout_low and api_active:
        return "silent_stdout_only"
    elif not stdout_low and not api_active:
        return "silent_api"
    else:
        return "active"


def find_open_silent_issue(run_id: str) -> str | None:
    try:
        resp = requests.get(
            f"{PAPERCLIP_API_URL}/api/companies/{COMPANY_ID}/issues",
            params={
                "q": f"[SILENT-RUN] {run_id[:12]}",
                "status": "todo,in_progress,in_review,blocked",
            },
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
                title = issue.get("title", "")
                if run_id[:12] in title:
                    return str(issue.get("id", issue.get("identifier", "")))
    except requests.RequestException:
        return None
    return None


def create_silent_issue(
    run: dict[str, Any],
    classification: str,
    stdout_bytes: int,
    dry_run: bool,
) -> str | None:
    run_id = run.get("id", "unknown")
    agent_name = run.get("agentName", "unknown")
    agent_id = run.get("agentId", "unknown")
    started_at = run.get("startedAt", "?")[:19] if run.get("startedAt") else "?"
    age_min = int(
        _age_seconds(run.get("startedAt", _now().isoformat())) / 60
    )

    title = f"[SILENT-RUN] {run_id[:12]} — {agent_name} — silent {age_min}m"

    existing = find_open_silent_issue(run_id)
    if existing:
        print(f"  Dedup: open issue already exists ({existing}) — skipping")
        return existing

    description_parts = [
        "## Silent-Run-Watchdog Alert",
        "",
        f"**Klassifikation:** `{classification}`",
        f"**Run-ID:** `{run_id}`",
        f"**Agent:** {agent_name} ({agent_id})",
        f"**Gestartet:** {started_at}",
        f"**Alter:** {age_min} Minuten",
        f"**Stdout-Grösse:** {stdout_bytes} Bytes",
        f"**Threshold:** < {SILENT_THRESHOLD_BYTES} Bytes & > {SILENT_THRESHOLD_SECONDS}s Alter",
        "",
        "### 4-Wege-Klassifikation",
        "- `silent_both` — stdout < 1000B UND kein API-Call → **echter Silent Run**",
        "- `silent_stdout_only` — stdout < 1000B ABER API-Call(s) → kein Silent Run",
        "- `silent_api` — stdout aktiv ABER kein API-Call → niedrig flaggen",
        "- `active` — stdout >= 1000B → alles OK",
        "",
        "### Erforderliche Aktion",
        f"Der Run **{run_id[:12]}** von Agent **{agent_name}** ist als `{classification}` klassifiziert. Bitte untersuchen und Massnahmen ergreifen.",
        "",
        "---",
        "Automatisch erstellt vom Silent-Run-Watchdog (HOM-2514).",
    ]

    payload = {
        "title": title,
        "description": "\n".join(description_parts),
        "status": "todo",
        "priority": "high",
        "assigneeAgentId": DCO_AGENT_ID,
        "parentId": PARENT_ISSUE_ID,
        "goalId": GOAL_ID,
        "billingCode": BILLING_CODE,
    }

    if dry_run:
        print("  [DRY-RUN] Would create DCO issue:")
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
    print(f"  Created DCO issue: {issue_id}")
    return issue_id


def log_classification(
    run_id: str,
    agent_name: str,
    classification: str,
    stdout_bytes: int,
    api_active: bool,
) -> None:
    entry = json.dumps({
        "ts": _now().isoformat(),
        "event": "silent_run_classification",
        "run_id": run_id,
        "agent_name": agent_name,
        "classification": classification,
        "stdout_bytes": stdout_bytes,
        "api_active": api_active,
    })
    hint = ""
    if classification == "silent_api":
        hint = " — Possibly stuck in reflection loop, watch closely"
    print(f"  [CLASSIFY] {entry}{hint}")


def fetch_recovery_action_issues() -> list[dict[str, Any]]:
    try:
        resp = requests.get(
            f"{PAPERCLIP_API_URL}/api/companies/{COMPANY_ID}/issues",
            params={"status": "blocked,in_progress,in_review", "limit": 200},
            headers={
                "Authorization": f"Bearer {PAPERCLIP_API_KEY}",
                "Content-Type": "application/json",
            },
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, list):
            return []
        return [i for i in data if i.get("activeRecoveryAction")]
    except requests.RequestException:
        return []


def fetch_issue_comments(issue_id: str) -> list[dict[str, Any]]:
    try:
        resp = requests.get(
            f"{PAPERCLIP_API_URL}/api/issues/{issue_id}/comments",
            params={"order": "asc", "limit": 100},
            headers={
                "Authorization": f"Bearer {PAPERCLIP_API_KEY}",
                "Content-Type": "application/json",
            },
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, list):
            return data
        return data.get("comments", data.get("items", []))
    except requests.RequestException:
        return []


def find_disposition_comment(comments: list[dict[str, Any]]) -> dict[str, Any] | None:
    for c in comments:
        body = c.get("body", "")
        if isinstance(body, dict):
            body = json.dumps(body)
        if body and DISPOSITION_COMMENT_RE.search(body):
            return c
    return None


def auto_resolve_recovery_actions(verbose: bool, dry_run: bool) -> dict[str, int]:
    stats = {"checked": 0, "skipped_in_progress": 0, "auto_resolved": 0, "no_disposition": 0}

    print("\n[Rev 5] Auto-Resolve Recovery-Actions")
    candidates = fetch_recovery_action_issues()
    print(f"  Found {len(candidates)} issue(s) with activeRecoveryAction")

    for issue in candidates:
        issue_id = issue.get("id", "?")
        identifier = issue.get("identifier", "?")
        status = issue.get("status", "?")
        recovery_obj = issue.get("activeRecoveryAction") or {}
        recovery_created = recovery_obj.get("createdAt") if isinstance(recovery_obj, dict) else None
        stats["checked"] += 1

        if status in INELIGIBLE_AUTO_RESOLVE_STATUSES:
            print(f"  [{identifier}] recovery_action=skipped_status_in_progress (status={status})")
            stats["skipped_in_progress"] += 1
            continue

        comments = fetch_issue_comments(issue_id)
        dispo = find_disposition_comment(comments)
        if not dispo:
            print(f"  [{identifier}] no disposition comment — skip")
            stats["no_disposition"] += 1
            continue

        dispo_created = dispo.get("createdAt")
        if recovery_created and dispo_created:
            try:
                rc_dt = datetime.fromisoformat(recovery_created.replace("Z", "+00:00"))
                dc_dt = datetime.fromisoformat(dispo_created.replace("Z", "+00:00"))
                if rc_dt >= dc_dt:
                    print(f"  [{identifier}] disposition predates recovery_action — skip")
                    stats["no_disposition"] += 1
                    continue
            except (ValueError, AttributeError):
                pass

        if status == "done":
            eligible = True
            reason = "status_already_done"
        else:
            eligible = False
            reason = "no_status_change_after_disposition"
            dispo_found = False
            for c in comments:
                if c.get("id") == dispo.get("id"):
                    dispo_found = True
                    continue
                if dispo_found:
                    c_status_change = c.get("statusChange") or c.get("metadata", {}).get("statusChange")
                    if c_status_change:
                        eligible = True
                        reason = "status_change_after_disposition"
                        break

        if not eligible:
            print(f"  [{identifier}] not eligible ({reason}) — skip")
            stats["no_disposition"] += 1
            continue

        print(f"  [{identifier}] recovery_action=auto_resolved ({reason}) comment={dispo.get('id')}")
        stats["auto_resolved"] += 1

        if dry_run:
            print("    [DRY-RUN] Would PATCH issue to done")
            continue

        try:
            note = (
                f"Auto-Resolve via Silent-Run-Watchdog Rev 5: "
                f"recovery_action=auto_resolved ({reason}) "
                f"recovery_resolved_by_comment_id={dispo.get('id')}"
            )
            resp = requests.patch(
                f"{PAPERCLIP_API_URL}/api/issues/{issue_id}",
                json={"status": "done", "comment": note},
                headers={
                    "Authorization": f"Bearer {PAPERCLIP_API_KEY}",
                    "Content-Type": "application/json",
                },
                timeout=30,
            )
            resp.raise_for_status()
        except requests.RequestException as e:
            print(f"    [FAIL] PATCH error: {e}", file=sys.stderr)

    return stats


def main() -> int:
    dry_run = "--dry-run" in sys.argv
    verbose = "--verbose" in sys.argv

    if not COMPANY_ID or not PAPERCLIP_API_KEY:
        print("[FAIL] PAPERCLIP_COMPANY_ID and PAPERCLIP_API_KEY required", file=sys.stderr)
        return 1

    if not os.path.isdir(RUN_LOGS_DIR):
        print(f"[SKIP] Instance directory not found: {RUN_LOGS_DIR}")
        print("[SKIP] Silent-Run-Watchdog requires access to the Paperclip host filesystem.")
        print("[SKIP] Skipping — no local run logs available (CI mode).")
        return 0

    if dry_run:
        print("[DRY-RUN] No issues will be created")

    print(f"[Silent-Run-Watchdog] {_now().isoformat()}")

    rev5_stats = auto_resolve_recovery_actions(verbose, dry_run)
    if verbose:
        print(f"  Rev 5 stats: {rev5_stats}")

    try:
        runs = fetch_live_runs()
    except requests.RequestException as e:
        print(f"[FAIL] API error: {e}", file=sys.stderr)
        return 1

    if not runs:
        print("  No live runs — nothing to check")
        if verbose:
            print("[RESULT] All clear — no silent runs detected")
        return 0

    print(f"  Found {len(runs)} live run(s)")

    found_silent = False
    results: list[dict[str, Any]] = []

    for run in runs:
        run_id = run.get("id", "?")
        agent_id = run.get("agentId", "?")
        agent_name = run.get("agentName", "?")
        started_at = run.get("startedAt", "")

        age_sec = _age_seconds(started_at) if started_at else 0.0
        age_min = int(age_sec / 60)

        print(f"\n  [{agent_name}] Run {run_id[:12]} — age={age_min}m", end="")

        if age_sec < SILENT_THRESHOLD_SECONDS:
            print(" — too young, skipping")
            continue

        stdout_bytes = get_stdout_bytes(run_id, agent_id)
        print(f" stdout={stdout_bytes}B", end="")

        api_active = check_api_activity(run_id)
        print(f" api_active={api_active}", end="")

        classification = classify_run(
            run_id, agent_id, age_sec, stdout_bytes, api_active
        )
        print(f" → {classification}")

        log_classification(
            run_id, agent_name, classification, stdout_bytes, api_active
        )

        aktion = "keine"
        if classification == "silent_both":
            found_silent = True
            print(f"  ** Silent Run detected: {run_id[:12]} ({agent_name})")
            create_silent_issue(run, classification, stdout_bytes, dry_run=dry_run)
            aktion = "DCO-Eskalation"
        elif classification == "silent_api":
            aktion = "Loop beobachten"

        results.append({
            "run_id": run_id[:12],
            "agent_id": agent_id,
            "agent": agent_name,
            "classification": classification,
            "stdout_bytes": stdout_bytes,
            "api_active": api_active,
            "age_sec": int(age_sec),
            "aktion": aktion,
        })

    # Consecutive silent_api detection
    previous_state = _load_state()
    consecutive_warnings = _detect_consecutive_silent_api(results, previous_state)
    if consecutive_warnings:
        print(f"\n[Consecutive silent_api] {len(consecutive_warnings)} agent(s) detected")
        for w in consecutive_warnings:
            print(f"  ** Loop-Warning: {w['agent']} (Run {w['run_id']})")
            create_ceo_loop_warning(
                run_id=w["run_id"],
                agent_name=w["agent"],
                agent_id=w.get("agent_id", "?"),
                stdout_bytes=w["stdout_bytes"],
                dry_run=dry_run,
            )

    # Persist current state for next run
    _save_state(results)

    # Summary table
    if results:
        print("\n### Zusammenfassung")
        print("| run_id | agent | classification | stdout_bytes | api_active | age_sec | aktion |")
        print("|--------|-------|----------------|--------------|------------|---------|--------|")
        for r in results:
            print(f"| {r['run_id']} | {r['agent']} | {r['classification']} | {r['stdout_bytes']} | {r['api_active']} | {r['age_sec']} | {r['aktion']} |")

    if not found_silent and not consecutive_warnings:
        print("\n[RESULT] All clear — no silent runs detected")
    elif found_silent:
        print("\n[RESULT] Silent runs detected — DCO notified")
    if consecutive_warnings:
        print("[RESULT] Loop-Warnings created — CEO notified")

    return 0 if not found_silent else 1


if __name__ == "__main__":
    sys.exit(main())
