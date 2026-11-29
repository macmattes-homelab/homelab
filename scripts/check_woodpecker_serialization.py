#!/usr/bin/env python3
"""
Pre-push serialization check (HOM-2648).

Blocks git push when a non-exempt Woodpecker pipeline is already
running/pending for this repository.

Exempt workflows: monitor-flow, daily-monitor-flow, deploy-portainer

Credentials (first wins):
  1. Environment: WOODPECKER_URL, WOODPECKER_TOKEN
  2. File: ~/.woodpecker-credentials  (format: KEY=VALUE per line)

Exit codes:
  0 = push allowed
  1 = push blocked (serialization violation)
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

CONFIG_PATH = os.path.expanduser("~/.woodpecker-credentials")
EXEMPT_WORKFLOWS = frozenset({"monitor-flow", "daily-monitor-flow", "deploy-portainer"})


def get_remote_url() -> str | None:
    try:
        result = subprocess.run(
            ["git", "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=10, check=False,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except Exception:  # noqa: BLE001  # Fail-open: ohne Remote-URL wird der Push nicht blockiert
        return None
    return None


def resolve_repo_name(remote_url: str) -> str | None:
    m = re.search(r"[:/]([A-Za-z0-9_-]+?)(\.git)?$", remote_url)
    if m:
        return m.group(1)
    return None


def get_credentials() -> tuple[str | None, str | None]:
    url = os.environ.get("WOODPECKER_URL")
    token = os.environ.get("WOODPECKER_TOKEN")
    if not url:
        url = os.environ.get("WOODPECKER_ENDPOINT") or os.environ.get("WOODPECKER_SERVER")
    if url and token:
        return url, token

    if os.path.isfile(CONFIG_PATH):
        with open(CONFIG_PATH) as f:
            for line in f:
                line = line.strip()
                if line.startswith("WOODPECKER_URL="):
                    url = line.split("=", 1)[1].strip('"').strip("'")
                elif line.startswith("WOODPECKER_TOKEN="):
                    token = line.split("=", 1)[1].strip('"').strip("'")
        if url and token:
            return url, token

    return None, None


def _api_get(url: str, token: str, timeout: int = 15) -> dict | list:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read().decode()
        return json.loads(data)


def check_pipelines(woodpecker_url: str, token: str, repo_name: str) -> bool | None:
    # Use /api/user/repos (kompatibel mit User-Tokens) mit Fallback auf /api/repos
    for endpoint in (f"{woodpecker_url}/api/user/repos", f"{woodpecker_url}/api/repos"):
        try:
            repos = _api_get(endpoint, token)
            if isinstance(repos, list) and len(repos) > 0:
                break
        except Exception:  # noqa: BLE001  # Fail-open: nächsten Endpoint probieren
            repos = None
    else:
        print("⚠️  Pre-push check: Konnte Woodpecker-Repos nicht abrufen")
        return None

    if not isinstance(repos, list):
        print("⚠️  Pre-push check: Unerwartete Antwort von Woodpecker API")
        return None

    repo_id: str | None = None
    for r in repos:
        if isinstance(r, dict) and r.get("name") == repo_name:
            repo_id = str(r.get("id"))
            break

    if not repo_id:
        print(f"⚠️  Pre-push check: Repo '{repo_name}' nicht in Woodpecker gefunden")
        return None

    try:
        pipelines = _api_get(
            f"{woodpecker_url}/api/repos/{repo_id}/pipelines?page=1&per_page=50",
            token,
        )
    except Exception as e:  # noqa: BLE001  # Fail-open: API-Fehler darf Push nicht blockieren
        print(f"⚠️  Pre-push check: Konnte Pipelines nicht abrufen: {e}")
        return None

    if not isinstance(pipelines, list):
        return None

    blocking: list[str] = []
    for p in pipelines:
        if not isinstance(p, dict):
            continue
        status = p.get("status", "")
        if status not in ("pending", "created", "running"):
            continue

        number = p.get("number", 0)
        wf_names: set[str] = set()

        workflows = p.get("workflows")
        if isinstance(workflows, list):
            for w in workflows:
                if isinstance(w, dict):
                    name = w.get("name")
                    if name:
                        wf_names.add(name)
        else:
            try:
                detail = _api_get(
                    f"{woodpecker_url}/api/repos/{repo_id}/pipelines/{number}",
                    token, timeout=10,
                )
                if isinstance(detail, dict):
                    for w in (detail.get("workflows") or []):
                        if isinstance(w, dict) and w.get("name"):
                            wf_names.add(w["name"])
            except Exception:  # noqa: BLE001, S110  # Fail-open: Detail-Abruf optional, Pipeline wird dann als blockierend behandelt
                pass

        if wf_names & EXEMPT_WORKFLOWS:
            continue

        branch = p.get("branch", "") or ""
        branch_info = f" ({branch})" if branch else ""
        blocking.append(f"  · Pipeline #{number} [{status}]{branch_info}")

    if blocking:
        print("⛔ Push BLOCKED — CI-Serialisierung (HOM-2648)")
        print()
        print("Es laufen bereits nicht-exempte Pipelines für dieses Repository:")
        for line in blocking:
            print(line)
        print()
        print("Warte bis diese abgeschlossen sind, oder breche sie")
        print("manuell in Woodpecker ab und push erneut.")
        print(f"(Exempt: {', '.join(sorted(EXEMPT_WORKFLOWS))})")
        return False

    return True


def is_delete_push() -> bool:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) >= 4:
            local_obj = parts[1]
            if re.match(r"^0{40}$", local_obj):
                continue
            return False
    return True


def main() -> int:
    if is_delete_push():
        return 0

    remote_url = get_remote_url()
    if not remote_url:
        return 0

    repo_name = resolve_repo_name(remote_url)
    if not repo_name:
        return 0

    url, token = get_credentials()
    if not url or not token:
        print("ℹ️  Pre-push check: Woodpecker-Credentials nicht konfiguriert.")
        print("   Setze WOODPECKER_URL und WOODPECKER_TOKEN in der Umgebung")
        print(f"   oder in {CONFIG_PATH}")
        return 0  # fail-open when not configured

    result = check_pipelines(url, token, repo_name)
    if result is False:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
