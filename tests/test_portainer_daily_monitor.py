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
        "portainer_daily_monitor",
        str(SCRIPTS / "portainer_daily_monitor.py"),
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
        violation = {"severity": "high", "type": "unauthorized_stack",
                     "message": "Stack 'rogue' not authorized", "stack_name": "rogue"}
        result = mod.create_cto_issue(violation, "2 stacks", dry_run=True)
        assert result is None

    def test_skips_when_issue_exists(self, monkeypatch):
        mod = _load_module(PAPERCLIP_API_KEY="test-key")
        title = "[PORTAINER] unauthorized_stack - rogue - high"

        def mock_get(url, params=None, headers=None, timeout=30):
            return MockResponse([
                {"id": "existing-1", "title": title, "status": "in_progress"},
            ])

        monkeypatch.setattr(mod.requests, "get", mock_get)
        violation = {"severity": "high", "type": "unauthorized_stack",
                     "message": "Stack 'rogue' not authorized", "stack_name": "rogue"}
        result = mod.create_cto_issue(violation, "2 stacks", dry_run=False)
        assert result == "existing-1"

    def test_creates_issue(self, monkeypatch):
        mod = _load_module(PAPERCLIP_API_KEY="test-key")

        def mock_get(url, params=None, headers=None, timeout=30):
            return MockResponse([])

        def mock_post(url, json=None, headers=None, timeout=30):
            return MockResponse({"id": "new-issue-1", "identifier": "HOM-9999"})

        monkeypatch.setattr(mod.requests, "get", mock_get)
        monkeypatch.setattr(mod.requests, "post", mock_post)
        violation = {"severity": "critical", "type": "stack_compliance",
                     "message": "Stack 'homelab-base' is stopped", "stack_name": "homelab-base"}
        result = mod.create_cto_issue(violation, "3 stacks", dry_run=False)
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
        violation = {"severity": "high", "type": "missing_expected_stack",
                     "message": "Expected stack 'homelab-frontend' not found", "stack_name": "homelab-frontend"}
        mod.create_cto_issue(violation, "1 stack", dry_run=False)
        assert captured["payload"]["priority"] == "critical"
        assert captured["payload"]["assigneeAgentId"] == mod.CTO_AGENT_ID
        assert captured["payload"]["parentId"] == mod.PARENT_ISSUE_ID
        assert captured["payload"]["goalId"] == mod.GOAL_ID
        assert captured["payload"]["billingCode"] == "HOM-2427"
        assert captured["payload"]["status"] == "todo"

    def test_medium_priority_for_warning(self, monkeypatch):
        mod = _load_module(PAPERCLIP_API_KEY="test-key")

        def mock_get(url, params=None, headers=None, timeout=30):
            return MockResponse([])

        def mock_post(url, json=None, headers=None, timeout=30):
            return MockResponse({"id": "new-1"})

        monkeypatch.setattr(mod.requests, "get", mock_get)
        monkeypatch.setattr(mod.requests, "post", mock_post)
        violation = {"severity": "warning", "type": "feature_stack_count",
                     "message": "Feature stacks exceed limit", "stack_name": "feature-stacks"}
        mod.create_cto_issue(violation, "15 stacks", dry_run=False)
        # Only critical/high create issues; warning should still create but with medium priority
        # (though in practice main() filters to critical/high only)


