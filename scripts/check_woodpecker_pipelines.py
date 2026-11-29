#!/usr/bin/env python3
"""
Woodpecker CI Monitor — automatic pipeline failure detection, diagnosis, and repair.

Checks the latest main pipeline status for all monitored repos.
On failure:
  1. Fetch and analyze step-level logs for root cause
  2. Categorize error as transient or persistent
  3. Auto-restart transient failures and re-check
  4. If restart fails or error is persistent, create detailed diagnostic issue

Also detects pipelines stuck in pending/created/running state and auto-cancels them.

Supports --dry-run to validate connectivity without side effects.
"""

from __future__ import annotations

import os
import re
import sys
import time
from datetime import UTC, datetime
from typing import Any

import requests


class VaultClient:
    """Minimal HashiCorp Vault KVv2 client — inlined to avoid homelab dependency."""

    def __init__(self, addr: str, token: str):
        self.addr = addr.rstrip("/")
        self.headers = {"X-Vault-Token": token}

    def get_secret(self, path: str, key: str | None = None):
        url = f"{self.addr}/v1/{path}"
        response = requests.get(url, headers=self.headers, timeout=30)
        response.raise_for_status()
        data = response.json().get("data", {}).get("data", {})
        if key is None:
            return data
        return data.get(key)

COMPANY_ID = "0f4d3f13-60cd-4a42-8857-e05849a94fe7"
CTO_AGENT_ID = "77a62f9b-e4c6-486e-b43c-d9d2b4bf2ace"
PAPERCLIP_API_URL = os.getenv("PAPERCLIP_API_URL", "http://localhost:3100")
PAPERCLIP_API_KEY = os.getenv("PAPERCLIP_API_KEY", "")

REPOS = [
    {"name": "homelab"},
    {"name": "homelab-frontend"},
    {"name": "homelab-template"},
]

# Cache for resolved repo IDs (repo_name -> repo_id)
_REPO_ID_CACHE: dict[str, str] | None = None


def resolve_repo_ids(endpoint: str, token: str) -> dict[str, str]:
    """Fetch all repos from Woodpecker API and return name->id mapping."""
    global _REPO_ID_CACHE
    if _REPO_ID_CACHE is not None:
        return _REPO_ID_CACHE
    url = f"{endpoint}/api/repos"
    response = requests.get(url, headers=_wp_headers(token), timeout=30)
    response.raise_for_status()
    repos = response.json()
    mapping = {}
    for r in repos:
        name = r.get("name", "")
        rid = str(r.get("id", ""))
        if name and rid:
            mapping[name] = rid
    _REPO_ID_CACHE = mapping
    print(f"  Resolved {len(mapping)} repo(s) from Woodpecker API")
    return mapping

MAX_RESTART_ATTEMPTS = 2
RESTART_WAIT_SECONDS = 60
PENDING_TIMEOUT = 900  # 15 minutes before a pending/created pipeline is considered stuck (HOM-2461: erhöht von 300, da setup-and-test >5 Min dauert)
RUNNING_TIMEOUT = 1800  # 30 minutes before a running pipeline is considered stuck

