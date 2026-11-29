import logging
from typing import Any

import requests

from homelab.env import get_env

_log = logging.getLogger("homelab.connect.woodpecker")


class WoodpeckerClient:
    def __init__(
        self,
        url: str | None = None,
        api_key: str | None = None,
    ):
        raw_url = url or get_env("HOMELAB_WOODPECKER_URL", required=True)
        assert raw_url, "HOMELAB_WOODPECKER_URL is required"
        self.url = raw_url.rstrip("/")
        self.api_key = api_key or get_env("HOMELAB_WOODPECKER_TOKEN", required=True)
        assert self.api_key, "HOMELAB_WOODPECKER_TOKEN is required"
        self._headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    def _request(self, method: str, path: str, **kwargs) -> requests.Response:
        kwargs.setdefault("timeout", 30)
        resp = requests.request(
            method, f"{self.url}{path}", headers=self._headers, **kwargs
        )
        resp.raise_for_status()
        return resp

    def get_repo(self, repo_id: str) -> dict:
        resp = self._request("GET", f"/api/repos/{repo_id}")
        return resp.json()

    def list_repos(self) -> list[dict]:
        resp = self._request("GET", "/api/repos")
        return resp.json()

    def enable_repo(self, repo_id: str) -> dict:
        resp = self._request("POST", f"/api/repos/{repo_id}/enable")
        _log.info("Repo %s enabled via Woodpecker API", repo_id)
        return resp.json()

    def disable_repo(self, repo_id: str) -> dict:
        resp = self._request("POST", f"/api/repos/{repo_id}/disable")
        _log.info("Repo %s disabled via Woodpecker API", repo_id)
        return resp.json()

    def toggle_repo(self, repo_id: str, enabled: bool) -> dict:
        if enabled:
            return self.enable_repo(repo_id)
        else:
            return self.disable_repo(repo_id)

    def list_pipelines(
        self,
        repo_id: str,
        branch: str | None = None,
        page: int = 1,
        per_page: int = 25,
    ) -> list[dict]:
        params: dict[str, str | int] = {"page": page, "per_page": per_page}
        if branch:
            params["branch"] = branch
        resp = self._request(
            "GET", f"/api/repos/{repo_id}/pipelines", params=params
        )
        return resp.json()

    def get_pipeline(self, repo_id: str, pipeline_number: int) -> dict:
        resp = self._request(
            "GET", f"/api/repos/{repo_id}/pipelines/{pipeline_number}"
        )
        return resp.json()

    def get_step_logs(
        self, repo_id: str, pipeline_number: int, step_id: int
    ) -> str:
        resp = self._request(
            "GET",
            f"/api/repos/{repo_id}/pipelines/{pipeline_number}/logs/{step_id}",
        )
        data = resp.json()
        if isinstance(data, list):
            lines = [entry.get("out", "") for entry in data if isinstance(entry, dict)]
            return "".join(lines)
        return str(data)

    def restart_pipeline(self, repo_id: str, pipeline_number: int) -> bool:
        resp = self._request(
            "POST", f"/api/repos/{repo_id}/pipelines/{pipeline_number}"
        )
        success = resp.status_code in (200, 201, 204)
        if success:
            _log.info(
                "Restarted pipeline #%s for repo %s", pipeline_number, repo_id
            )
        return success

    def cancel_pipeline(self, repo_id: str, pipeline_number: int) -> bool:
        try:
            resp = self._request(
                "POST",
                f"/api/repos/{repo_id}/pipelines/{pipeline_number}/cancel",
            )
            success = resp.status_code in (200, 201, 204)
            if success:
                _log.info(
                    "Cancelled pipeline #%s for repo %s",
                    pipeline_number,
                    repo_id,
                )
            return success
        except requests.RequestException:
            _log.exception("Failed to cancel pipeline #%s", pipeline_number)
            return False

    def list_agents(self) -> list[dict]:
        resp = self._request("GET", "/api/agents")
        return resp.json()

    def list_all_pipelines(
        self,
        repo_id: str,
        page: int = 1,
        per_page: int = 50,
    ) -> list[dict]:
        return self.list_pipelines(repo_id, page=page, per_page=per_page)

    def get_latest_pipeline(
        self, repo_id: str, branch: str = "main"
    ) -> dict[str, Any] | None:
        pipelines = self.list_pipelines(repo_id, branch=branch, per_page=1)
        if not pipelines:
            return None
        return pipelines[0]

    def get_failed_step_logs(
        self, repo_id: str, pipeline_number: int
    ) -> list[dict[str, Any]]:
        detail = self.get_pipeline(repo_id, pipeline_number)
        workflows = detail.get("workflows", [])
        failed_steps = []
        for wf in workflows:
            for step in wf.get("children", []):
                if step.get("state") == "failure":
                    step_name = step.get("name", f"step-{step.get('pid', '?')}")
                    pid = step.get("pid", 0)
                    logs = ""
                    try:
                        logs = self.get_step_logs(repo_id, pipeline_number, pid)
                    except Exception as e:  # noqa: BLE001  # Log-Abruf ist Best-Effort, Fehler landet im Text
                        logs = f"(log fetch failed: {e})"
                    failed_steps.append({
                        "name": step_name,
                        "pid": pid,
                        "logs": logs,
                    })
        return failed_steps

    # ── Secret Management ──────────────────────────────────────────────

    def list_secrets(self, repo_id: str) -> list[dict]:
        resp = self._request("GET", f"/api/repos/{repo_id}/secrets")
        return resp.json()

    def get_secret(self, repo_id: str, secret_name: str) -> dict:
        resp = self._request("GET", f"/api/repos/{repo_id}/secrets/{secret_name}")
        return resp.json()

    def create_secret(
        self,
        repo_id: str,
        name: str,
        value: str,
        events: list[str] | None = None,
        images: list[str] | None = None,
    ) -> dict:
        payload: dict[str, Any] = {
            "name": name,
            "value": value,
            "events": events or ["push", "tag", "pull_request", "cron"],
        }
        if images is not None:
            payload["images"] = images
        resp = self._request("POST", f"/api/repos/{repo_id}/secrets", json=payload)
        _log.info("Secret %s created for repo %s", name, repo_id)
        return resp.json()

    def update_secret(
        self,
        repo_id: str,
        name: str,
        value: str | None = None,
        events: list[str] | None = None,
        images: list[str] | None = None,
    ) -> dict:
        payload: dict[str, Any] = {}
        if value is not None:
            payload["value"] = value
        if events is not None:
            payload["events"] = events
        if images is not None:
            payload["images"] = images
        resp = self._request(
            "PATCH", f"/api/repos/{repo_id}/secrets/{name}", json=payload
        )
        _log.info("Secret %s updated for repo %s", name, repo_id)
        return resp.json()

    def delete_secret(self, repo_id: str, name: str) -> bool:
        try:
            self._request("DELETE", f"/api/repos/{repo_id}/secrets/{name}")
            _log.info("Secret %s deleted from repo %s", name, repo_id)
            return True
        except requests.RequestException:
            _log.exception("Failed to delete secret %s from repo %s", name, repo_id)
            return False

    def enable_secret_for_events(
        self,
        repo_id: str,
        secret_name: str,
        additional_events: list[str] | None = None,
    ) -> dict:
        secret = self.get_secret(repo_id, secret_name)
        current_events = secret.get("events", [])
        new_events = additional_events or ["cron"]
        merged = list(dict.fromkeys(current_events + new_events))
        return self.update_secret(repo_id, secret_name, events=merged)

    @classmethod
    def from_env(cls) -> "WoodpeckerClient":
        return cls(
            url=get_env("HOMELAB_WOODPECKER_URL", required=True),
            api_key=get_env("HOMELAB_WOODPECKER_TOKEN", required=True),
        )