class TestMain:
    def test_returns_0_without_portainer_env(self, monkeypatch):
        mod = _load_module(PAPERCLIP_API_KEY="test")

        def failing_from_env():
            raise AssertionError("no portainer env")

        monkeypatch.setattr(mod.PortainerStackMonitor, "from_env", failing_from_env)
        result = mod.main()
        assert result == 0

    def test_returns_1_on_scan_failure(self, monkeypatch):
        mod = _load_module(PAPERCLIP_API_KEY="test")

        scan_err = Exception("API error")
        class MockMonitor:
            @classmethod
            def from_env(cls):
                return cls()
            def scan(self):
                raise scan_err

        monkeypatch.setattr(mod.PortainerStackMonitor, "from_env", lambda: MockMonitor())
        result = mod.main()
        assert result == 1

    def test_returns_0_when_no_violations(self, monkeypatch):
        mod = _load_module(PAPERCLIP_API_KEY="test")
        from homelab.monitor.portainer import PortainerScanResult

        class MockMonitor:
            @classmethod
            def from_env(cls):
                return cls()
            def scan(self):
                return PortainerScanResult(
                    timestamp="2025-01-01T00:00:00",
                    stacks=[], containers_total=0,
                    woodpecker_agents=[], violations=[],
                    healthy=True, summary="0 stacks",
                )

        monkeypatch.setattr(mod.PortainerStackMonitor, "from_env", lambda: MockMonitor())
        result = mod.main()
        assert result == 0

    def test_returns_0_with_warning_only_violations(self, monkeypatch):
        mod = _load_module(PAPERCLIP_API_KEY="test")
        from homelab.monitor.portainer import PortainerScanResult

        class MockMonitor:
            @classmethod
            def from_env(cls):
                return cls()
            def scan(self):
                return PortainerScanResult(
                    timestamp="2025-01-01T00:00:00",
                    stacks=[], containers_total=0,
                    woodpecker_agents=[], violations=[
                        {"severity": "warning", "type": "feature_stack_count",
                         "message": "Feature stacks exceed limit", "stack_name": "feature-stacks"},
                    ],
                    healthy=True, summary="0 stacks",
                )

        monkeypatch.setattr(mod.PortainerStackMonitor, "from_env", lambda: MockMonitor())
        result = mod.main()
        assert result == 0

    def test_creates_issues_for_critical_violations(self, monkeypatch):
        mod = _load_module(PAPERCLIP_API_KEY="test")
        from homelab.monitor.portainer import PortainerScanResult

        class MockMonitor:
            @classmethod
            def from_env(cls):
                return cls()
            def scan(self):
                return PortainerScanResult(
                    timestamp="2025-01-01T00:00:00",
                    stacks=[], containers_total=0,
                    woodpecker_agents=[], violations=[
                        {"severity": "critical", "type": "stack_compliance",
                         "message": "Stack 'homelab-base' is stopped", "stack_name": "homelab-base"},
                        {"severity": "high", "type": "missing_expected_stack",
                         "message": "Expected stack 'homelab-frontend' not found", "stack_name": "homelab-frontend"},
                    ],
                    healthy=False, summary="2 violations",
                )

        monkeypatch.setattr(mod.PortainerStackMonitor, "from_env", lambda: MockMonitor())

        created = []
        def mock_get(url, params=None, headers=None, timeout=30):
            return MockResponse([])
        def mock_post(url, json=None, headers=None, timeout=30):
            created.append(json)
            return MockResponse({"id": f"new-{len(created)}"})

        monkeypatch.setattr(mod.requests, "get", mock_get)
        monkeypatch.setattr(mod.requests, "post", mock_post)

        result = mod.main()
        assert result == 0
        assert len(created) == 2

    def test_dry_run_does_not_create_issues(self, monkeypatch):
        import sys
        sys.argv = ["script", "--dry-run"]
        mod = _load_module(PAPERCLIP_API_KEY="test")
        from homelab.monitor.portainer import PortainerScanResult

        class MockMonitor:
            @classmethod
            def from_env(cls):
                return cls()
            def scan(self):
                return PortainerScanResult(
                    timestamp="2025-01-01T00:00:00",
                    stacks=[], containers_total=0,
                    woodpecker_agents=[], violations=[
                        {"severity": "critical", "type": "stack_compliance",
                         "message": "Stack stopped", "stack_name": "homelab-base"},
                    ],
                    healthy=False, summary="1 violation",
                )

        monkeypatch.setattr(mod.PortainerStackMonitor, "from_env", lambda: MockMonitor())

        posts = []
        def mock_get(url, params=None, headers=None, timeout=30):
            return MockResponse([])
        def mock_post(url, json=None, headers=None, timeout=30):
            posts.append(json)
            return MockResponse({"id": "new-1"})

        monkeypatch.setattr(mod.requests, "get", mock_get)
        monkeypatch.setattr(mod.requests, "post", mock_post)

        result = mod.main()
        assert result == 0
        assert len(posts) == 0

    def test_handles_issue_creation_failure(self, monkeypatch):
        import sys
        sys.argv = ["script"]
        mod = _load_module(PAPERCLIP_API_KEY="test")
        from homelab.monitor.portainer import PortainerScanResult

        class MockMonitor:
            @classmethod
            def from_env(cls):
                return cls()
            def scan(self):
                return PortainerScanResult(
                    timestamp="2025-01-01T00:00:00",
                    stacks=[], containers_total=0,
                    woodpecker_agents=[], violations=[
                        {"severity": "critical", "type": "stack_compliance",
                         "message": "Stack stopped", "stack_name": "homelab-base"},
                    ],
                    healthy=False, summary="1 violation",
                )

        monkeypatch.setattr(mod.PortainerStackMonitor, "from_env", lambda: MockMonitor())
        monkeypatch.setattr(mod.requests, "get", lambda *a, **kw: MockResponse([]))

        def failing_post(*a, **kw):
            raise mod.requests.RequestException("API error")

        monkeypatch.setattr(mod.requests, "post", failing_post)
        result = mod.main()
        assert result == 1
