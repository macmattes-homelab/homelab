from __future__ import annotations

import importlib.util
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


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


class TestAgeSeconds:
    """Tests for _age_seconds function."""

    def test_calculates_correct_age(self):
        mod = _load_script_module("silent_run_watchdog.py")
        past = (datetime.now(timezone.utc)).isoformat()
        age = mod._age_seconds(past)
        assert age >= 0
        assert age < 5

    def test_handles_z_suffix(self):
        mod = _load_script_module("silent_run_watchdog.py")
        past = "2026-06-11T10:00:00Z"
        age = mod._age_seconds(past)
        assert age > 0

    def test_handles_invalid_format(self):
        mod = _load_script_module("silent_run_watchdog.py")
        age = mod._age_seconds("invalid")
        assert age == 0.0

    def test_handles_none(self):
        mod = _load_script_module("silent_run_watchdog.py")
        age = mod._age_seconds(None)
        assert age == 0.0


class TestClassifyRun:
    """Tests for classify_run function."""

    def test_silent_both_low_stdout_no_api(self):
        mod = _load_script_module("silent_run_watchdog.py")
        result = mod.classify_run(
            run_id="test-run",
            agent_id="test-agent",
            age_sec=7200,
            stdout_bytes=500,
            api_active=False,
        )
        assert result == "silent_both"

    def test_silent_stdout_only_low_stdout_with_api(self):
        mod = _load_script_module("silent_run_watchdog.py")
        result = mod.classify_run(
            run_id="test-run",
            agent_id="test-agent",
            age_sec=7200,
            stdout_bytes=500,
            api_active=True,
        )
        assert result == "silent_stdout_only"

    def test_silent_api_high_stdout_no_api(self):
        mod = _load_script_module("silent_run_watchdog.py")
        result = mod.classify_run(
            run_id="test-run",
            agent_id="test-agent",
            age_sec=7200,
            stdout_bytes=2000,
            api_active=False,
        )
        assert result == "silent_api"

    def test_active_high_stdout_with_api(self):
        mod = _load_script_module("silent_run_watchdog.py")
        result = mod.classify_run(
            run_id="test-run",
            agent_id="test-agent",
            age_sec=7200,
            stdout_bytes=2000,
            api_active=True,
        )
        assert result == "active"

    def test_boundary_exactly_1000_bytes(self):
        mod = _load_script_module("silent_run_watchdog.py")
        result = mod.classify_run(
            run_id="test-run",
            agent_id="test-agent",
            age_sec=7200,
            stdout_bytes=1000,
            api_active=False,
        )
        assert result == "silent_api"

    def test_boundary_just_under_1000_bytes(self):
        mod = _load_script_module("silent_run_watchdog.py")
        result = mod.classify_run(
            run_id="test-run",
            agent_id="test-agent",
            age_sec=7200,
            stdout_bytes=999,
            api_active=False,
        )
        assert result == "silent_both"


