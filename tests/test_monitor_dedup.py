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


def _load_script_module(name: str, env: dict[str, str] | None = None):
    """Import a script as a module with optional env overrides."""
    if env:
        import os
        for k, v in env.items():
            os.environ[k] = v
    spec = importlib.util.spec_from_file_location(
        name.replace(".py", ""),
        str(SCRIPTS / name),
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestCheckWoodpeckerPipelines:
    """Tests for _find_open_issues_by_title in check_woodpecker_pipelines.py."""

    def test_returns_empty_when_no_api_key(self):
        mod = _load_script_module(
            "check_woodpecker_pipelines.py",
            {"PAPERCLIP_API_KEY": ""},
        )
        result = mod._find_open_issues_by_title("test title")
        assert result == []

    def test_returns_matching_issues(self, monkeypatch):
        mod = _load_script_module(
            "check_woodpecker_pipelines.py",
            {"PAPERCLIP_API_KEY": "test-key"},
        )

        def mock_get(url, params=None, headers=None, timeout=30):
            return MockResponse([
                {"id": "123", "title": "test title", "status": "in_progress"},
                {"id": "456", "title": "other title", "status": "todo"},
            ])

        monkeypatch.setattr(mod.requests, "get", mock_get)
        result = mod._find_open_issues_by_title("test title")
        assert len(result) == 1
        assert result[0]["id"] == "123"

    def test_filters_non_matching_titles(self, monkeypatch):
        mod = _load_script_module(
            "check_woodpecker_pipelines.py",
            {"PAPERCLIP_API_KEY": "test-key"},
        )

        def mock_get(url, params=None, headers=None, timeout=30):
            return MockResponse([
                {"id": "789", "title": "unrelated issue", "status": "in_progress"},
            ])

        monkeypatch.setattr(mod.requests, "get", mock_get)
        result = mod._find_open_issues_by_title("test title")
        assert result == []

    def test_handles_request_exception(self, monkeypatch):
        mod = _load_script_module(
            "check_woodpecker_pipelines.py",
            {"PAPERCLIP_API_KEY": "test-key"},
        )

        def mock_get(url, params=None, headers=None, timeout=30):
            raise mod.requests.RequestException("connection error")

        monkeypatch.setattr(mod.requests, "get", mock_get)
        result = mod._find_open_issues_by_title("test title")
        assert result == []

    def test_uses_correct_api_params(self, monkeypatch) -> None:
        captured: dict = {}

        mod = _load_script_module(
            "check_woodpecker_pipelines.py",
            {"PAPERCLIP_API_KEY": "test-key"},
        )

        def mock_get(url, params=None, headers=None, timeout=30):
            captured["url"] = url
            captured["params"] = params
            return MockResponse([])

        monkeypatch.setattr(mod.requests, "get", mock_get)
        mod._find_open_issues_by_title("some title")
        assert "issues" in captured["url"]
        assert captured["params"]["q"] == "some title"
        assert captured["params"]["status"] == "todo,in_progress,in_review,blocked"
        assert captured["url"].startswith("http")


class TestWoodpeckerAutoRemediate:
    """Tests for find_open_issues_by_exact_title in woodpecker_auto_remediate.py."""

    def test_returns_empty_when_no_api_key(self):
        mod = _load_script_module(
            "woodpecker_auto_remediate.py",
            {"PAPERCLIP_API_KEY": ""},
        )
        result = mod.find_open_issues_by_exact_title("test title")
        assert result == []

    def test_returns_matching_issues(self, monkeypatch):
        mod = _load_script_module(
            "woodpecker_auto_remediate.py",
            {"PAPERCLIP_API_KEY": "test-key"},
        )

        def mock_get(url, params=None, headers=None, timeout=30):
            return MockResponse([
                {"id": "abc", "title": "test title", "status": "blocked"},
                {"id": "def", "title": "other title", "status": "in_progress"},
            ])

        monkeypatch.setattr(mod.requests, "get", mock_get)
        result = mod.find_open_issues_by_exact_title("test title")
        assert len(result) == 1
        assert result[0]["id"] == "abc"

    def test_filters_non_matching_titles(self, monkeypatch):
        mod = _load_script_module(
            "woodpecker_auto_remediate.py",
            {"PAPERCLIP_API_KEY": "test-key"},
        )

        def mock_get(url, params=None, headers=None, timeout=30):
            return MockResponse([
                {"id": "xyz", "title": "unrelated", "status": "in_review"},
            ])

        monkeypatch.setattr(mod.requests, "get", mock_get)
        result = mod.find_open_issues_by_exact_title("test title")
        assert result == []

    def test_handles_request_exception(self, monkeypatch):
        mod = _load_script_module(
            "woodpecker_auto_remediate.py",
            {"PAPERCLIP_API_KEY": "test-key"},
        )

        def mock_get(url, params=None, headers=None, timeout=30):
            raise mod.requests.RequestException("timeout")

        monkeypatch.setattr(mod.requests, "get", mock_get)
        result = mod.find_open_issues_by_exact_title("test title")
        assert result == []

    def test_invalid_json_response(self, monkeypatch):
        mod = _load_script_module(
            "woodpecker_auto_remediate.py",
            {"PAPERCLIP_API_KEY": "test-key"},
        )

        def mock_get(url, params=None, headers=None, timeout=30):
            return MockResponse({"error": "not a list"})

        monkeypatch.setattr(mod.requests, "get", mock_get)
        result = mod.find_open_issues_by_exact_title("test title")
        assert result == []

    def test_uses_common_headers(self, monkeypatch) -> None:
        captured: dict = {}

        mod = _load_script_module(
            "woodpecker_auto_remediate.py",
            {"PAPERCLIP_API_KEY": "test-key"},
        )

        def mock_get(url, params=None, headers=None, timeout=30):
            captured["headers"] = headers
            return MockResponse([])

        monkeypatch.setattr(mod.requests, "get", mock_get)
        mod.find_open_issues_by_exact_title("some title")
        assert "Authorization" in captured["headers"]
        assert "Bearer test-key" in captured["headers"]["Authorization"]