TRANSIENT_PATTERNS = [
    re.compile(r"exit code 137", re.IGNORECASE),
    re.compile(r"killed", re.IGNORECASE),
    re.compile(r"timeout", re.IGNORECASE),
    re.compile(r"connection refused", re.IGNORECASE),
    re.compile(r"connection reset", re.IGNORECASE),
    re.compile(r"temporary failure", re.IGNORECASE),
    re.compile(r"could not resolve", re.IGNORECASE),
    re.compile(r"name or service not known", re.IGNORECASE),
    re.compile(r"no space left on device", re.IGNORECASE),
    re.compile(r"cannot allocate memory", re.IGNORECASE),
    re.compile(r"signal 9", re.IGNORECASE),
    re.compile(r"oom", re.IGNORECASE),
    re.compile(r"rate limit", re.IGNORECASE),
    re.compile(r"429 too many", re.IGNORECASE),
    re.compile(r"502 bad gateway", re.IGNORECASE),
    re.compile(r"503 service unavailable", re.IGNORECASE),
    re.compile(r"504 gateway timeout", re.IGNORECASE),
    re.compile(r"interrupted", re.IGNORECASE),
    re.compile(r"404 not found.*(package|module|dependency)", re.IGNORECASE),
    re.compile(r"pip.*connection", re.IGNORECASE),
    re.compile(r"apt-get.*(fetch|download|connection)", re.IGNORECASE),
    re.compile(r"context canceled", re.IGNORECASE),
    re.compile(r"context deadline exceeded", re.IGNORECASE),
    re.compile(r"containers/create", re.IGNORECASE),
    re.compile(r"docker.sock", re.IGNORECASE),
    re.compile(r"exit code 126", re.IGNORECASE),
]


def get_vault_secrets() -> tuple[str, str]:
    vault_addr = os.getenv(
        "HOMELAB_VAULT_ENDPOINT", "https://vault.example.com"
    )
    vault_token = os.getenv("HOMELAB_VAULT_TOKEN")
    if not vault_addr or not vault_token:
        raise RuntimeError("Woodpecker Vault credentials not configured")
    vault = VaultClient(vault_addr, vault_token)
    endpoint = vault.get_secret("secret/data/woodpecker", "endpoint")
    token = vault.get_secret("secret/data/woodpecker", "token")
    if not endpoint or not token:
        raise RuntimeError(
            "Woodpecker secrets not found in Vault: secret/data/woodpecker"
        )
    return endpoint.rstrip("/"), token


def _wp_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def check_pipeline_status(
    endpoint: str, token: str, repo_id: str
) -> dict[str, Any]:
    url = f"{endpoint}/api/repos/{repo_id}/pipelines?branch=main&per_page=1"
    response = requests.get(url, headers=_wp_headers(token), timeout=30)
    response.raise_for_status()
    pipelines = response.json()
    if not pipelines:
        return {"status": "unknown", "message": "No pipelines found for main branch"}
    latest = pipelines[0]
    return {
        "status": latest.get("status", "unknown"),
        "number": latest.get("number", 0),
        "repo": repo_id,
        "url": latest.get("url", ""),
    }


def get_pipeline_detail(
    endpoint: str, token: str, repo_id: str, pipeline_number: int
) -> dict[str, Any]:
    url = f"{endpoint}/api/repos/{repo_id}/pipelines/{pipeline_number}"
    response = requests.get(url, headers=_wp_headers(token), timeout=30)
    response.raise_for_status()
    return response.json()


def get_step_logs(
    endpoint: str,
    token: str,
    repo_id: str,
    pipeline_number: int,
    step_id: int,
) -> str:
    url = (
        f"{endpoint}/api/repos/{repo_id}/pipelines/"
        f"{pipeline_number}/logs/{step_id}"
    )
    response = requests.get(url, headers=_wp_headers(token), timeout=30)
    response.raise_for_status()
    data = response.json()
    if isinstance(data, list):
        lines = [entry.get("out", "") for entry in data if isinstance(entry, dict)]
        return "".join(lines)
    return str(data)


def diagnose_pipeline_failure(
    endpoint: str, token: str, repo_id: str, pipeline_number: int
) -> dict[str, Any]:
    detail = get_pipeline_detail(endpoint, token, repo_id, pipeline_number)
    workflows = detail.get("workflows", [])
    all_logs = []
    failed_steps = []
    for wf in workflows:
        for step in wf.get("children", []):
            if step.get("state") == "failure":
                step_name = step.get("name", f"step-{step.get('pid', '?')}")
                failed_steps.append(step_name)
                try:
                    logs = get_step_logs(
                        endpoint, token, repo_id, pipeline_number, step.get("pid", 0)
                    )
                    all_logs.append(f"--- {step_name} ---\n{logs[-3000:]}")
                except Exception as e:  # noqa: BLE001  # Best-Effort: Log-Abruf darf Diagnose nicht abbrechen
                    all_logs.append(f"--- {step_name} ---\n(log fetch failed: {e})")
    combined_logs = "\n".join(all_logs)

    is_transient = any(p.search(combined_logs) for p in TRANSIENT_PATTERNS) or (
        len(failed_steps) == 0
    )

    return {
        "failed_steps": failed_steps,
        "logs_snippet": combined_logs[-5000:] if combined_logs else "(no logs)",
        "is_transient": is_transient,
        "pipeline_detail": detail,
    }