class TestFindDispositionComment:
    """Tests for find_disposition_comment function."""

    def test_finds_done_comment(self):
        mod = _load_script_module("silent_run_watchdog.py")
        comments = [
            {"id": "1", "body": "This is a regular comment"},
            {"id": "2", "body": "done - issue resolved"},
        ]
        result = mod.find_disposition_comment(comments)
        assert result is not None
        assert result["id"] == "2"

    def test_finds_resolved_comment(self):
        mod = _load_script_module("silent_run_watchdog.py")
        comments = [
            {"id": "1", "body": "Some comment"},
            {"id": "2", "body": "resolved - all good"},
        ]
        result = mod.find_disposition_comment(comments)
        assert result is not None
        assert result["id"] == "2"

    def test_finds_abgeschlossen_comment(self):
        mod = _load_script_module("silent_run_watchdog.py")
        comments = [
            {"id": "1", "body": "Some comment"},
            {"id": "2", "body": "abgeschlossen"},
        ]
        result = mod.find_disposition_comment(comments)
        assert result is not None
        assert result["id"] == "2"

    def test_finds_disposition_comment(self):
        mod = _load_script_module("silent_run_watchdog.py")
        comments = [
            {"id": "1", "body": "Some comment"},
            {"id": "2", "body": "disposition: ready for merge"},
        ]
        result = mod.find_disposition_comment(comments)
        assert result is not None
        assert result["id"] == "2"

    def test_finds_run_released_comment(self):
        mod = _load_script_module("silent_run_watchdog.py")
        comments = [
            {"id": "1", "body": "Some comment"},
            {"id": "2", "body": "run released"},
        ]
        result = mod.find_disposition_comment(comments)
        assert result is not None
        assert result["id"] == "2"

    def test_returns_none_when_no_disposition(self):
        mod = _load_script_module("silent_run_watchdog.py")
        comments = [
            {"id": "1", "body": "This is a regular comment"},
            {"id": "2", "body": "Another regular comment"},
        ]
        result = mod.find_disposition_comment(comments)
        assert result is None

    def test_returns_none_for_empty_list(self):
        mod = _load_script_module("silent_run_watchdog.py")
        result = mod.find_disposition_comment([])
        assert result is None

    def test_case_insensitive_matching(self):
        mod = _load_script_module("silent_run_watchdog.py")
        comments = [
            {"id": "1", "body": "DONE"},
            {"id": "2", "body": "RESOLVED"},
        ]
        result = mod.find_disposition_comment(comments)
        assert result is not None

    def test_handles_dict_body(self):
        mod = _load_script_module("silent_run_watchdog.py")
        comments = [
            {"id": "1", "body": {"text": "not a disposition"}},
            {"id": "2", "body": {"text": "done"}},
        ]
        result = mod.find_disposition_comment(comments)
        assert result is not None


