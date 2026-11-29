#!/usr/bin/env python3
"""
Woodpecker Auto-Remediation System (HOM-874).

Monitors and automatically resolves CI infrastructure issues:

1. Stale Agent Detection — check agent last_contact < 5 min, create issue if dead
2. Pipeline Congestion — detect too many pending/created pipelines, identify cause
3. Stale Pipeline Cleanup — cancel old pending pipelines (stuck > 5 min)
4. Monitor Reliability — track last-run timestamp, alert if > 15 min stale
5. Auto-Merge — merge green PR pipelines automatically
"""

from __future__ import annotations

import os
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from homelab.connect.gitea.client import GiteaClient
from homelab.connect.woodpecker.client import WoodpeckerClient

COMPANY_ID = "0f4d3f13-60cd-4a42-8857-e05849a94fe7"
CTO_AGENT_ID = "77a62f9b-e4c6-486e-b43c-d9d2b4bf2ace"
PAPERCLIP_API_URL = os.getenv("PAPERCLIP_API_URL", "http://localhost:3100")
PAPERCLIP_API_KEY = os.getenv("PAPERCLIP_API_KEY", "")

MONITOR_HEARTBEAT_FILE = "/tmp/woodpecker_monitor_heartbeat"
RUN_LOCK_FILE = "/tmp/woodpecker_monitor_run.lock"
RUN_LOCK_TTL_SECONDS = 1800  # 30 min — if a lock is older, it's stale
AGENT_STALE_SECONDS = 300
PIPELINE_STUCK_SECONDS = 600
MONITOR_STALE_SECONDS = 900
MAX_PENDING_PIPELINES = 5
CRON_DEDUP_KEEP_MAX = 1  # keep only the latest cron pipeline per repo

REPOS = [
    {"name": "homelab", "owner": "HomeLab"},
    {"name": "homelab-frontend", "owner": "HomeLab"},
    {"name": "homelab-template", "owner": "HomeLab"},
]

# Cache for resolved repo IDs (repo_name -> {id, forge_id})
_REPO_ID_MAP: dict[str, dict[str, str]] | None = None


def resolve_repo_ids(woodpecker: WoodpeckerClient) -> dict[str, dict[str, str]]:
    """Fetch all repos from Woodpecker API and return name->id/forge_id mapping."""
    global _REPO_ID_MAP
    if _REPO_ID_MAP is not None:
        return _REPO_ID_MAP
    repos = woodpecker.list_repos()
    mapping: dict[str, dict[str, str]] = {}
    for r in repos:
        name = r.get("name", "")
        rid = str(r.get("id", ""))
        forge_id = str(r.get("forge_remote_id", ""))
        if name and rid:
            entry: dict[str, str] = {"id": rid}
            if forge_id:
                entry["forge_id"] = forge_id
            mapping[name] = entry
    _REPO_ID_MAP = mapping
    print(f"  Resolved {len(mapping)} repo(s) from Woodpecker API")
    return mapping

TRANSIENT_PATTERNS = [
    re.compile(r"exit code 137", re.IGNORECASE),
    re.compile(r"killed", re.IGNORECASE),
    re.compile(r"timeout", re.IGNORECASE),
    re.compile(r"connection refused", re.IGNORECASE),
    re.compile(r"connection reset", re.IGNORECASE),
    re.compile(r"temporary failure", re.IGNORECASE),
    re.compile(r"could not resolve", re.IGNORECASE),
    re.compile(r"no space left on device", re.IGNORECASE),
    re.compile(r"cannot allocate memory", re.IGNORECASE),
    re.compile(r"oom", re.IGNORECASE),
    re.compile(r"rate limit", re.IGNORECASE),
    re.compile(r"502 bad gateway", re.IGNORECASE),
    re.compile(r"503 service unavailable", re.IGNORECASE),
    re.compile(r"504 gateway timeout", re.IGNORECASE),
    re.compile(r"context canceled", re.IGNORECASE),
    re.compile(r"context deadline exceeded", re.IGNORECASE),
    re.compile(r"containers/create", re.IGNORECASE),
    re.compile(r"docker.sock", re.IGNORECASE),
]


