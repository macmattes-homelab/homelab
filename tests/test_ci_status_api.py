from __future__ import annotations

from homelab.monitor.ci import (
    CiMonitor,
    CiRepoStatus,
    CiStatus,
    PipelineInfo,
    RepoStatus,
    get_ci_status,
)


def _repo_status(name: str, status: str, branch: str = "main") -> RepoStatus:
    latest = PipelineInfo(
        number=1, status=status, event="push", branch=branch,
        created_at=1700000000, started_at=1700000001, finished_at=1700000002,
    )
    return RepoStatus(
        name=name, owner="HomeLab", repo_id="1",
        latest_pipeline=latest, pending_count=0, running_count=0,
        failure_count=0, recent_pipelines=[latest],
    )


def test_get_ci_status_success(monkeypatch):
    class FakeMonitor:
        def get_status(self):
            return CiStatus(
                timestamp="t",
                repos=[_repo_status("homelab", "success")],
                agents=None,  # type: ignore[arg-type]
                healthy=True,
                summary="ok",
            )

    monkeypatch.setattr(CiMonitor, "from_env", classmethod(lambda cls, repos=None: FakeMonitor()))
    statuses = get_ci_status()
    assert len(statuses) == 1
    s = statuses[0]
    assert isinstance(s, CiRepoStatus)
    assert s.repo == "homelab"
    assert s.branch == "main"
    assert s.status == "success"
    assert s.last_run is not None
    assert hasattr(s, "url")


def test_get_ci_status_repo_error(monkeypatch):
    class FakeMonitor:
        def get_status(self):
            broken = RepoStatus(
                name="homelab", owner="HomeLab", repo_id=None,
                latest_pipeline=None, pending_count=0, running_count=0,
                failure_count=0, recent_pipelines=[], error="boom",
            )
            return CiStatus(
                timestamp="t", repos=[broken],
                agents=None,  # type: ignore[arg-type]
                healthy=False, summary="error",
            )

    monkeypatch.setattr(CiMonitor, "from_env", classmethod(lambda cls, repos=None: FakeMonitor()))
    statuses = get_ci_status()
    assert statuses[0].status == "error"


def test_get_ci_status_monitor_failure(monkeypatch):
    def _boom(cls, repos=None):
        raise RuntimeError("no woodpecker")

    monkeypatch.setattr(CiMonitor, "from_env", classmethod(_boom))
    statuses = get_ci_status(repos=[{"name": "homelab", "owner": "HomeLab"}])
    assert len(statuses) == 1
    assert statuses[0].repo == "homelab"
    assert statuses[0].status == "error"