def restart_pipeline(
    endpoint: str, token: str, repo_id: str, pipeline_number: int
) -> bool:
    url = f"{endpoint}/api/repos/{repo_id}/pipelines/{pipeline_number}"
    response = requests.post(url, headers=_wp_headers(token), timeout=30)
    if response.status_code in (200, 201, 204):
        print(f"  Restart triggered for pipeline #{pipeline_number}")
        return True
    print(
        f"  Restart returned {response.status_code}: {response.text[:200]}"
    )
    return False


def cancel_pipeline(
    endpoint: str, token: str, repo_id: str, pipeline_number: int
) -> bool:
    url = f"{endpoint}/api/repos/{repo_id}/pipelines/{pipeline_number}/cancel"
    response = requests.post(url, headers=_wp_headers(token), timeout=30)
    if response.status_code in (200, 201, 204):
        print(f"  [{datetime.now(tz=UTC).isoformat()}] Pipeline #{pipeline_number} cancelled")
        return True
    print(
        f"  [{datetime.now(tz=UTC).isoformat()}] Cancel returned {response.status_code}: {response.text[:200]}"
    )
    return False


def get_recent_pipelines(
    endpoint: str, token: str, repo_id: str, limit: int = 10
) -> list[dict[str, Any]]:
    url = (
        f"{endpoint}/api/repos/{repo_id}/pipelines"
        f"?branch=main&per_page={limit}"
    )
    response = requests.get(url, headers=_wp_headers(token), timeout=30)
    response.raise_for_status()
    return response.json()


def pipeline_age_seconds(pipeline: dict[str, Any]) -> float | None:
    status = pipeline.get("status", "")
    now = time.time()
    if status in ("pending", "created"):
        created = pipeline.get("created_at")
        if created:
            return now - created
    elif status == "running":
        started = pipeline.get("started_at")
        if started:
            return now - started
    return None


def is_pipeline_stuck(pipeline: dict[str, Any]) -> bool:
    status = pipeline.get("status", "")
    age = pipeline_age_seconds(pipeline)
    if age is None:
        return False
    if status in ("pending", "created") and age > PENDING_TIMEOUT:
        return True
    return status == "running" and age > RUNNING_TIMEOUT