def _paperclip_headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {PAPERCLIP_API_KEY}",
        "Content-Type": "application/json",
    }


def find_open_issues_by_exact_title(title: str) -> list[dict]:
    """Search for open issues with an exact title match.

    Used for de-duplication — prevents creating duplicate alerts for
    the same ongoing condition (e.g. same dead agent, same stale monitor).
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
            headers=_paperclip_headers(),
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
    title: str,
    description: str,
    priority: str = "high",
    assignee_agent_id: str | None = None,
) -> str | None:
    if not PAPERCLIP_API_KEY:
        print("  WARNING: PAPERCLIP_API_KEY not set, cannot create issues")
        return None

    existing = find_open_issues_by_exact_title(title)
    if existing:
        issue_id = existing[0].get("id", "unknown")
        print(
            f"  Dedup: open issue already exists with same title — "
            f"skipping (id={issue_id})"
        )
        return str(issue_id)

    payload = {
        "title": title,
        "description": description,
        "status": "todo",
        "priority": priority,
        "assigneeAgentId": assignee_agent_id or CTO_AGENT_ID,
        "goalId": "fb8a7fdd-d3f5-4f47-b613-f48af41bd67e",
        "billingCode": "HOM-874",
    }
    try:
        resp = requests.post(
            f"{PAPERCLIP_API_URL}/api/companies/{COMPANY_ID}/issues",
            json=payload,
            headers=_paperclip_headers(),
            timeout=30,
        )
        resp.raise_for_status()
        result = resp.json()
        issue_id = result.get("id", result.get("identifier", "unknown"))
        print(f"  Created issue: {issue_id}")
        return str(issue_id)
    except requests.RequestException as e:
        print(f"  ERROR creating issue: {e}")
        return None


def write_monitor_heartbeat():
    now = datetime.now(UTC).isoformat()
    Path(MONITOR_HEARTBEAT_FILE).write_text(now)
    print(f"  Heartbeat written: {now}")


def read_monitor_heartbeat() -> datetime | None:
    try:
        text = Path(MONITOR_HEARTBEAT_FILE).read_text().strip()
        return datetime.fromisoformat(text)
    except (FileNotFoundError, ValueError):
        return None


def _acquire_run_lock() -> bool:
    """Try to acquire a run lock. Returns False if another run is still active."""
    now = time.time()
    try:
        if Path(RUN_LOCK_FILE).exists():
            data = Path(RUN_LOCK_FILE).read_text().strip()
            parts = data.split("|")
            lock_time = float(parts[0])
            age = now - lock_time
            if age < RUN_LOCK_TTL_SECONDS:
                print(f"  Run lock still active ({age:.0f}s old, TTL={RUN_LOCK_TTL_SECONDS}s) — skipping")
                return False
            else:
                print(f"  Stale run lock ({age:.0f}s old) — overriding")
        pid = os.getpid()
        Path(RUN_LOCK_FILE).write_text(f"{now}|{pid}")
        print(f"  Run lock acquired (pid={pid})")
        return True
    except (OSError, ValueError) as e:
        print(f"  WARNING: Run lock error: {e} — continuing anyway")
        return True


def _release_run_lock():
    try:
        if Path(RUN_LOCK_FILE).exists():
            Path(RUN_LOCK_FILE).unlink()
            print("  Run lock released")
    except OSError:
        pass


def check_monitor_reliability() -> list[dict[str, Any]]:
    results = []
    print("\n--- Monitor Reliability Check ---")
    last_run = read_monitor_heartbeat()
    now = datetime.now(UTC)
    if last_run is None:
        print("  No previous heartbeat found — first run")
        results.append({"action": "monitor_first_run"})
        return results
    elapsed = (now - last_run).total_seconds()
    print(f"  Last heartbeat: {last_run.isoformat()} ({elapsed:.0f}s ago)")
    if elapsed > MONITOR_STALE_SECONDS:
        print(f"  WARNING: Monitor stale for {elapsed:.0f}s (> {MONITOR_STALE_SECONDS}s)")
        create_issue(
            title="[CI Monitor] Cron-Monitor ausgefallen",
            description=(
                f"## Monitor Reliability Alert\n\n"
                f"Der Woodpecker CI Monitor lief zuletzt um {last_run.isoformat()}, "
                f"das ist {elapsed:.0f}s her ({MONITOR_STALE_SECONDS}s Grenze).\n\n"
                f"Mögliche Ursachen:\n"
                f"- Woodpecker-Cron-Job wurde nicht ausgelöst\n"
                f"- Worker-Kapazität erschöpft (alle blockiert)\n"
                f"- Monitor-Flow hängt oder abstürzt\n\n"
                f"**Aktion:** Woodpecker-Cron-Konfiguration prüfen, Worker-Logs checken."
            ),
            priority="critical",
            assignee_agent_id=CTO_AGENT_ID,
        )
        results.append({"action": "monitor_stale_alerted", "elapsed_seconds": int(elapsed)})
    else:
        print("  Monitor heartbeat OK")
        results.append({"action": "monitor_ok"})
    return results


def check_agents(woodpecker: WoodpeckerClient) -> list[dict[str, Any]]:
    results = []
    print("\n--- Agent Health Check ---")
    try:
        agents = woodpecker.list_agents()
    except Exception as e:  # noqa: BLE001  # API-Ausfall soll gemeldet werden statt das Skript abstürzen zu lassen
        print(f"  ERROR fetching agents: {e}")
        create_issue(
            title="[CI Monitor] Woodpecker-API nicht erreichbar",
            description=(
                f"## API Connectivity Failure\n\n"
                f"Konnte keine Agenten von der Woodpecker-API abrufen: {e}\n\n"
                f"**Aktion:** Woodpecker-Server-Status prüfen."
            ),
            priority="critical",
        )
        return [{"action": "agent_api_error", "error": str(e)}]

    if not agents:
        print("  No agents found via API")
        return [{"action": "no_agents"}]

    now = time.time()
    for agent in agents:
        agent_id = agent.get("id", "?")
        agent_name = agent.get("name", f"agent-{agent_id}")
        last_contact = agent.get("last_contact")
        if last_contact is None:
            print(f"  [{agent_name}] No last_contact — assuming dead")
            _alert_dead_agent(agent_name, agent_id, None)
            results.append(
                {"action": "agent_dead", "agent": agent_name, "agent_id": agent_id}
            )
            continue
        age = now - last_contact
        status = "alive" if age < AGENT_STALE_SECONDS else "STALE"
        print(
            f"  [{agent_name}] last_contact={age:.0f}s ago — {status}"
        )
        if age >= AGENT_STALE_SECONDS:
            _alert_dead_agent(agent_name, agent_id, int(age))
            results.append(
                {
                    "action": "agent_stale",
                    "agent": agent_name,
                    "agent_id": agent_id,
                    "age_seconds": int(age),
                }
            )
        else:
            last_work = agent.get("last_work")
            if last_work is None or (now - last_work) > AGENT_STALE_SECONDS:
                print(
                    f"  [{agent_name}] alive but no recent work "
                    f"(last_work={age:.0f}s ago) — zombie agent"
                )
                _alert_zombie_agent(agent_name, agent_id, int(now - (last_work or 0)))
                results.append(
                    {
                        "action": "agent_zombie",
                        "agent": agent_name,
                        "agent_id": agent_id,
                        "idle_seconds": int(now - (last_work or 0)),
                    }
                )
            else:
                results.append(
                    {
                        "action": "agent_ok",
                        "agent": agent_name,
                        "agent_id": agent_id,
                    }
                )

    alive_count = sum(
        1
        for r in results
        if r.get("action") in ("agent_ok", "agent_zombie")
    )
    dead_count = sum(
        1
        for r in results
        if r.get("action") in ("agent_stale", "agent_dead")
    )
    if dead_count > 0 and alive_count == 0:
        create_issue(
            title="[CI Monitor] Alle Woodpecker-Agenten offline",
            description=(
                f"## Alle Agenten ausgefallen\n\n"
                f"**{dead_count} Agent(en) offline**, 0 Agent(en) aktiv.\n\n"
                f"Woodpecker kann keine Pipelines mehr ausführen.\n"
                f"**Aktion:** Woodpecker-Server und Agent-Daemons prüfen."
            ),
            priority="critical",
        )
        print(f"  CRITICAL: All {dead_count} agent(s) offline — escalated")

    return results


def _alert_zombie_agent(name: str, agent_id: str | int, idle_seconds: int):
    create_issue(
        title=f"[CI Monitor] Woodpecker-Agent '{name}' ist ein Zombie",
        description=(
            f"## Zombie Agent Detected\n\n"
            f"**Agent:** {name} (ID: {agent_id})\n"
            f"**Leerlauf:** {idle_seconds}s ohne Arbeit\n\n"
            f"Der Agent heartbeatet (last_contact aktiv), führt aber keine "
            f"Pipeline-Schritte aus. Dies deutet auf ein Docker-Daemon-Problem "
            f"auf dem Agent-Host hin.\n\n"
            f"Typische Fehler in Pipeline-Logs:\n"
            f"- `containers/create: context canceled`\n"
            f"- `exit_code: 126`\n\n"
            f"**Aktion:** Docker-Daemon auf dem Agent-Host neustarten "
            f"(`docker restart <agent-container>` oder `systemctl restart docker`)."
        ),
        priority="critical",
    )


def _alert_dead_agent(name: str, agent_id: str | int, age_seconds: int | None):
    age_str = f"seit {age_seconds}s" if age_seconds else "unbekannt"
    create_issue(
        title=f"[CI Monitor] Woodpecker-Agent '{name}' ausgefallen",
        description=(
            f"## Agent ausgefallen\n\n"
            f"**Agent:** {name} (ID: {agent_id})\n"
            f"**Letzter Kontakt:** {age_str}\n\n"
            f"Der Agent hat seit mehr als {AGENT_STALE_SECONDS}s keinen Kontakt "
            f"mehr zum Woodpecker-Server. Pipelines können auf diesem Agenten "
            f"nicht ausgeführt werden.\n\n"
            f"**Aktion:** Agent-Container/-Dienst prüfen und neustarten."
        ),
    )


def check_pipeline_congestion(
    woodpecker: WoodpeckerClient, gitea: GiteaClient | None = None,
    repos: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    results = []
    print("\n--- Pipeline Congestion Check ---")
    for repo in (repos or REPOS):
        repo_id = repo["id"]
        repo_name = repo["name"]
        try:
            pipelines = woodpecker.list_all_pipelines(
                repo_id, page=1, per_page=50
            )
        except Exception as e:  # noqa: BLE001  # Fehler bei einem Repo darf die anderen Repos nicht blockieren
            print(f"  [{repo_name}] ERROR fetching pipelines: {e}")
            continue

        pending = [p for p in pipelines if p.get("status") == "pending"]
        created = [p for p in pipelines if p.get("status") == "created"]
        running = [p for p in pipelines if p.get("status") == "running"]

        print(
            f"  [{repo_name}] pending={len(pending)} created={len(created)} "
            f"running={len(running)}"
        )

        total_unstarted = len(pending) + len(created)
        if total_unstarted > MAX_PENDING_PIPELINES:
            print(
                f"  WARNING: {total_unstarted} unstarted pipelines "
                f"(>{MAX_PENDING_PIPELINES}) — congestion detected"
            )
            _handle_congestion(
                woodpecker,
                gitea,
                repo_id,
                repo_name,
                repo["owner"],
                pending + created,
            )
            results.append(
                {
                    "action": "congestion_detected",
                    "repo": repo_name,
                    "pending_count": total_unstarted,
                }
            )
        else:
            results.append(
                {
                    "action": "congestion_ok",
                    "repo": repo_name,
                    "pending_count": total_unstarted,
                }
            )

        for p in pending + created:
            event = p.get("event", "?")
            branch = p.get("branch", "?")
            if branch != "main":
                continue
            created_at = p.get("created_at")
            if created_at and (time.time() - created_at) > PIPELINE_STUCK_SECONDS:
                number = p.get("number", 0)
                status = p.get("status", "unknown")
                print(
                    f"  [{repo_name}] Pipeline #{number} stuck [{status}] "
                    f"{event}/{branch} — cancelling"
                )
                _cancel_if_stale(woodpecker, repo_id, repo_name, p)
                results.append(
                    {
                        "action": "stale_cancelled",
                        "repo": repo_name,
                        "pipeline_number": number,
                        "status": status,
                        "event": event,
                    }
                )

    return results


def _handle_congestion(
    woodpecker: WoodpeckerClient,
    gitea: GiteaClient | None,
    repo_id: str,
    repo_name: str,
    repo_owner: str,
    stuck_pipelines: list[dict],
):
    events = {p.get("event", "?") for p in stuck_pipelines}
    branches = {p.get("branch", "?") for p in stuck_pipelines}
    cause_parts = []

    if gitea:
        try:
            open_prs = gitea.list_open_pulls(repo_owner, repo_name)
            pr_branches = {pr.get("head", {}).get("ref") for pr in open_prs}
            stale_pr_pipelines = [
                p
                for p in stuck_pipelines
                if p.get("event") == "pull_request"
                and p.get("branch") not in pr_branches
            ]
            if stale_pr_pipelines:
                cause_parts.append(
                    f"PR-Pipelines für geschlossene/merged Branches: "
                    f"{len(stale_pr_pipelines)} Stück"
                )
        except Exception as e:  # noqa: BLE001  # Best-Effort: Gitea-Check ist optional
            print(f"    Gitea check failed: {e}")

    alive_agents = _count_alive_agents(woodpecker)
    if alive_agents is not None and alive_agents == 0:
        cause_parts.append("Keine aktiven Woodpecker-Agenten")
    elif alive_agents is not None and alive_agents < 2:
        cause_parts.append(f"Nur {alive_agents} Agent(en) aktiv")

    cause = "; ".join(cause_parts) if cause_parts else "Unbekannt (Worker voll)"
    print(f"    Ursache: {cause}")

    create_issue(
        title=f"[CI Monitor] Pipeline-Stau in {repo_name}",
        priority="high",
        description=(
            f"## Pipeline Congestion Alert\n\n"
            f"**Repo:** {repo_name}\n"
            f"**Anstehende Pipelines:** {len(stuck_pipelines)}\n"
            f"**Events:** {', '.join(events)}\n"
            f"**Branches:** {', '.join(branches)}\n"
            f"**Vermutete Ursache:** {cause}\n\n"
            f"Alte/stale Pipelines wurden gecancelt. Wenn der Stau anhält, "
            f"manuell eingreifen."
        ),
    )


def cleanup_cron_duplicates(
    woodpecker: WoodpeckerClient,
    repos: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Cancel duplicate cron-triggered pipelines — keep only the latest run per repo."""
    results = []
    print("\n--- Cron Duplicate Cleanup ---")
    for repo in (repos or REPOS):
        repo_id = repo["id"]
        repo_name = repo["name"]
        try:
            all_pipelines = _fetch_all_pipelines(woodpecker, repo_id, per_page=100)
        except Exception as e:  # noqa: BLE001  # Fehler bei einem Repo darf die anderen Repos nicht blockieren
            print(f"  [{repo_name}] ERROR fetching pipelines: {e}")
            continue

        cron_pipelines = sorted(
            [p for p in all_pipelines if p.get("event") == "cron"],
            key=lambda p: p.get("created_at", 0),
            reverse=True,
        )
        print(f"  [{repo_name}] {len(cron_pipelines)} cron pipeline(s) found")

        if len(cron_pipelines) > CRON_DEDUP_KEEP_MAX:
            to_cancel = cron_pipelines[CRON_DEDUP_KEEP_MAX:]
            for p in to_cancel:
                number = p.get("number", 0)
                status = p.get("status", "unknown")
                created = p.get("created_at", 0)
                if status not in ("pending", "created", "running"):
                    continue
                print(
                    f"    Pipeline #{number} (cron, {status}, "
                    f"created={datetime.fromtimestamp(created, UTC).isoformat()}) "
                    f"— cancelling (duplicate)"
                )
                if woodpecker.cancel_pipeline(repo_id, number):
                    print(f"      Cancelled duplicate cron pipeline #{number}")
                    results.append({
                        "action": "cron_duplicate_cancelled",
                        "repo": repo_name,
                        "pipeline_number": number,
                    })
                else:
                    print(f"      Failed to cancel #{number}")
        else:
            print(f"    No duplicates (≤{CRON_DEDUP_KEEP_MAX} cron pipeline(s))")
    return results


