from __future__ import annotations

import time
from typing import Any

from homelab.monitor.ci import (
    AgentHealth,
    AgentInfo,
    CiMonitor,
    CiStatus,
    PipelineInfo,
    RepoStatus,
)


class MockResponse:
    def __init__(self, json_data: Any, status_code: int = 200):
        self._json_data = json_data
        self.status_code = status_code

    def raise_for_status(self) -> None:
        pass

    def json(self) -> Any:
        return self._json_data


class TestAgentHealth:
    def test_empty_agents(self):
        health = AgentHealth()
        assert health.total == 0
        assert health.alive == 0
        assert health.stale == 0
        assert health.error is None

    def test_with_agents(self):
        health = AgentHealth(
            agents=[
                AgentInfo(id="1", name="agent-1", status="alive",
                          last_contact_seconds_ago=10, last_work_seconds_ago=30, capacity=3),
                AgentInfo(id="2", name="agent-2", status="stale",
                          last_contact_seconds_ago=600, last_work_seconds_ago=900, capacity=2),
            ],
            total=2, alive=1, stale=1,
        )
        assert health.alive == 1
        assert health.stale == 1


class TestRepoStatus:
    def test_empty_repo(self):
        rs = RepoStatus(
            name="test", owner="HomeLab", repo_id=None,
            latest_pipeline=None, pending_count=0,
            running_count=0, failure_count=0, recent_pipelines=[],
            error="not found",
        )
        assert rs.error == "not found"
        assert rs.latest_pipeline is None

    def test_healthy_repo(self):
        pipeline = PipelineInfo(
            number=42, status="success", event="push", branch="main",
            created_at=time.time(), author="test", message="fix: thing",
        )
        rs = RepoStatus(
            name="homelab", owner="HomeLab", repo_id="1",
            latest_pipeline=pipeline, pending_count=0,
            running_count=1, failure_count=0,
            recent_pipelines=[pipeline],
        )
        assert rs.latest_pipeline.status == "success"
        assert rs.running_count == 1


class TestCiStatus:
    def test_healthy_flag(self):
        status = CiStatus(
            timestamp="2025-01-01T00:00:00",
            repos=[],
            agents=AgentHealth(total=1, alive=1, stale=0),
            healthy=True,
            summary="1/1 agents ok",
        )
        assert status.healthy is True

    def test_unhealthy_flag(self):
        status = CiStatus(
            timestamp="2025-01-01T00:00:00",
            repos=[],
            agents=AgentHealth(total=1, alive=0, stale=1),
            healthy=False,
            summary="1/1 agents stale",
        )
        assert status.healthy is False