class TestAutoResolveRecoveryActions:
    """Tests for auto_resolve_recovery_actions function."""

    def test_skips_in_progress_status(self):
        mod = _load_script_module("silent_run_watchdog.py")
        with patch.object(mod, "fetch_recovery_action_issues") as mock_fetch:
            mock_fetch.return_value = [
                {
                    "id": "123",
                    "identifier": "HOM-1000",
                    "status": "in_progress",
                    "activeRecoveryAction": {"createdAt": "2026-06-11T10:00:00Z"},
                }
            ]
            stats = mod.auto_resolve_recovery_actions(verbose=False, dry_run=True)
            assert stats["checked"] == 1
            assert stats["skipped_in_progress"] == 1
            assert stats["auto_resolved"] == 0

    def test_skips_when_no_disposition_comment(self):
        mod = _load_script_module("silent_run_watchdog.py")
        with (
            patch.object(mod, "fetch_recovery_action_issues") as mock_fetch,
            patch.object(mod, "fetch_issue_comments") as mock_comments,
        ):
            mock_fetch.return_value = [
                {
                    "id": "123",
                    "identifier": "HOM-1000",
                    "status": "blocked",
                    "activeRecoveryAction": {"createdAt": "2026-06-11T10:00:00Z"},
                }
            ]
            mock_comments.return_value = [
                {"id": "1", "body": "regular comment"}
            ]
            stats = mod.auto_resolve_recovery_actions(verbose=False, dry_run=True)
            assert stats["checked"] == 1
            assert stats["no_disposition"] == 1
            assert stats["auto_resolved"] == 0

    def test_auto_resolves_when_disposition_after_recovery(self):
        mod = _load_script_module("silent_run_watchdog.py")
        with (
            patch.object(mod, "fetch_recovery_action_issues") as mock_fetch,
            patch.object(mod, "fetch_issue_comments") as mock_comments,
        ):
            mock_fetch.return_value = [
                {
                    "id": "123",
                    "identifier": "HOM-1000",
                    "status": "done",
                    "activeRecoveryAction": {"createdAt": "2026-06-11T09:00:00Z"},
                }
            ]
            mock_comments.return_value = [
                {"id": "1", "body": "done - resolved", "createdAt": "2026-06-11T10:00:00Z"},
            ]
            stats = mod.auto_resolve_recovery_actions(verbose=False, dry_run=True)
            assert stats["checked"] == 1
            assert stats["auto_resolved"] == 1

    def test_auto_resolves_on_status_change_after_disposition(self):
        mod = _load_script_module("silent_run_watchdog.py")
        with (
            patch.object(mod, "fetch_recovery_action_issues") as mock_fetch,
            patch.object(mod, "fetch_issue_comments") as mock_comments,
        ):
            mock_fetch.return_value = [
                {
                    "id": "123",
                    "identifier": "HOM-1001",
                    "status": "in_review",
                    "activeRecoveryAction": {"createdAt": "2026-06-11T09:00:00Z"},
                }
            ]
            mock_comments.return_value = [
                {"id": "1", "body": "done - resolved", "createdAt": "2026-06-11T10:00:00Z"},
                {"id": "2", "body": "Status change comment", "statusChange": "in_review", "createdAt": "2026-06-11T11:00:00Z"},
            ]
            stats = mod.auto_resolve_recovery_actions(verbose=False, dry_run=True)
            assert stats["checked"] == 1
            assert stats["auto_resolved"] == 1

    def test_skips_when_no_status_change_after_disposition(self):
        mod = _load_script_module("silent_run_watchdog.py")
        with (
            patch.object(mod, "fetch_recovery_action_issues") as mock_fetch,
            patch.object(mod, "fetch_issue_comments") as mock_comments,
        ):
            mock_fetch.return_value = [
                {
                    "id": "123",
                    "identifier": "HOM-1002",
                    "status": "blocked",
                    "activeRecoveryAction": {"createdAt": "2026-06-11T09:00:00Z"},
                }
            ]
            mock_comments.return_value = [
                {"id": "1", "body": "done - resolved", "createdAt": "2026-06-11T10:00:00Z"},
            ]
            stats = mod.auto_resolve_recovery_actions(verbose=False, dry_run=True)
            assert stats["checked"] == 1
            assert stats["no_disposition"] == 1
            assert stats["auto_resolved"] == 0

    def test_skips_when_disposition_predates_recovery(self):
        mod = _load_script_module("silent_run_watchdog.py")
        with (
            patch.object(mod, "fetch_recovery_action_issues") as mock_fetch,
            patch.object(mod, "fetch_issue_comments") as mock_comments,
        ):
            mock_fetch.return_value = [
                {
                    "id": "123",
                    "identifier": "HOM-1003",
                    "status": "done",
                    "activeRecoveryAction": {"createdAt": "2026-06-11T10:00:00Z"},
                }
            ]
            mock_comments.return_value = [
                {"id": "1", "body": "done - resolved", "createdAt": "2026-06-11T09:00:00Z"},
            ]
            stats = mod.auto_resolve_recovery_actions(verbose=False, dry_run=True)
            assert stats["checked"] == 1
            assert stats["no_disposition"] == 1
            assert stats["auto_resolved"] == 0


class TestStatePersistence:
    """Tests for _load_state and _save_state functions."""

    def test_load_state_returns_empty_list_when_no_file(self, tmp_path):
        mod = _load_script_module("silent_run_watchdog.py")
        state_file = str(tmp_path / "nonexistent.json")
        with patch.object(mod, "STATE_FILE", state_file):
            result = mod._load_state()
            assert result == []

    def test_save_and_load_state(self, tmp_path):
        mod = _load_script_module("silent_run_watchdog.py")
        state_file = str(tmp_path / "test_state.json")
        with patch.object(mod, "STATE_FILE", state_file):
            classifications = [
                {"run_id": "abc123", "agent_id": "agent-1", "agent": "Coder", "classification": "active"},
                {"run_id": "def456", "agent_id": "agent-2", "agent": "DCO", "classification": "silent_api"},
            ]
            mod._save_state(classifications)
            loaded = mod._load_state()
            assert loaded == classifications

    def test_load_state_handles_corrupt_file(self, tmp_path):
        mod = _load_script_module("silent_run_watchdog.py")
        state_file = str(tmp_path / "corrupt.json")
        with open(state_file, "w") as f:
            f.write("this is not json")
        with patch.object(mod, "STATE_FILE", state_file):
            result = mod._load_state()
            assert result == []


