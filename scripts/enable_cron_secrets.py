#!/usr/bin/env python3
"""Script: enable_cron_secrets.py

Purpose: Ensure ALL Woodpecker secrets have cron events enabled for
cron-triggered pipelines (monitor-flow).

Scan all repos and secrets, add cron to any secret missing it.

Run with:
  PYTHONPATH=src python3 scripts/enable_cron_secrets.py
  PYTHONPATH=src python3 scripts/enable_cron_secrets.py --dry-run

Requires HOMELAB_WOODPECKER_URL and HOMELAB_WOODPECKER_TOKEN env vars.
"""

import logging
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from homelab.connect.woodpecker.client import WoodpeckerClient

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
_log = logging.getLogger("enable_cron_secrets")

REPO_NAMES = ["homelab", "homelab-frontend"]
ADDITIONAL_EVENTS = ["cron"]


def find_repo_ids(client: WoodpeckerClient, names: list[str]) -> dict[str, str]:
    try:
        repos = client.list_repos()
    except Exception as e:  # noqa: BLE001  # Fehler beim Repo-Listing: leeres Ergebnis statt Abbruch
        _log.error("Failed to list repos: %s", e)
        return {}
    result: dict[str, str] = {}
    for repo in repos:
        rname = repo.get("name", "")
        if rname in names:
            result[rname] = str(repo["id"])
    for name in names:
        if name not in result:
            _log.warning("Repository '%s' not found in Woodpecker", name)
    return result


def enable_cron_for_all_secrets(client: WoodpeckerClient, repo_id: str, repo_name: str, dry_run: bool) -> int:
    try:
        secrets = client.list_secrets(repo_id)
    except Exception as e:  # noqa: BLE001  # Fehler bei einem Repo darf die übrigen Repos nicht stoppen
        _log.error("[%s] Failed to list secrets: %s", repo_name, e)
        return 0

    updated = 0
    for secret in secrets:
        name = secret.get("name", "?")
        current_events = secret.get("events", [])
        if "cron" in current_events:
            continue
        merged = list(dict.fromkeys(current_events + ADDITIONAL_EVENTS))
        if dry_run:
            _log.info("[%s] DRY-RUN: Would update secret '%s': %s -> %s", repo_name, name, current_events, merged)
        else:
            try:
                client.update_secret(repo_id, name, events=merged)
                _log.info("[%s] Secret '%s' updated: %s -> %s", repo_name, name, current_events, merged)
            except Exception as e:  # noqa: BLE001  # Fehler bei einem Secret darf die übrigen Updates nicht stoppen
                _log.error("[%s] Failed to update secret '%s': %s", repo_name, name, e)
                continue
        updated += 1
    return updated


def main():
    dry_run = "--dry-run" in sys.argv

    _log.info("Enable Cron Secrets — starting")
    if dry_run:
        _log.info("DRY-RUN MODE — no secrets will be modified")

    client = WoodpeckerClient.from_env()

    repos = find_repo_ids(client, REPO_NAMES)
    if not repos:
        _log.error("No matching repositories found. Exiting.")
        sys.exit(1)
    _log.info("Found repos: %s", repos)

    total_updated = 0
    for repo_name, repo_id in repos.items():
        _log.info("Processing repo '%s' (id=%s) ...", repo_name, repo_id)
        count = enable_cron_for_all_secrets(client, repo_id, repo_name, dry_run=dry_run)
        total_updated += count

    _log.info("Done. %d secret(s) %s.", total_updated, "would be updated" if dry_run else "updated")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001  # Top-Level-Fehler sollen sauber mit Exit-Code 1 enden
        _log.error("Unexpected error: %s", e)
        sys.exit(1)
