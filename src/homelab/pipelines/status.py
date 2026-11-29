from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

# Erlaubte Step-Status (Spiegel des Frontend-DAG-Status).
VALID_STATUS = ("running", "success", "failure", "error", "skipped", "pending", "cancelled")


def _repo_context() -> dict[str, str] | None:
    """org/repo/branch des Laufs aus der CI-Umgebung (None, wenn unbekannt)."""
    repo_full = (
        os.environ.get("HOMELAB_SOURCE_REPO")
        or os.environ.get("GITHUB_REPOSITORY")
        or ""
    ).strip().strip("/")
    if "/" not in repo_full:
        return None
    org, repo = repo_full.split("/", 1)
    branch = (
        os.environ.get("HOMELAB_GIT_BRANCH")
        or os.environ.get("GITHUB_REF_NAME")
        or os.environ.get("CI_COMMIT_BRANCH")
        or "main"
    )
    return {"org": org, "repo": repo, "branch": branch}


def _post(extra: dict) -> None:
    """Sendet einen Status-Report ans Frontend (best effort, nie werfend)."""
    url = (os.environ.get("HOMELAB_FRONTEND_URL") or "").rstrip("/")
    ctx = _repo_context()
    if not url or not ctx:
        return
    try:
        import requests

        requests.post(f"{url}/api/pipeline-step", json={**ctx, **extra}, timeout=10)
    except Exception as e:  # noqa: BLE001  # Reporting darf den Lauf nie stoppen
        logger.debug("Status-Report fehlgeschlagen (%s): %s", extra, e)


def report_step_status(step_name: str, status: str, run_id: str | None = None) -> None:
    """Meldet den Status eines Steps an das Frontend.

    Der Runner ist die einzige Stelle, die weiß, welcher Step gerade läuft.
    Ohne ``HOMELAB_FRONTEND_URL``/Herkunftsrepo passiert nichts; Fehler werden
    geloggt und dürfen den Pipeline-Lauf nicht beeinflussen.
    """
    if status not in VALID_STATUS or not step_name:
        return
    extra: dict = {"step": step_name, "status": status}
    if run_id:
        extra["run_id"] = run_id
    _post(extra)


def report_run_status(status: str, run_id: str | None = None) -> None:
    """Meldet den Gesamtstatus des Laufs (für die Pipeline-Übersicht)."""
    if status not in VALID_STATUS:
        return
    extra: dict = {"kind": "run", "status": status}
    if run_id:
        extra["run_id"] = run_id
    _post(extra)


def cancel_requested() -> bool:
    """Fragt das Frontend, ob für diesen Lauf ein Abbruch angefordert wurde.

    Wird zwischen den Steps geprüft (kooperatives Cancel). Ohne Frontend-URL
    oder bei Fehlern: False (kein Abbruch).
    """
    url = (os.environ.get("HOMELAB_FRONTEND_URL") or "").rstrip("/")
    ctx = _repo_context()
    if not url or not ctx:
        return False
    try:
        import requests

        resp = requests.get(f"{url}/api/pipeline-cancel", params=ctx, timeout=5)
        if resp.status_code != 200:
            return False
        return bool(resp.json().get("cancel"))
    except Exception as e:  # noqa: BLE001  # Cancel-Check darf den Lauf nie stoppen
        logger.debug("Cancel-Check fehlgeschlagen: %s", e)
        return False
