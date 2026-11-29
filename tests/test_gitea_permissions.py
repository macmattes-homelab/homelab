from __future__ import annotations

import requests

import homelab.connect.gitea.client as gitea_module
from homelab.connect.gitea.client import GiteaClient


class FakeResponse:
    def __init__(self, status_code: int, payload: dict | None = None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload


def _client() -> GiteaClient:
    return GiteaClient(url="https://gitea.example", token="t", username="u")


def test_get_repo_permission(monkeypatch):
    def fake_request(method, url, **kwargs):
        assert "/api/v1/repos/HomeLab/demo/collaborators/alice" in url
        return FakeResponse(200, {"permission": "write"})

    monkeypatch.setattr(gitea_module.requests, "request", fake_request)
    assert _client().get_repo_permission("HomeLab", "demo", "alice") == "write"


def test_get_repo_permission_not_collaborator(monkeypatch):
    monkeypatch.setattr(
        gitea_module.requests, "request", lambda *a, **k: FakeResponse(404)
    )
    assert _client().get_repo_permission("HomeLab", "demo", "bob") is None


def test_get_repo_permission_api_error(monkeypatch):
    monkeypatch.setattr(
        gitea_module.requests, "request", lambda *a, **k: FakeResponse(500)
    )
    assert _client().get_repo_permission("HomeLab", "demo", "bob") is None


def test_get_repo_permission_connection_error(monkeypatch):
    def _boom(*a, **k):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(gitea_module.requests, "request", _boom)
    assert _client().get_repo_permission("HomeLab", "demo", "bob") is None