class TestCiMonitor:
    def test_init(self, monkeypatch):
        mock_client = _mock_woodpecker_client(monkeypatch)
        monitor = CiMonitor(woodpecker=mock_client)
        assert len(monitor.repos) == 3

    def test_resolve_repo_ids(self, monkeypatch):
        mock_client = _mock_woodpecker_client(monkeypatch, repos=[
            {"id": 1, "name": "homelab"},
            {"id": 2, "name": "homelab-frontend"},
        ])
        monitor = CiMonitor(woodpecker=mock_client)
        id_map = monitor.resolve_repo_ids()
        assert id_map["homelab"] == "1"
        assert id_map["homelab-frontend"] == "2"
        assert "homelab-template" not in id_map

    def test_resolve_repo_ids_caches(self, monkeypatch):
        call_count = 0

        def counting_list_repos(self):
            nonlocal call_count
            call_count += 1
            return [{"id": 1, "name": "homelab"}]

        monkeypatch.setattr("homelab.connect.woodpecker.client.WoodpeckerClient.list_repos", counting_list_repos)
        monkeypatch.setattr("homelab.connect.woodpecker.client.WoodpeckerClient.list_all_pipelines", lambda self, repo_id, **kw: [])
        monkeypatch.setattr("homelab.connect.woodpecker.client.WoodpeckerClient.list_agents", lambda self: [])

        client = _make_client()
        monitor = CiMonitor(woodpecker=client)
        monitor.resolve_repo_ids()
        monitor.resolve_repo_ids()
        assert call_count == 1

    def test_get_agent_health_all_alive(self, monkeypatch):
        now = time.time()
        mock_client = _mock_woodpecker_client(monkeypatch, agents=[
            {"id": 1, "name": "agent-1", "last_contact": now - 10, "last_work": now - 30, "capacity": 3},
            {"id": 2, "name": "agent-2", "last_contact": now - 20, "last_work": now - 60, "capacity": 2},
        ])
        monitor = CiMonitor(woodpecker=mock_client)
        health = monitor.get_agent_health()
        assert health.total == 2
        assert health.alive == 2
        assert health.stale == 0
        assert health.error is None

    def test_get_agent_health_with_stale(self, monkeypatch):
        now = time.time()
        mock_client = _mock_woodpecker_client(monkeypatch, agents=[
            {"id": 1, "name": "agent-1", "last_contact": now - 10, "last_work": now - 30, "capacity": 3},
            {"id": 2, "name": "agent-2", "last_contact": now - 600, "last_work": now - 900, "capacity": 2},
        ])
        monitor = CiMonitor(woodpecker=mock_client)
        health = monitor.get_agent_health()
        assert health.total == 2
        assert health.alive == 1
        assert health.stale == 1

    def test_get_agent_health_no_contact(self, monkeypatch):
        mock_client = _mock_woodpecker_client(monkeypatch, agents=[
            {"id": 1, "name": "agent-1", "last_contact": None, "last_work": None, "capacity": None},
        ])
        monitor = CiMonitor(woodpecker=mock_client)
        health = monitor.get_agent_health()
        assert health.total == 1
        assert health.alive == 0
        assert health.stale == 0
        assert health.agents[0].status == "unknown"

    def test_get_repo_status_success(self, monkeypatch):
        mock_client = _mock_woodpecker_client(monkeypatch, pipelines=[
            {"number": 10, "status": "success", "event": "push", "branch": "main",
             "created_at": time.time(), "author": "dev", "message": "fix"},
            {"number": 9, "status": "success", "event": "push", "branch": "main",
             "created_at": time.time() - 100, "author": "dev", "message": "feat"},
        ])
        monitor = CiMonitor(woodpecker=mock_client)
        status = monitor.get_repo_status("homelab", "HomeLab", "1")
        assert status.latest_pipeline is not None
        assert status.latest_pipeline.status == "success"
        assert status.latest_pipeline.number == 10
        assert status.error is None

    def test_get_repo_status_failure(self, monkeypatch):
        mock_client = _mock_woodpecker_client(monkeypatch, pipelines=[
            {"number": 5, "status": "failure", "event": "push", "branch": "main",
             "created_at": time.time(), "author": "dev", "message": "broken"},
        ])
        monitor = CiMonitor(woodpecker=mock_client)
        status = monitor.get_repo_status("homelab", "HomeLab", "1")
        assert status.latest_pipeline is not None
        assert status.latest_pipeline.status == "failure"
        assert status.failure_count == 1

    def test_get_repo_status_empty(self, monkeypatch):
        mock_client = _mock_woodpecker_client(monkeypatch, pipelines=[])
        monitor = CiMonitor(woodpecker=mock_client)
        status = monitor.get_repo_status("homelab", "HomeLab", "1")
        assert status.latest_pipeline is None
        assert status.error is None

    def test_get_all_repo_statuses(self, monkeypatch):
        mock_client = _mock_woodpecker_client(monkeypatch, repos=[
            {"id": 1, "name": "homelab"},
            {"id": 2, "name": "homelab-frontend"},
            {"id": 3, "name": "homelab-template"},
        ], pipelines=[
            {"number": 1, "status": "success", "event": "push", "branch": "main",
             "created_at": time.time(), "author": "dev", "message": "ok"},
        ])
        monitor = CiMonitor(woodpecker=mock_client)
        statuses = monitor.get_all_repo_statuses()
        assert len(statuses) == 3
        for rs in statuses:
            assert rs.error is None

    def test_get_all_repo_statuses_with_missing_repo(self, monkeypatch):
        mock_client = _mock_woodpecker_client(monkeypatch, repos=[
            {"id": 1, "name": "homelab"},
        ], pipelines=[
            {"number": 1, "status": "success", "event": "push", "branch": "main",
             "created_at": time.time(), "author": "dev", "message": "ok"},
        ])
        monitor = CiMonitor(woodpecker=mock_client)
        statuses = monitor.get_all_repo_statuses()
        assert len(statuses) == 3
        found_missing = False
        for rs in statuses:
            if rs.repo_id is None:
                found_missing = True
                assert "No Woodpecker ID" in (rs.error or "")
        assert found_missing

    def test_get_status_healthy(self, monkeypatch):
        now = time.time()
        mock_client = _mock_woodpecker_client(monkeypatch, repos=[
            {"id": 1, "name": "homelab"},
            {"id": 2, "name": "homelab-frontend"},
            {"id": 3, "name": "homelab-template"},
        ], agents=[
            {"id": 1, "name": "agent-1", "last_contact": now - 10, "last_work": now - 30, "capacity": 3},
        ], pipelines=[
            {"number": 1, "status": "success", "event": "push", "branch": "main",
             "created_at": time.time(), "author": "dev", "message": "ok"},
        ])
        monitor = CiMonitor(woodpecker=mock_client)
        status = monitor.get_status()
        assert status.healthy is True
        assert "agents ok" in status.summary
        assert "success" in status.summary

    def test_get_status_unhealthy_stale_agent(self, monkeypatch):
        now = time.time()
        mock_client = _mock_woodpecker_client(monkeypatch, repos=[
            {"id": 1, "name": "homelab"},
            {"id": 2, "name": "homelab-frontend"},
            {"id": 3, "name": "homelab-template"},
        ], agents=[
            {"id": 1, "name": "agent-1", "last_contact": now - 600, "last_work": now - 900, "capacity": 3},
        ], pipelines=[
            {"number": 1, "status": "success", "event": "push", "branch": "main",
             "created_at": time.time(), "author": "dev", "message": "ok"},
        ])
        monitor = CiMonitor(woodpecker=mock_client)
        status = monitor.get_status()
        assert status.healthy is False
        assert "agents stale" in status.summary

    def test_get_status_unhealthy_failed_pipeline(self, monkeypatch):
        now = time.time()
        mock_client = _mock_woodpecker_client(monkeypatch, repos=[
            {"id": 1, "name": "homelab"},
            {"id": 2, "name": "homelab-frontend"},
            {"id": 3, "name": "homelab-template"},
        ], agents=[
            {"id": 1, "name": "agent-1", "last_contact": now - 10, "last_work": now - 30, "capacity": 3},
        ], pipelines=[
            {"number": 1, "status": "failure", "event": "push", "branch": "main",
             "created_at": time.time(), "author": "dev", "message": "broken"},
        ])
        monitor = CiMonitor(woodpecker=mock_client)
        status = monitor.get_status()
        assert status.healthy is False

    def test_get_latest_pipeline_status_success(self, monkeypatch):
        mock_client = _mock_woodpecker_client(monkeypatch, repos=[
            {"id": 1, "name": "homelab"},
        ], pipelines=[
            {"number": 1, "status": "success", "event": "push", "branch": "main",
             "created_at": time.time(), "author": "dev", "message": "ok"},
        ])
        monitor = CiMonitor(woodpecker=mock_client)
        result = monitor.get_latest_pipeline_status("homelab")
        assert result == "success"

    def test_get_latest_pipeline_status_unknown_repo(self, monkeypatch):
        mock_client = _mock_woodpecker_client(monkeypatch)
        monitor = CiMonitor(woodpecker=mock_client)
        result = monitor.get_latest_pipeline_status("nonexistent")
        assert result is None

    def test_pipeline_to_info(self, monkeypatch):
        mock_client = _mock_woodpecker_client(monkeypatch)
        now_ts = time.time()
        p = {
            "number": 42, "status": "running", "event": "push", "branch": "dev",
            "created_at": now_ts, "started_at": now_ts + 5,
            "finished_at": None, "author": "dev", "message": "wip",
        }
        monitor = CiMonitor(woodpecker=mock_client)
        info = monitor._pipeline_to_info(p)
        assert info.number == 42
        assert info.status == "running"
        assert info.started_at is not None
        assert info.finished_at is None

    def test_get_repo_status_tracks_counts(self, monkeypatch):
        now = time.time()
        mock_client = _mock_woodpecker_client(monkeypatch, pipelines=[
            {"number": 5, "status": "pending", "event": "pull_request", "branch": "feat/x",
             "created_at": now - 60, "author": "dev", "message": "feat"},
            {"number": 4, "status": "running", "event": "push", "branch": "main",
             "created_at": now - 120, "author": "dev", "message": "fix"},
            {"number": 3, "status": "failure", "event": "push", "branch": "main",
             "created_at": now - 300, "author": "dev", "message": "broken"},
            {"number": 2, "status": "success", "event": "push", "branch": "main",
             "created_at": now - 600, "author": "dev", "message": "ok"},
        ])
        monitor = CiMonitor(woodpecker=mock_client)
        status = monitor.get_repo_status("homelab", "HomeLab", "1")
        assert status.pending_count == 1
        assert status.running_count == 1
        assert status.failure_count == 1
        assert len(status.recent_pipelines) == 4


