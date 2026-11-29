from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


class MockResponse:
    def __init__(self, json_data: Any, status_code: int = 200):
        self._json_data = json_data
        self.status_code = status_code

    def raise_for_status(self) -> None:
        pass

    def json(self) -> Any:
        return self._json_data


def _load_module(**env_overrides):
    import os
    for k, v in env_overrides.items():
        os.environ[k] = v
    spec = importlib.util.spec_from_file_location(
        "woodpecker_daily_monitor",
        str(SCRIPTS / "woodpecker_daily_monitor.py"),
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestFindOpenIssue:
    def test_returns_none_when_no_api_key(self):
        mod = _load_module(PAPERCLIP_API_KEY="")
        result = mod.find_open_issue("test title")
        assert result is None

    def test_returns_id_on_match(self, monkeypatch):
        mod = _load_module(PAPERCLIP_API_KEY="test-key")

        def mock_get(url, params=None, headers=None, timeout=30):
            return MockResponse([
                {"id": "abc-123", "title": "test title", "status": "in_progress"},
            ])

        monkeypatch.setattr(mod.requests, "get", mock_get)
        result = mod.find_open_issue("test title")
        assert result == "abc-123"

    def test_returns_none_on_no_match(self, monkeypatch):
        mod = _load_module(PAPERCLIP_API_KEY="test-key")

        def mock_get(url, params=None, headers=None, timeout=30):
            return MockResponse([
                {"id": "xyz", "title": "other title", "status": "todo"},
            ])

        monkeypatch.setattr(mod.requests, "get", mock_get)
        result = mod.find_open_issue("test title")
        assert result is None

    def test_returns_none_on_request_exception(self, monkeypatch):
        mod = _load_module(PAPERCLIP_API_KEY="test-key")

        def mock_get(url, params=None, headers=None, timeout=30):
            raise mod.requests.RequestException("timeout")

        monkeypatch.setattr(mod.requests, "get", mock_get)
        result = mod.find_open_issue("test title")
        assert result is None


class TestCreateCtoIssue:
    def test_dry_run_returns_none(self):
        mod = _load_module(PAPERCLIP_API_KEY="test-key")
        pipeline = {"number": 42, "status": "failure", "commit": "abc123def"}
        result = mod.create_cto_issue(
            "homelab", pipeline, dry_run=True, wp_url="https://woodpecker.example.com"
        )
        assert result is None

    def test_skips_when_issue_exists(self, monkeypatch):
        mod = _load_module(PAPERCLIP_API_KEY="test-key")

        def mock_get(url, params=None, headers=None, timeout=30):
            return MockResponse([
                {"id": "existing-1", "title": "[WOODPECKER] homelab main pipeline #42 is failure", "status": "in_progress"},
            ])

        monkeypatch.setattr(mod.requests, "get", mock_get)
        pipeline = {"number": 42, "status": "failure", "commit": "abc123def"}
        result = mod.create_cto_issue(
            "homelab", pipeline, dry_run=False, wp_url="https://woodpecker.example.com"
        )
        assert result == "existing-1"

    def test_creates_issue(self, monkeypatch):
        mod = _load_module(PAPERCLIP_API_KEY="test-key")

        def mock_get(url, params=None, headers=None, timeout=30):
            return MockResponse([])

        def mock_post(url, json=None, headers=None, timeout=30):
            return MockResponse({"id": "new-issue-1", "identifier": "HOM-9999"})

        monkeypatch.setattr(mod.requests, "get", mock_get)
        monkeypatch.setattr(mod.requests, "post", mock_post)
        pipeline = {"number": 42, "status": "failure", "commit": "abc123def", "repo_id": "7"}
        result = mod.create_cto_issue(
            "homelab-frontend", pipeline, dry_run=False, wp_url="https://woodpecker.example.com"
        )
        assert result == "new-issue-1"

    def test_payload_contains_correct_fields(self, monkeypatch):
        captured: dict = {}
        mod = _load_module(PAPERCLIP_API_KEY="test-key")

        def mock_get(url, params=None, headers=None, timeout=30):
            return MockResponse([])

        def mock_post(url, json=None, headers=None, timeout=30):
            captured["url"] = url
            captured["payload"] = json
            return MockResponse({"id": "new-1"})

        monkeypatch.setattr(mod.requests, "get", mock_get)
        monkeypatch.setattr(mod.requests, "post", mock_post)
        pipeline = {"number": 7, "status": "error", "commit": "deadbeef1234", "repo_id": "2"}
        mod.create_cto_issue("homelab", pipeline, dry_run=False, wp_url="https://wp.example.com")
        assert captured["payload"]["title"] == "[WOODPECKER] homelab main pipeline #7 is error"
        assert captured["payload"]["priority"] == "critical"
        assert captured["payload"]["assigneeAgentId"] == mod.CTO_AGENT_ID
        assert captured["payload"]["parentId"] == mod.PARENT_ISSUE_ID
        assert captured["payload"]["goalId"] == mod.GOAL_ID
        assert captured["payload"]["billingCode"] == "HOM-1446"
        assert captured["payload"]["status"] == "todo"


class TestMain:
    def test_returns_1_without_api_key(self, monkeypatch):
        mod = _load_module(PAPERCLIP_API_KEY="", HOMELAB_WOODPECKER_URL="http://wp.local", HOMELAB_WOODPECKER_TOKEN="test")
        result = mod.main()
        assert result == 1

    def test_returns_1_without_woodpecker_client(self, monkeypatch):
        mod = _load_module(PAPERCLIP_API_KEY="test-key")

        def failing_from_env():
            raise ValueError("no WP env")

        monkeypatch.setattr(mod.WoodpeckerClient, "from_env", failing_from_env)
        result = mod.main()
        assert result == 1
