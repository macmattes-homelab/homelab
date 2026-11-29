from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
MODULE_PATH = SCRIPTS / "woodpecker_ci_status.py"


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
    spec = importlib.util.spec_from_file_location("woodpecker_ci_status", str(MODULE_PATH))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_mock_status(
    healthy: bool = True,
    stale_agents: int = 0,
    agent_error: str | None = None,
    repo_errors: list[str] | None = None,
) -> Any:
    class MockAgentInfo:
        def __init__(self, id_s: str, name: str, status: str, contact_age: float | None, work_age: float | None, cap: int | None):
            self.id = id_s
            self.name = name
            self.status = status
            self.last_contact_seconds_ago = contact_age
            self.last_work_seconds_ago = work_age
            self.capacity = cap

    class MockAgentHealth:
        def __init__(self):
            self.total = 1
            self.alive = 0 if stale_agents > 0 else 1
            self.stale = stale_agents
            self.error = agent_error
            self.agents = [
                MockAgentInfo("1", "agent-1", "stale" if stale_agents > 0 else "alive", 600 if stale_agents > 0 else 10, 900 if stale_agents > 0 else 30, 2),
            ]

    class MockPipelineInfo:
        def __init__(self):
            self.number = 42
            self.status = "success" if healthy else "failure"
            self.event = "push"
            self.branch = "main"

    class MockRepoStatus:
        def __init__(self, name: str, error: str | None):
            self.name = name
            self.owner = "HomeLab"
            self.repo_id = "1"
            self.error = error
            self.latest_pipeline = MockPipelineInfo() if error is None else None
            self.pending_count = 0
            self.running_count = 1
            self.failure_count = 0 if healthy else 1

    class MockCiStatus:
        def __init__(self):
            self.timestamp = "2026-01-01T00:00:00"
            self.healthy = healthy
            self.summary = "test summary"
            self.agents = MockAgentHealth()
            self.repos = [
                MockRepoStatus("homelab", None),
                MockRepoStatus("homelab-frontend", None),
                MockRepoStatus("homelab-template", repo_errors[0] if repo_errors and len(repo_errors) > 0 else None),
            ]

    return MockCiStatus()


class TestFormatStatus:
    def test_healthy_output(self):
        status = _make_mock_status(healthy=True)
        output = _load_module().format_status(status)
        assert "OK" in output
        assert "homelab" in output
        assert "success" in output

    def test_unhealthy_output(self):
        status = _make_mock_status(healthy=False, stale_agents=1)
        output = _load_module().format_status(status)
        assert "ISSUES DETECTED" in output
        assert "STALE" in output
        assert "failure" in output

    def test_agent_error_output(self):
        status = _make_mock_status(healthy=False, agent_error="API unreachable")
        output = _load_module().format_status(status)
        assert "API unreachable" in output

    def test_repo_error_output(self):
        status = _make_mock_status(healthy=False, repo_errors=["not found"])
        output = _load_module().format_status(status)
        assert "ERR" in output
        assert "not found" in output


class TestToJson:
    def test_outputs_valid_json(self):
        status = _make_mock_status(healthy=True)
        mod = _load_module()
        raw = mod.to_json(status)
        data = json.loads(raw)
        assert data["healthy"] is True
        assert data["timestamp"] == "2026-01-01T00:00:00"
        assert len(data["repos"]) == 3
        assert data["agents"]["total"] == 1

    def test_json_unhealthy(self):
        status = _make_mock_status(healthy=False, stale_agents=1)
        mod = _load_module()
        data = json.loads(mod.to_json(status))
        assert data["healthy"] is False
        assert data["agents"]["stale"] == 1

    def test_json_repo_structure(self):
        status = _make_mock_status(healthy=True)
        mod = _load_module()
        data = json.loads(mod.to_json(status))
        repo = data["repos"][0]
        assert "name" in repo
        assert "repo_id" in repo
        assert "latest_pipeline" in repo
        assert repo["latest_pipeline"]["number"] == 42
        assert repo["latest_pipeline"]["status"] == "success"

    def test_json_agent_structure(self):
        status = _make_mock_status(healthy=True)
        mod = _load_module()
        data = json.loads(mod.to_json(status))
        agent = data["agents"]["list"][0]
        assert agent["id"] == "1"
        assert agent["status"] in ("alive", "stale")
        assert agent["capacity"] == 2


class TestMain:
    def test_returns_0_on_healthy(self, monkeypatch):
        mod = _load_module(HOMELAB_WOODPECKER_URL="http://wp.test", HOMELAB_WOODPECKER_TOKEN="test")

        class MockMonitor:
            def get_status(self):
                return _make_mock_status(healthy=True)

        monkeypatch.setattr(mod.CiMonitor, "from_env", lambda *a, **kw: MockMonitor())
        result = mod.main()
        assert result == 0

    def test_returns_1_on_unhealthy(self, monkeypatch):
        mod = _load_module(HOMELAB_WOODPECKER_URL="http://wp.test", HOMELAB_WOODPECKER_TOKEN="test")

        class MockMonitor:
            def get_status(self):
                return _make_mock_status(healthy=False, stale_agents=1)

        monkeypatch.setattr(mod.CiMonitor, "from_env", lambda *a, **kw: MockMonitor())
        result = mod.main()
        assert result == 1

    def test_returns_1_on_init_error(self, monkeypatch):
        mod = _load_module(HOMELAB_WOODPECKER_URL="http://wp.test", HOMELAB_WOODPECKER_TOKEN="test")

        def failing_init(*a, **kw):
            raise ValueError("connection failed")

        monkeypatch.setattr(mod.CiMonitor, "from_env", failing_init)
        result = mod.main()
        assert result == 1

    def test_json_flag_outputs_valid_json(self, monkeypatch, capsys):
        mod = _load_module(HOMELAB_WOODPECKER_URL="http://wp.test", HOMELAB_WOODPECKER_TOKEN="test")

        class MockMonitor:
            def get_status(self):
                return _make_mock_status(healthy=True)

        monkeypatch.setattr(mod.CiMonitor, "from_env", lambda *a, **kw: MockMonitor())
        monkeypatch.setattr(sys, "argv", ["woodpecker_ci_status.py", "--json"])
        result = mod.main()
        captured = capsys.readouterr()
        assert result == 0
        json.loads(captured.out)  # should be pure JSON in --json mode

    def test_dry_run_flag(self, monkeypatch, capsys):
        mod = _load_module(HOMELAB_WOODPECKER_URL="http://wp.test", HOMELAB_WOODPECKER_TOKEN="test")

        class MockMonitor:
            def get_status(self):
                return _make_mock_status(healthy=True)

        monkeypatch.setattr(mod.CiMonitor, "from_env", lambda *a, **kw: MockMonitor())
        monkeypatch.setattr(sys, "argv", ["woodpecker_ci_status.py", "--dry-run"])
        result = mod.main()
        captured = capsys.readouterr()
        assert result == 0
        assert "DRY-RUN" in captured.out
