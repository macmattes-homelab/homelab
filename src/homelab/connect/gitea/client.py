import logging
from typing import Any

import requests

from homelab.env import get_env

_log = logging.getLogger("homelab.connect.gitea")

# Rang der Rollen (höher gewinnt beim Merge von Berechtigungen).
_ROLE_RANK = {"read": 1, "write": 2, "admin": 3, "owner": 4}


class GiteaClient:
    def __init__(
        self,
        url: str = "https://github.com/macmattes-homelab",
        token: str | None = None,
        username: str | None = None,
    ):
        self.url = url.rstrip("/")
        self.token = token
        self.username = username
        self._headers = {
            "Authorization": f"token {self.token}",
            "Content-Type": "application/json",
        }

    def _request(self, method: str, path: str, **kwargs) -> requests.Response:
        kwargs.setdefault("timeout", 30)
        resp = requests.request(
            method, f"{self.url}{path}", headers=self._headers, **kwargs
        )
        resp.raise_for_status()
        return resp

    def list_open_pulls(self, owner: str, repo: str) -> list[dict]:
        resp = self._request(
            "GET", f"/api/v1/repos/{owner}/{repo}/pulls", params={"state": "open"}
        )
        return resp.json()

    def get_pull(self, owner: str, repo: str, index: int) -> dict:
        resp = self._request(
            "GET", f"/api/v1/repos/{owner}/{repo}/pulls/{index}"
        )
        return resp.json()

    def get_pull_checks(self, owner: str, repo: str, index: int) -> list[dict]:
        resp = self._request(
            "GET", f"/api/v1/repos/{owner}/{repo}/pulls/{index}/checks"
        )
        return resp.json()

    def merge_pull(
        self,
        owner: str,
        repo: str,
        index: int,
        style: str = "merge",
        message: str | None = None,
    ) -> bool:
        payload: dict[str, Any] = {"Do": style}
        if message:
            payload["MergeMessageField"] = message
        try:
            resp = requests.request(
                "POST",
                f"{self.url}/api/v1/repos/{owner}/{repo}/pulls/{index}/merge",
                headers=self._headers,
                json=payload,
                timeout=30,
            )
            if resp.status_code in (200, 201, 204):
                _log.info("Merged PR #%s in %s/%s", index, owner, repo)
                return True
            _log.warning(
                "Merge PR #%s returned %s: %s", index, resp.status_code, resp.text[:200]
            )
            return False
        except requests.RequestException:
            _log.exception("Failed to merge PR #%s", index)
            return False

    def get_latest_commit_status(
        self, owner: str, repo: str, ref: str
    ) -> dict | None:
        resp = self._request(
            "GET",
            f"/api/v1/repos/{owner}/{repo}/commits/{ref}/statuses",
            params={"limit": 20},
        )
        statuses = resp.json()
        if not statuses:
            return None
        latest: dict = statuses[0]
        return latest

    def list_branches(self, owner: str, repo: str) -> list[dict]:
        resp = self._request(
            "GET", f"/api/v1/repos/{owner}/{repo}/branches"
        )
        return resp.json()

    def get_repo_permission(
        self, owner: str, repo: str, username: str
    ) -> str | None:
        """Repo-Rolle eines Users: "read" | "write" | "admin" | "owner".

        Nutzt den Collaborators-Endpunkt; None wenn der User kein
        Collaborator ist oder die API einen Fehler liefert.
        """
        try:
            resp = requests.request(
                "GET",
                f"{self.url}/api/v1/repos/{owner}/{repo}/collaborators/{username}",
                headers=self._headers,
                timeout=30,
            )
        except requests.RequestException as e:
            _log.warning(
                "Permission check failed for %s on %s/%s: %s",
                username, owner, repo, e,
            )
            return None
        if resp.status_code == 404:
            return None
        if resp.status_code != 200:
            _log.warning(
                "Permission check for %s on %s/%s returned %s",
                username, owner, repo, resp.status_code,
            )
            return None
        permission = resp.json().get("permission")
        return str(permission) if permission else None

    def get_commit_status_check(
        self, owner: str, repo: str, ref: str
    ) -> dict | None:
        resp = self._request(
            "GET",
            f"/api/v1/repos/{owner}/{repo}/commits/{ref}/status",
        )
        return resp.json()

    # ── Projekt-Berechtigungen (für Dataset-Vererbung) ───────────────────

    def repo_exists(self, owner: str, repo: str) -> bool | None:
        """True/False, ob das Repo existiert; None bei unklarer Lage (Fehler)."""
        try:
            resp = requests.request(
                "GET",
                f"{self.url}/api/v1/repos/{owner}/{repo}",
                headers=self._headers,
                timeout=30,
            )
        except requests.RequestException as e:
            _log.warning("repo_exists %s/%s failed: %s", owner, repo, e)
            return None
        if resp.status_code == 200:
            return True
        if resp.status_code == 404:
            return False
        _log.warning("repo_exists %s/%s returned %s", owner, repo, resp.status_code)
        return None

    def list_collaborators(self, owner: str, repo: str) -> list[dict]:
        """Repo-Kollaboratoren inkl. ``permissions`` (pull/push/admin)."""
        resp = self._request(
            "GET",
            f"/api/v1/repos/{owner}/{repo}/collaborators",
            params={"limit": 200},
        )
        return resp.json()

    def list_org_teams(self, org: str) -> list[dict]:
        resp = self._request(
            "GET", f"/api/v1/orgs/{org}/teams", params={"limit": 200}
        )
        return resp.json()

    def list_team_members(self, team_id: int) -> list[dict]:
        resp = self._request(
            "GET", f"/api/v1/teams/{team_id}/members", params={"limit": 200}
        )
        return resp.json()

    def resolve_repo_permissions(self, owner: str, repo: str) -> dict[str, str]:
        """Effektive Nutzer->Rolle (read/write/admin) für ein Repo.

        Kombiniert Repo-Kollaboratoren mit den Mitgliedern von Org-Teams, die
        ``includes_all_repositories`` setzen (Org-weite Teams). Fehler einzelner
        Aufrufe werden zu einer leeren/teilweisen Menge degradiert, damit die
        Dataset-Metadaten nie an Gitea hängen.
        """
        team_role = {
            "read": "read",
            "write": "write",
            "admin": "admin",
            "owner": "admin",
        }
        out: dict[str, str] = {}

        def _merge(user: str | None, role: str | None) -> None:
            if not user or not role:
                return
            cur = out.get(user)
            if cur is None or _ROLE_RANK.get(role, 0) > _ROLE_RANK.get(cur, 0):
                out[user] = role

        try:
            for c in self.list_collaborators(owner, repo):
                login = c.get("login")
                perms = c.get("permissions") or {}
                if perms.get("admin"):
                    role = "admin"
                elif perms.get("push"):
                    role = "write"
                else:
                    role = "read"
                _merge(login, role)
        except requests.RequestException as e:
            _log.warning("list_collaborators %s/%s failed: %s", owner, repo, e)

        try:
            for team in self.list_org_teams(owner):
                if not team.get("includes_all_repositories"):
                    continue
                role = team_role.get(str(team.get("permission") or "").lower())
                if not role:
                    continue
                try:
                    for m in self.list_team_members(int(team["id"])):
                        _merge(m.get("login"), role)
                except requests.RequestException as e:
                    _log.warning("list_team_members %s failed: %s", team.get("id"), e)
        except requests.RequestException as e:
            _log.warning("list_org_teams %s failed: %s", owner, e)

        return out

    @classmethod
    def from_env(
        cls,
        token: str | None = None,
        username: str | None = None,
    ) -> "GiteaClient":
        gitea_url = get_env("GITEA_URL", default="https://github.com/macmattes-homelab")
        gitea_token = token or get_env("GITEA_TOKEN")
        gitea_user = username or get_env("GITEA_USERNAME")
        return cls(url=gitea_url, token=gitea_token, username=gitea_user)
