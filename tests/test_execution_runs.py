from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from homelab.pipelines.db import Base, ExecutionRun, ExecutionRunStatus
from homelab.pipelines.persist import PipelineService


@pytest.fixture
def session():
    engine = create_engine("sqlite://", echo=False)
    Base.metadata.create_all(engine)
    _Session = sessionmaker(bind=engine)
    s = _Session()
    yield s
    s.close()
    engine.dispose()


class TestExecutionRunModel:
    def test_create_run(self, session: Session):
        run = ExecutionRun(trigger="api")
        session.add(run)
        session.commit()

        assert run.id is not None
        assert isinstance(run.id, str)
        assert len(run.id) == 36
        assert run.status == ExecutionRunStatus.PENDING
        assert run.trigger == "api"
        assert run.started_at is not None

    def test_default_status(self, session: Session):
        run = ExecutionRun()
        session.add(run)
        session.commit()

        assert run.status == ExecutionRunStatus.PENDING

    def test_status_choices(self, session: Session):
        for status in ExecutionRunStatus.CHOICES:
            run = ExecutionRun(status=status)
            session.add(run)
        session.commit()

        runs = session.query(ExecutionRun).all()
        assert len(runs) == len(ExecutionRunStatus.CHOICES)

    def test_heartbeat_tracking(self, session: Session):
        run = ExecutionRun(trigger="cli")
        session.add(run)
        session.commit()

        assert run.heartbeat_at is None

        run.heartbeat_at = datetime.now(timezone.utc)
        session.commit()

        assert run.heartbeat_at is not None


class TestExecutionRunService:
    def test_create_run_via_service(self, session: Session):
        svc = PipelineService(session)
        run = svc.create_run(trigger="api")

        assert run.id is not None
        assert run.status == ExecutionRunStatus.PENDING
        assert run.trigger == "api"
        assert run.heartbeat_at is not None

    def test_get_run(self, session: Session):
        svc = PipelineService(session)
        created = svc.create_run(trigger="api")

        fetched = svc.get_run(created.id)
        assert fetched is not None
        assert fetched.id == created.id

    def test_get_run_not_found(self, session: Session):
        svc = PipelineService(session)
        assert svc.get_run("nonexistent") is None

    def test_list_runs(self, session: Session):
        svc = PipelineService(session)
        svc.create_run(trigger="api")
        svc.create_run(trigger="cli")
        svc.create_run(trigger="scheduled")

        runs = svc.list_runs()
        assert len(runs) == 3

    def test_list_runs_with_status_filter(self, session: Session):
        svc = PipelineService(session)
        svc.create_run(trigger="api")

        completed = svc.create_run(trigger="cli")
        completed.status = ExecutionRunStatus.COMPLETED
        session.commit()

        pending_runs = svc.list_runs(status=ExecutionRunStatus.PENDING)
        assert len(pending_runs) == 1

    def test_force_release_specific_run(self, session: Session):
        svc = PipelineService(session)
        run = svc.create_run(trigger="api")

        released = svc.force_release_run(run.id)
        assert released is not None
        assert released.status == ExecutionRunStatus.RELEASED

        fetched = svc.get_run(run.id)
        assert fetched is not None
        assert fetched.status == ExecutionRunStatus.RELEASED

    def test_force_release_completed_run_returns_none(self, session: Session):
        svc = PipelineService(session)
        run = svc.create_run(trigger="api")
        run.status = ExecutionRunStatus.COMPLETED
        session.commit()

        result = svc.force_release_run(run.id)
        assert result is None

    def test_force_release_already_released_run_returns_none(self, session: Session):
        svc = PipelineService(session)
        run = svc.create_run(trigger="api")
        run.status = ExecutionRunStatus.RELEASED
        session.commit()

        result = svc.force_release_run(run.id)
        assert result is None

    def test_force_release_nonexistent_run(self, session: Session):
        svc = PipelineService(session)
        assert svc.force_release_run("nonexistent") is None

    def test_find_stale_runs(self, session: Session):
        svc = PipelineService(session)
        old_run = svc.create_run(trigger="api")
        old_run.heartbeat_at = datetime.now(timezone.utc) - timedelta(hours=2)
        session.commit()

        svc.create_run(trigger="cli")

        stale = svc.find_stale_runs(stale_minutes=60)
        assert len(stale) == 1
        assert stale[0].id == old_run.id

    def test_force_release_stale_runs(self, session: Session):
        svc = PipelineService(session)
        old_run = svc.create_run(trigger="api")
        old_run.heartbeat_at = datetime.now(timezone.utc) - timedelta(hours=2)
        session.commit()

        svc.create_run(trigger="cli")  # fresh run, should not be released

        released = svc.force_release_stale_runs(stale_minutes=60)
        assert len(released) == 1
        assert released[0].id == old_run.id
        assert released[0].status == ExecutionRunStatus.RELEASED

    def test_runs_not_stale_if_heartbeat_recent(self, session: Session):
        svc = PipelineService(session)
        svc.create_run(trigger="api")

        stale = svc.find_stale_runs(stale_minutes=60)
        assert len(stale) == 0

    def test_completed_runs_not_found_as_stale(self, session: Session):
        svc = PipelineService(session)
        run = svc.create_run(trigger="api")
        run.heartbeat_at = datetime.now(timezone.utc) - timedelta(hours=2)
        run.status = ExecutionRunStatus.COMPLETED
        session.commit()

        stale = svc.find_stale_runs(stale_minutes=60)
        assert len(stale) == 0

    def test_run_to_dict(self, session: Session):
        svc = PipelineService(session)
        run = svc.create_run(trigger="api")

        d = svc._run_to_dict(run)
        assert d["id"] == run.id
        assert d["status"] == ExecutionRunStatus.PENDING
        assert d["trigger"] == "api"
        assert d["error_message"] is None