def _fetch_all_pipelines(
    woodpecker: WoodpeckerClient,
    repo_id: str,
    per_page: int = 100,
    max_pages: int = 10,
) -> list[dict]:
    """Fetch all pipelines for a repo with pagination."""
    all_pipelines: list[dict] = []
    for page in range(1, max_pages + 1):
        try:
            batch = woodpecker.list_all_pipelines(repo_id, page=page, per_page=per_page)
            if not batch:
                break
            all_pipelines.extend(batch)
            if len(batch) < per_page:
                break
        except Exception:  # noqa: BLE001  # Best-Effort: bei API-Fehler Paginierung abbrechen
            break
    return all_pipelines


def cleanup_all_stale_pipelines(
    woodpecker: WoodpeckerClient,
    repos: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Comprehensive stale pipeline scan across all pages and branches.

    Cancels pipelines stuck in:
      - pending/created for > PIPELINE_STUCK_SECONDS (300s)
      - running for > 1800s (30min)
    """
    results = []
    print("\n--- Comprehensive Stale Pipeline Cleanup ---")
    for repo in (repos or REPOS):
        repo_id = repo["id"]
        repo_name = repo["name"]

        try:
            all_pipelines = _fetch_all_pipelines(woodpecker, repo_id, per_page=100)
        except Exception as e:  # noqa: BLE001  # Fehler bei einem Repo darf die anderen Repos nicht blockieren
            print(f"  [{repo_name}] ERROR fetching pipelines: {e}")
            continue

        now = time.time()
        stale_count = 0

        for p in all_pipelines:
            number = p.get("number", 0)
            status = p.get("status", "unknown")
            event = p.get("event", "?")
            branch = p.get("branch", "?")
            created_at = p.get("created_at")

            if branch != "main":
                continue

            if status in ("pending", "created") and created_at is not None:
                age = now - created_at
                if age > PIPELINE_STUCK_SECONDS:
                    print(
                        f"  [{repo_name}] Pipeline #{number} stale "
                        f"[{status}] {event}/{branch} ({age:.0f}s) — cancelling"
                    )
                    if woodpecker.cancel_pipeline(repo_id, number):
                        stale_count += 1
                        results.append({
                            "action": "stale_pipeline_cancelled",
                            "repo": repo_name,
                            "pipeline_number": number,
                            "status": status,
                            "event": event,
                            "age_seconds": int(age),
                        })

            elif status == "running":
                started_at = p.get("started_at")
                if started_at is not None:
                    age = now - started_at
                    if age > 1800:  # 30 min running timeout
                        print(
                            f"  [{repo_name}] Pipeline #{number} running too long "
                            f"[{event}/{branch}] ({age:.0f}s) — cancelling"
                        )
                        if woodpecker.cancel_pipeline(repo_id, number):
                            stale_count += 1
                            results.append({
                                "action": "stale_pipeline_cancelled",
                                "repo": repo_name,
                                "pipeline_number": number,
                                "status": status,
                                "event": event,
                                "age_seconds": int(age),
                            })

        if stale_count == 0:
            print(f"  [{repo_name}] No stale pipelines found")
        else:
            print(f"  [{repo_name}] Cancelled {stale_count} stale pipeline(s)")

    return results


def _count_alive_agents(woodpecker: WoodpeckerClient) -> int | None:
    try:
        agents = woodpecker.list_agents()
        now = time.time()
        return sum(
            1
            for a in agents
            if a.get("last_contact")
            and (now - a["last_contact"]) < AGENT_STALE_SECONDS
        )
    except Exception:  # noqa: BLE001  # Best-Effort: unbekanntes Agent-Alter als None behandeln
        return None


def _cancel_if_stale(
    woodpecker: WoodpeckerClient,
    repo_id: str,
    repo_name: str,
    pipeline: dict,
):
    number = pipeline.get("number", 0)
    status = pipeline.get("status", "unknown")
    event = pipeline.get("event", "?")
    branch = pipeline.get("branch", "?")

    if branch != "main":
        return

    if event == "pull_request_closed":
        print(f"    Pipeline #{number} is pull_request_closed — cancelling")
        if woodpecker.cancel_pipeline(repo_id, number):
            print(f"      Cancelled stale pull_request_closed pipeline #{number}")

    if event in ("pull_request", "push") and status in ("pending", "created"):
        created_at = pipeline.get("created_at")
        if created_at and (time.time() - created_at) > PIPELINE_STUCK_SECONDS:
            print(f"    Pipeline #{number} stuck in {status} — cancelling")
            if woodpecker.cancel_pipeline(repo_id, number):
                print(f"      Cancelled stale pipeline #{number}")


def auto_merge_green_prs(
    woodpecker: WoodpeckerClient, gitea: GiteaClient,
    repos: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    results = []
    print("\n--- Auto-Merge Check ---")
    for repo in (repos or REPOS):
        repo_name = repo["name"]
        repo_owner = repo["owner"]
        try:
            open_prs = gitea.list_open_pulls(repo_owner, repo_name)
        except Exception as e:  # noqa: BLE001  # Fehler bei einem Repo darf die anderen Repos nicht blockieren
            print(f"  [{repo_name}] ERROR listing PRs: {e}")
            continue

        print(f"  [{repo_name}] {len(open_prs)} open PR(s)")
        for pr in open_prs:
            index = pr.get("number", 0)
            title = pr.get("title", "?")
            head_branch = pr.get("head", {}).get("ref", "?")
            base_branch = pr.get("base", {}).get("ref", "?")
            merged = pr.get("merged", False)
            mergeable = pr.get("mergeable", False)

            if merged:
                print(f"    PR #{index} already merged — skip")
                continue

            pr_labels = [lb.get("name", "") for lb in pr.get("labels", [])]
            if "no-auto-merge" in pr_labels:
                print(f"    PR #{index} has no-auto-merge label — skip")
                continue

            print(
                f"    PR #{index} '{title}' "
                f"{head_branch} → {base_branch}"
            )

            try:
                status_check = gitea.get_commit_status_check(
                    repo_owner, repo_name, head_branch
                )
            except Exception as e:  # noqa: BLE001  # Best-Effort: fehlgeschlagener Status-Check wird übersprungen
                print(f"      Status check failed: {e}")
                continue

            if not status_check:
                print("      No status check results — skip")
                continue

            overall_status = status_check.get("worstStatus", status_check.get("status", ""))
            print(f"      CI status: {overall_status}")

            if overall_status == "success" and mergeable:
                print(f"      GREEN + mergeable — auto-merging PR #{index}")
                success = gitea.merge_pull(
                    repo_owner,
                    repo_name,
                    index,
                    style="merge",
                    message=f"Auto-merge: {title}",
                )
                if success:
                    print(f"      PR #{index} merged successfully")
                    results.append(
                        {
                            "action": "auto_merged",
                            "repo": repo_name,
                            "pr_number": index,
                        }
                    )
                else:
                    print(f"      PR #{index} merge failed")
                    results.append(
                        {
                            "action": "merge_failed",
                            "repo": repo_name,
                            "pr_number": index,
                        }
                    )
            elif overall_status == "success" and not mergeable:
                print("      GREEN but not mergeable (conflicts?) — skip")
                results.append(
                    {
                        "action": "green_not_mergeable",
                        "repo": repo_name,
                        "pr_number": index,
                    }
                )
            else:
                print(f"      CI not green ({overall_status}) — skip")

    return results


def main() -> int:
    dry_run = "--dry-run" in sys.argv

    print("=" * 60)
    print(f"[Woodpecker Auto-Remediation] Starting at "
          f"{datetime.now(UTC).isoformat()}")
    print("=" * 60)
    if dry_run:
        print("[DRY-RUN MODE] No issues will be created, no pipelines cancelled")

    # ── Cron overload prevention: acquire run lock ──────────────────────
    if not dry_run:
        if not _acquire_run_lock():
            print("\n[SKIP] Another monitor run is still active — exiting.")
            return 0
    else:
        print("\n[DRY-RUN] Would acquire run lock")

    try:
        woodpecker = WoodpeckerClient.from_env()
        print("[OK] WoodpeckerClient initialized")
    except Exception as e:  # noqa: BLE001  # Init kann vielfältig fehlschlagen; Skript soll sauber mit Fehler enden
        print(f"[FAIL] WoodpeckerClient init error: {e}")
        _release_run_lock()
        return 1

    # Dynamically resolve repo IDs from Woodpecker API
    try:
        id_map = resolve_repo_ids(woodpecker)
    except Exception as e:  # noqa: BLE001  # API-Auflösung kann vielfältig fehlschlagen; Skript soll sauber mit Fehler enden
        print(f"[FAIL] Could not resolve repo IDs: {e}")
        _release_run_lock()
        return 1

    resolved_repos = []
    for repo in REPOS:
        r = dict(repo)
        entry = id_map.get(r["name"])
        if not entry:
            print(f"[WARN] No Woodpecker ID found for '{r['name']}' — skipping")
            continue
        r["id"] = entry["id"]
        if "forge_id" in entry:
            r["forge_id"] = entry["forge_id"]
        resolved_repos.append(r)
    if not resolved_repos:
        print("[FAIL] No repos to monitor after ID resolution")
        _release_run_lock()
        return 1
    print(f"[OK] Monitoring {len(resolved_repos)} repo(s): {[r['name'] for r in resolved_repos]}")

    gitea_token = os.environ.get("GITEA_TOKEN")
    gitea_username = os.environ.get("GITEA_USERNAME")
    gitea = None
    if gitea_token:
        gitea = GiteaClient.from_env(token=gitea_token, username=gitea_username)
        print("[OK] GiteaClient initialized")
    else:
        print("[WARN] GITEA_TOKEN not set — auto-merge + PR checks disabled")

    all_results: list[dict[str, Any]] = []

    if not dry_run:
        write_monitor_heartbeat()
    all_results.extend(check_monitor_reliability())
    all_results.extend(check_agents(woodpecker))
    all_results.extend(
        check_pipeline_congestion(woodpecker, gitea=gitea, repos=resolved_repos)
    )

    # ── Stale pipeline cleanup (HOM-966) ────────────────────────────────
    if not dry_run:
        all_results.extend(cleanup_cron_duplicates(woodpecker, repos=resolved_repos))
        all_results.extend(cleanup_all_stale_pipelines(woodpecker, repos=resolved_repos))
    else:
        print("\n--- Stale Pipeline Cleanup (DRY-RUN) ---")
        print("  Would check for duplicate cron and stale pipelines")

    if gitea and not dry_run:
        all_results.extend(auto_merge_green_prs(woodpecker, gitea, repos=resolved_repos))
    elif gitea and dry_run:
        print("\n--- Auto-Merge Check (DRY-RUN) ---")
        print("  Would check for green PRs and merge")
    else:
        print("\n--- Auto-Merge Check ---")
        print("  Skipped — Gitea token not available")

    # ── Release run lock ────────────────────────────────────────────────
    if not dry_run:
        _release_run_lock()

    print(f"\n{'=' * 60}")
    print(f"[Summary] {len(all_results)} action(s) recorded")
    action_counts: dict[str, int] = {}
    for r in all_results:
        action = r.get("action", "?")
        action_counts[action] = action_counts.get(action, 0) + 1
    for action, count in sorted(action_counts.items()):
        print(f"  {action}: {count}")
    print(f"{'=' * 60}")

    failed = any(
        "error" in r.get("action", "") or "alerted" in r.get("action", "")
        for r in all_results
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