class TestConsecutiveSilentApi:
    """Tests for _detect_consecutive_silent_api function."""

    def test_no_consecutive_when_previous_empty(self):
        mod = _load_script_module("silent_run_watchdog.py")
        current = [
            {"run_id": "abc", "agent_id": "a1", "agent": "Coder", "classification": "silent_api"},
        ]
        result = mod._detect_consecutive_silent_api(current, [])
        assert result == []

    def test_no_consecutive_when_previous_was_active(self):
        mod = _load_script_module("silent_run_watchdog.py")
        current = [
            {"run_id": "abc", "agent_id": "a1", "agent": "Coder", "classification": "silent_api"},
        ]
        previous = [
            {"run_id": "xyz", "agent_id": "a1", "agent": "Coder", "classification": "active"},
        ]
        result = mod._detect_consecutive_silent_api(current, previous)
        assert result == []

    def test_detects_consecutive_silent_api(self):
        mod = _load_script_module("silent_run_watchdog.py")
        current = [
            {"run_id": "abc", "agent_id": "a1", "agent": "Coder", "classification": "silent_api"},
        ]
        previous = [
            {"run_id": "xyz", "agent_id": "a1", "agent": "Coder", "classification": "silent_api"},
        ]
        result = mod._detect_consecutive_silent_api(current, previous)
        assert len(result) == 1
        assert result[0]["agent_id"] == "a1"

    def test_no_consecutive_for_different_classifications(self):
        mod = _load_script_module("silent_run_watchdog.py")
        current = [
            {"run_id": "abc", "agent_id": "a1", "agent": "Coder", "classification": "silent_both"},
        ]
        previous = [
            {"run_id": "xyz", "agent_id": "a1", "agent": "Coder", "classification": "silent_api"},
        ]
        result = mod._detect_consecutive_silent_api(current, previous)
        assert result == []

    def test_detects_consecutive_for_one_agent_among_many(self):
        mod = _load_script_module("silent_run_watchdog.py")
        current = [
            {"run_id": "abc", "agent_id": "a1", "agent": "Coder", "classification": "silent_api"},
            {"run_id": "def", "agent_id": "a2", "agent": "DCO", "classification": "active"},
        ]
        previous = [
            {"run_id": "xyz", "agent_id": "a1", "agent": "Coder", "classification": "silent_api"},
            {"run_id": "uvw", "agent_id": "a2", "agent": "DCO", "classification": "silent_stdout_only"},
        ]
        result = mod._detect_consecutive_silent_api(current, previous)
        assert len(result) == 1
        assert result[0]["agent_id"] == "a1"


class TestCreateCeoLoopWarning:
    """Tests for create_ceo_loop_warning function."""

    def test_dry_run_does_not_create_issue(self):
        mod = _load_script_module("silent_run_watchdog.py")
        with patch.object(mod, "requests") as mock_requests:
            result = mod.create_ceo_loop_warning(
                run_id="abc123",
                agent_name="Coder",
                agent_id="agent-1",
                stdout_bytes=5000,
                dry_run=True,
            )
            assert result is None
            mock_requests.post.assert_not_called()

    def test_creates_issue_when_not_dry_run(self):
        mod = _load_script_module("silent_run_watchdog.py")
        with patch.object(mod, "requests") as mock_requests:
            mock_response = mock_requests.post.return_value
            mock_response.json.return_value = {"id": "new-issue-123", "identifier": "HOM-2000"}
            mock_response.raise_for_status = lambda: None
            result = mod.create_ceo_loop_warning(
                run_id="abc123",
                agent_name="Coder",
                agent_id="agent-1",
                stdout_bytes=5000,
                dry_run=False,
            )
            assert result == "new-issue-123"
            mock_requests.post.assert_called_once()