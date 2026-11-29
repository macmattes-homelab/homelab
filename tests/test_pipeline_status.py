from __future__ import annotations

from types import SimpleNamespace

import pytest

from homelab.pipelines import pipeline as pipeline_mod
from homelab.pipelines.status import report_step_status


def test_report_step_status_noop_without_env(monkeypatch) -> None:
    """Ohne Frontend-URL/Herkunftsrepo passiert nichts (kein Werfen)."""
    monkeypatch.delenv("HOMELAB_FRONTEND_URL", raising=False)
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    monkeypatch.delenv("HOMELAB_SOURCE_REPO", raising=False)
    report_step_status("step_a", "running")


def test_run_steps_reports_success(monkeypatch) -> None:
    reports: list[tuple[str, str]] = []
    runs: list[str] = []
    monkeypatch.setattr(
        pipeline_mod, "report_step_status",
        lambda name, status, run_id=None: reports.append((name, status)),
    )
    monkeypatch.setattr(
        pipeline_mod, "report_run_status",
        lambda status, run_id=None: runs.append(status),
    )
    monkeypatch.setattr(pipeline_mod, "run_step", lambda step: None)
    dag = SimpleNamespace(steps={"a": object(), "b": object()})

    pipeline_mod._run_steps(dag, ["a", "b"])

    # Live-Reports + Sicherheitsnetz (terminale Stati am Ende erneut).
    assert reports == [
        ("a", "running"),
        ("a", "success"),
        ("b", "running"),
        ("b", "success"),
        ("a", "success"),
        ("b", "success"),
    ]
    assert runs == ["running", "success"]


def test_run_steps_aborts_on_cancel(monkeypatch) -> None:
    reports: list[tuple[str, str]] = []
    runs: list[str] = []
    ran: list[str] = []
    monkeypatch.setattr(
        pipeline_mod, "report_step_status",
        lambda name, status, run_id=None: reports.append((name, status)),
    )
    monkeypatch.setattr(
        pipeline_mod, "report_run_status",
        lambda status, run_id=None: runs.append(status),
    )
    monkeypatch.setattr(pipeline_mod, "run_step", lambda step: ran.append("x"))
    monkeypatch.setattr(pipeline_mod, "cancel_requested", lambda: True)
    dag = SimpleNamespace(steps={"a": object(), "b": object()})

    pipeline_mod._run_steps(dag, ["a", "b"])

    assert runs == ["running", "cancelled"]
    assert ("a", "skipped") in reports and ("b", "skipped") in reports
    assert ran == []  # kein Step ausgeführt


def test_run_steps_reports_failure_and_skipped(monkeypatch) -> None:
    reports: list[tuple[str, str]] = []
    monkeypatch.setattr(
        pipeline_mod, "report_step_status",
        lambda name, status, run_id=None: reports.append((name, status)),
    )
    dag = SimpleNamespace(steps={"a": object(), "b": object(), "c": object()})

    def _run_step(step):
        if step is dag.steps["b"]:
            raise RuntimeError("boom")

    monkeypatch.setattr(pipeline_mod, "run_step", _run_step)

    with pytest.raises(RuntimeError):
        pipeline_mod._run_steps(dag, ["a", "b", "c"])

    assert reports == [
        ("a", "running"),
        ("a", "success"),
        ("b", "running"),
        ("b", "failure"),
        ("a", "success"),
        ("b", "failure"),
        ("c", "skipped"),
    ]