class TestCiMonitorEdgeCases:
    def test_get_status_agent_check_error(self, monkeypatch):
        def failing_list_agents():
            raise RuntimeError("API unreachable")

        monkeypatch.setattr("requests.request", lambda *a, **kw: MockResponse([]))
        monkeypatch.setattr("homelab.connect.woodpecker.client.WoodpeckerClient.list_agents", failing_list_agents)
        monkeypatch.setattr("homelab.connect.woodpecker.client.WoodpeckerClient.list_repos", lambda self: [])
        monkeypatch.setattr("homelab.connect.woodpecker.client.WoodpeckerClient.list_all_pipelines", lambda self, repo_id, **kw: [])
        monkeypatch.setattr("homelab.connect.woodpecker.client.WoodpeckerClient.get_latest_pipeline", lambda self, repo_id: None)

        monitor = CiMonitor(woodpecker=_make_client())
        status = monitor.get_status()
        assert status.agents.error is not None
        assert status.healthy is False

    def test_get_status_repo_check_error(self, monkeypatch):
        def failing_list_repos(self):
            raise RuntimeError("repo list failed")

        monkeypatch.setattr("requests.request", lambda *a, **kw: MockResponse([]))
        monkeypatch.setattr("homelab.connect.woodpecker.client.WoodpeckerClient.list_repos", failing_list_repos)
        monkeypatch.setattr("homelab.connect.woodpecker.client.WoodpeckerClient.list_agents", lambda self: [])
        monkeypatch.setattr("homelab.connect.woodpecker.client.WoodpeckerClient.list_all_pipelines", lambda self, repo_id, **kw: [])
        monkeypatch.setattr("homelab.connect.woodpecker.client.WoodpeckerClient.get_latest_pipeline", lambda self, repo_id: None)

        monitor = CiMonitor(woodpecker=_make_client())
        status = monitor.get_status()
        assert status.healthy is False
        assert "repo_check" in status.summary or "error" in status.summary


def _make_client():
    from homelab.connect.woodpecker.client import WoodpeckerClient
    return WoodpeckerClient(url="http://localhost:8000", api_key="test-key")


def _mock_woodpecker_client(monkeypatch, repos=None, agents=None, pipelines=None):
    if repos is None:
        repos = []
    if agents is None:
        agents = []
    if pipelines is None:
        pipelines = []

    monkeypatch.setattr("requests.request", lambda *a, **kw: MockResponse([]))
    monkeypatch.setattr("homelab.connect.woodpecker.client.WoodpeckerClient.list_repos",
                        lambda self: repos)
    monkeypatch.setattr("homelab.connect.woodpecker.client.WoodpeckerClient.list_agents",
                        lambda self: agents)
    monkeypatch.setattr("homelab.connect.woodpecker.client.WoodpeckerClient.list_all_pipelines",
                        lambda self, repo_id, **kw: pipelines)
    monkeypatch.setattr("homelab.connect.woodpecker.client.WoodpeckerClient.get_latest_pipeline",
                        lambda self, repo_id: pipelines[0] if pipelines else None)

    return _make_client()