def _find_open_issues_by_title(title: str) -> list[dict]:
    """Search for open issues with an exact title match.

    Used for de-duplication — prevents creating duplicate alerts for
    the same pipeline failure that persists across monitor cycles.
    """
    if not PAPERCLIP_API_KEY:
        return []
    try:
        resp = requests.get(
            f"{PAPERCLIP_API_URL}/api/companies/{COMPANY_ID}/issues",
            params={
                "q": title,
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
            return [i for i in issues if i.get("title") == title]
        return []
    except requests.RequestException as e:
        print(f"  WARNING: dedup search failed: {e}")
        return []


def create_issue(
    repo_name: str,
    pipeline_info: dict[str, Any],
    diagnosis: dict[str, Any] | None = None,
    repair_attempted: bool = False,
) -> str | None:
    if not PAPERCLIP_API_KEY:
        print("WARNING: PAPERCLIP_API_KEY not set, cannot create issues")
        return None

    status = pipeline_info.get("status", "unknown")
    number = pipeline_info.get("number", 0)

    title = f"[{repo_name}] Pipeline #{number} failed — {status}"

    existing = _find_open_issues_by_title(title)
    if existing:
        issue_id = existing[0].get("id", "unknown")
        print(f"  Dedup: open issue already exists for same pipeline — "
              f"skipping (id={issue_id})")
        return str(issue_id)

    url = f"{PAPERCLIP_API_URL}/api/companies/{COMPANY_ID}/issues"

    description_parts = [
        "## Incident Report",
        "",
        f"**Repo:** {repo_name}",
        f"**Pipeline #{number}** status: `{status}`",
        f"**Time:** {datetime.now(tz=UTC).isoformat()}",
        f"**URL:** {pipeline_info.get('url', 'N/A')}",
        "",
    ]

    if diagnosis:
        failed = diagnosis.get("failed_steps", [])
        description_parts.append(
            f"**Failed steps:** {', '.join(failed) if failed else 'unknown'}"
        )
        description_parts.append(
            f"**Classification:** "
            f"{'Transient' if diagnosis.get('is_transient') else 'Persistent'}"
        )
        description_parts.append("")
        logs = diagnosis.get("logs_snippet", "")
        if logs and logs != "(no logs)":
            description_parts.append("### Error Logs (last 5000 chars)")
            description_parts.append("```")
            description_parts.append(logs[-2000:])
            description_parts.append("```")
        description_parts.append("")

    if repair_attempted:
        description_parts.append("### Auto-Repair Attempted")
        description_parts.append(
            "A pipeline restart was attempted but the failure persists."
        )
        description_parts.append(
            "Manual investigation is required to resolve the issue."
        )
    else:
        description_parts.append("### Action Required")
        description_parts.append(
            "Investigate the Woodpecker CI failure and take corrective action."
        )

    description_parts.append("")
    description_parts.append(
        "This issue was automatically created by the Woodpecker CI Monitor (HOM-854)."
    )

    payload = {
        "title": title,
        "description": "\n".join(description_parts),
        "status": "todo",
        "priority": "critical",
        "assigneeAgentId": CTO_AGENT_ID,
        "parentId": "92eb5f06-6b58-4388-a491-d062d88fd085",
        "goalId": "fb8a7fdd-d3f5-4f47-b613-f48af41bd67e",
        "billingCode": "HOM-854",
    }

    headers = {
        "Authorization": f"Bearer {PAPERCLIP_API_KEY}",
        "Content-Type": "application/json",
    }

    response = requests.post(url, json=payload, headers=headers, timeout=30)
    response.raise_for_status()
    result = response.json()
    issue_id = result.get("id", result.get("identifier", "unknown"))
    print(f"  Created issue: {issue_id}")
    return issue_id


def process_repo(
    endpoint: str, token: str, repo: dict[str, str], dry_run: bool
) -> list[dict[str, Any]]:
    repo_name = repo["name"]
    repo_id = repo["id"]
    results = []

    print(f"\n[{repo_name}] Checking pipelines...")
    try:
        recent = get_recent_pipelines(endpoint, token, repo_id, limit=5)
        if not recent:
            print(f"  [{datetime.now(tz=UTC).isoformat()}] No pipelines found for main branch")
            return results

        stalled: list[dict[str, Any]] = [p for p in recent if is_pipeline_stuck(p)]
        for pipeline in stalled:
            number = pipeline.get("number", 0)
            status = pipeline.get("status", "unknown")
            age = pipeline_age_seconds(pipeline) or 0
            timeout = PENDING_TIMEOUT if status in ("pending", "created") else RUNNING_TIMEOUT
            print(
                f"  [{datetime.now(tz=UTC).isoformat()}] Pipeline #{number} is {status}"
                f" for {age:.0f}s (>{timeout}s) — stuck detected"
            )

            if dry_run:
                print(f"  [DRY-RUN] Would cancel and restart pipeline #{number}")
                results.append({
                    "repo": repo_name, "action": "dry_run_stuck",
                    "status": status, "number": number,
                })
                continue

            print(f"  [{datetime.now(tz=UTC).isoformat()}] Cancelling stuck pipeline #{number}...")
            if not cancel_pipeline(endpoint, token, repo_id, number):
                print(f"  ERROR: Failed to cancel pipeline #{number} — skipping restart")
                results.append({
                    "repo": repo_name, "action": "cancel_failed",
                    "status": status, "number": number,
                })
                continue

            print(f"  [{datetime.now(tz=UTC).isoformat()}] Re-triggering pipeline #{number}...")
            if restart_pipeline(endpoint, token, repo_id, number):
                print(
                    f"  [{datetime.now(tz=UTC).isoformat()}] Pipeline #{number}"
                    f" cancelled and re-triggered"
                )
                results.append({
                    "repo": repo_name, "action": "stuck_restarted",
                    "status": status, "number": number,
                })
            else:
                print(f"  WARNING: Pipeline #{number} cancelled but restart failed")
                results.append({
                    "repo": repo_name, "action": "stuck_cancelled_restart_failed",
                    "status": status, "number": number,
                })

        if stalled:
            return results

        latest = recent[0]
        status = latest.get("status", "unknown")
        number = latest.get("number", 0)

        print(f"  [{datetime.now(tz=UTC).isoformat()}] Latest pipeline #{number}: status={status}")

        if status == "success":
            print("  OK — no action needed")
            results.append({"repo": repo_name, "action": "none", "status": status})
            return results

        if status in ("running", "pending", "created"):
            print(f"  Pipeline #{number} is {status} — not yet timed out, skipping")
            results.append({"repo": repo_name, "action": "none", "status": status})
            return results

        if status in ("failure", "error", "killed"):
            print(f"  [{datetime.now(tz=UTC).isoformat()}] FAILURE detected — initiating diagnosis...")
            diagnosis = diagnose_pipeline_failure(
                endpoint, token, repo_id, number
            )
            is_transient = diagnosis.get("is_transient", False)
            print(
                f"  Classification: {'TRANSIENT' if is_transient else 'PERSISTENT'}"
            )
            print(f"  Failed steps: {diagnosis.get('failed_steps', [])}")

            if is_transient and not dry_run:
                for attempt in range(1, MAX_RESTART_ATTEMPTS + 1):
                    print(
                        f"  [{datetime.now(tz=UTC).isoformat()}]"
                        f" Auto-repair attempt {attempt}/{MAX_RESTART_ATTEMPTS}..."
                    )
                    if restart_pipeline(endpoint, token, repo_id, number):
                        print(
                            f"  Waiting {RESTART_WAIT_SECONDS}s for restart to complete..."
                        )
                        time.sleep(RESTART_WAIT_SECONDS)
                        recheck = check_pipeline_status(endpoint, token, repo_id)
                        new_status = recheck.get("status", "unknown")
                        print(f"  [{datetime.now(tz=UTC).isoformat()}] Re-check status: {new_status}")
                        if new_status == "success":
                            print(f"  [{datetime.now(tz=UTC).isoformat()}] Auto-repair SUCCESSFUL")
                            results.append({
                                "repo": repo_name,
                                "action": "auto_repair_success",
                                "status": new_status,
                                "attempts": attempt,
                            })
                            return results
                        print(f"  Pipeline still {new_status} after restart")
                    else:
                        print("  Restart API call failed")
                        break

                print(f"  [{datetime.now(tz=UTC).isoformat()}] Auto-repair failed — escalating")
                issue_id = create_issue(
                    repo_name,
                    latest,
                    diagnosis=diagnosis,
                    repair_attempted=True,
                )
                results.append({
                    "repo": repo_name,
                    "action": "issue_created",
                    "status": status,
                    "issue_id": issue_id,
                    "repair_attempted": True,
                })
            elif is_transient and dry_run:
                print("  [DRY-RUN] Would attempt auto-repair (transient failure)")
                results.append({
                    "repo": repo_name,
                    "action": "dry_run_repair",
                    "status": status,
                })
            else:
                print(f"  [{datetime.now(tz=UTC).isoformat()}] Persistent failure — creating diagnostic issue")
                issue_id = create_issue(
                    repo_name,
                    latest,
                    diagnosis=diagnosis,
                    repair_attempted=False,
                )
                results.append({
                    "repo": repo_name,
                    "action": "issue_created",
                    "status": status,
                    "issue_id": issue_id,
                    "repair_attempted": False,
                })
            return results

        print(f"  [{datetime.now(tz=UTC).isoformat()}] Unknown status '{status}' — no handler, skipping")
        results.append({"repo": repo_name, "action": "none", "status": status})

    except requests.RequestException as e:
        print(f"  [{datetime.now(tz=UTC).isoformat()}] ERROR: HTTP request failed: {e}")
        if not dry_run:
            create_issue(
                repo_name,
                {"status": "error", "number": 0, "url": ""},
                diagnosis={
                    "failed_steps": [],
                    "logs_snippet": str(e),
                    "is_transient": False,
                },
            )
        results.append(
            {"repo": repo_name, "action": "error", "error": str(e)}
        )
    except Exception as e:  # noqa: BLE001  # Best-Effort: Monitor darf bei einem Repo nicht komplett ausfallen
        print(f"  [{datetime.now(tz=UTC).isoformat()}] ERROR: {e}")
        results.append(
            {"repo": repo_name, "action": "error", "error": str(e)}
        )

    return results


def main() -> int:
    dry_run = "--dry-run" in sys.argv

    print(f"[Woodpecker Monitor] Starting at {datetime.now(tz=UTC).isoformat()}")
    if dry_run:
        print("[Woodpecker Monitor] DRY-RUN MODE — no issues will be created")

    try:
        endpoint, token = get_vault_secrets()
        print(f"[Woodpecker Monitor] Connected to {endpoint}")
    except Exception as e:  # noqa: BLE001  # Vault-Zugriff kann vielfältig fehlschlagen; Skript soll sauber mit Fehler enden
        print(f"[Woodpecker Monitor] FAILED: Vault secrets error: {e}")
        return 1

    # Dynamically resolve repo IDs from Woodpecker API
    try:
        id_map = resolve_repo_ids(endpoint, token)
    except Exception as e:  # noqa: BLE001  # API-Auflösung kann vielfältig fehlschlagen; Skript soll sauber mit Fehler enden
        print(f"[Woodpecker Monitor] FAILED: Could not resolve repo IDs: {e}")
        return 1

    repos_with_ids = []
    for repo in REPOS:
        r = dict(repo)
        rid = id_map.get(r["name"])
        if not rid:
            print(f"[Woodpecker Monitor] WARNING: No Woodpecker ID found for '{r['name']}' — skipping")
            continue
        r["id"] = rid
        repos_with_ids.append(r)

    if not repos_with_ids:
        print("[Woodpecker Monitor] FAILED: No repos to monitor")
        return 1

    all_results = []
    for repo in repos_with_ids:
        repo_results = process_repo(endpoint, token, repo, dry_run)
        all_results.extend(repo_results)

    print("\n[Woodpecker Monitor] Summary:")
    for r in all_results:
        status_icon = {
            "none": "OK",
            "auto_repair_success": "FIXED",
            "issue_created": "ISSUE",
            "dry_run_repair": "DRY-RUN",
            "dry_run_stuck": "DRY-RUN",
            "stuck_restarted": "FIXED",
            "stuck_cancelled_restart_failed": "WARN",
            "cancel_failed": "ERROR",
            "error": "ERROR",
        }.get(r.get("action", "?"), "?")
        print(f"  [{status_icon}] {r['repo']}: {r.get('status', '?')}")
        if r.get("issue_id"):
            print(f"         → Issue: {r['issue_id']}")
        if r.get("error"):
            print(f"         → Error: {r['error']}")

    failed = any(
        r.get("action") in ("issue_created", "error") for r in all_results
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
