"""Tests der Delta-Wartungs-Engine im Basispaket (ohne Frontend/Templates)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from homelab.delta import maintenance as dm
from homelab.delta.storage import ObjectMeta, StorageCapabilities


@pytest.fixture(autouse=True)
def _no_vault(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOMELAB_VAULT_ENABLED", "false")


def _build_delta(base: Path, versions: int = 2) -> None:
    """Schreibt ``versions`` Delta-Versionen (jede ein Overwrite-Commit)."""
    import pandas as pd
    from deltalake import write_deltalake

    for i in range(versions):
        write_deltalake(str(base), pd.DataFrame({"a": [i]}), mode="overwrite")


class FakeOps:
    """In-Memory-Implementierung der DeltaStorageOps für Unit-Tests."""

    provider = "minio"

    def __init__(
        self,
        files: dict[str, bytes] | None = None,
        mtimes: dict[str, datetime] | None = None,
        *,
        capabilities: StorageCapabilities | None = None,
    ) -> None:
        self.files = dict(files or {})
        self.mtimes = dict(mtimes or {})
        self.capabilities = capabilities or StorageCapabilities(
            delta_read=True,
            delta_write=True,
            delta_maintenance=True,
            list_with_mtime=True,
            delete_object=True,
            bulk_delete=True,
            server_side_copy=True,
            presigned_urls=True,
            object_versioning=True,
        )
        self.uploaded: list[str] = []
        self.deleted: list[str] = []
        self._stats: dict[str, int] = {}

    def stats(self) -> dict[str, int]:
        return dict(self._stats)

    def _count(self, name: str, amount: int = 1) -> None:
        self._stats[name] = self._stats.get(name, 0) + amount

    def list(self, prefix: str) -> list[ObjectMeta]:
        self._count("list")
        out = [
            ObjectMeta(
                key=key,
                last_modified=self.mtimes.get(key, datetime.now(UTC)),
                size=len(data),
            )
            for key, data in self.files.items()
            if key.startswith(prefix)
        ]
        self._count("objects_listed", len(out))
        return out

    def download(self, key: str, destination: Path) -> None:
        if key not in self.files:
            raise FileNotFoundError(key)
        self._count("download")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(self.files[key])

    def upload(self, key: str, data: bytes, content_type: str) -> None:
        self._count("upload")
        self.files[key] = data
        self.uploaded.append(key)

    def delete(self, keys: list[str]) -> int:
        self._count("delete", len(keys))
        removed = 0
        for key in keys:
            if key in self.files:
                del self.files[key]
                removed += 1
            self.deleted.append(key)
        return removed


def _fake_from_base(
    base: Path, dataset_id: str = "uuid", branch: str = "main"
) -> FakeOps:
    files: dict[str, bytes] = {}
    for f in (base / "_delta_log").iterdir():
        if f.is_file():
            files[f"{dataset_id}/{branch}/_delta_log/{f.name}"] = f.read_bytes()
    return FakeOps(files)


def _use_fake(monkeypatch: pytest.MonkeyPatch, fake: FakeOps) -> None:
    monkeypatch.setattr(dm, "get_delta_storage_ops", lambda provider, bucket: fake)


class TestLogRetention:
    def test_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("HOMELAB_DELTA_LOG_RETENTION_HOURS", raising=False)
        assert dm._log_retention_hours() == dm.DEFAULT_LOG_RETENTION_HOURS

    def test_env_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("HOMELAB_DELTA_LOG_RETENTION_HOURS", "12")
        assert dm._log_retention_hours() == 12

    def test_invalid_falls_back(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("HOMELAB_DELTA_LOG_RETENTION_HOURS", "abc")
        assert dm._log_retention_hours() == dm.DEFAULT_LOG_RETENTION_HOURS


class TestCheckpointVersion:
    def test_returns_highest(self, tmp_path: Path) -> None:
        log = tmp_path / "_delta_log"
        log.mkdir()
        (log / "00000000000000000005.checkpoint.aaa.parquet").write_bytes(b"")
        (log / "00000000000000000009.checkpoint.bbb.parquet").write_bytes(b"")
        assert dm._checkpoint_version(tmp_path) == 9

    def test_none_without_checkpoint(self, tmp_path: Path) -> None:
        assert dm._checkpoint_version(tmp_path) is None


class TestExpirableVersions:
    def test_requires_checkpoint(self, tmp_path: Path) -> None:
        base = tmp_path / "tbl"
        _build_delta(base, versions=3)
        assert dm._expirable_versions(base, 0) == []

    def test_versions_before_checkpoint(self, tmp_path: Path) -> None:
        from deltalake import DeltaTable

        base = tmp_path / "tbl"
        _build_delta(base, versions=3)
        DeltaTable(str(base)).create_checkpoint()
        assert dm._expirable_versions(base, 0) == [0, 1]

    def test_retention_not_elapsed(self, tmp_path: Path) -> None:
        from deltalake import DeltaTable

        base = tmp_path / "tbl"
        _build_delta(base, versions=3)
        DeltaTable(str(base)).create_checkpoint()
        assert dm._expirable_versions(base, 24 * 365) == []


class TestInfoSync:
    def test_unsupported_provider(self) -> None:
        info = dm._info_sync("postgres", "b", "uuid", "main")
        assert info["available"] is False
        assert "Capability" in info["error"]
        assert info["capabilities"]["delta_maintenance"] is False

    def test_merges_expirable_and_latest(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from deltalake import DeltaTable

        base = tmp_path / "tbl"
        _build_delta(base, versions=3)
        DeltaTable(str(base)).create_checkpoint()
        _use_fake(monkeypatch, _fake_from_base(base))
        monkeypatch.setenv("HOMELAB_DELTA_LOG_RETENTION_HOURS", "0")

        info = dm._info_sync("minio", "b", "uuid", "main")

        assert info["available"] is True
        assert info["checkpoint_version"] == 2
        assert info["retention_hours"] == 0
        assert [v["version"] for v in info["versions"] if v["expirable"]] == [0, 1]
        assert [v["version"] for v in info["versions"] if v["is_latest"]] == [2]
        assert info["can_checkpoint"] is False
        assert info["capabilities"]["delta_maintenance"] is True

    def test_capability_denies_maintenance(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        base = tmp_path / "tbl"
        _build_delta(base, versions=1)
        fake = _fake_from_base(base)
        fake.capabilities = StorageCapabilities(delta_read=True, delta_write=True)
        _use_fake(monkeypatch, fake)

        info = dm._info_sync("minio", "b", "uuid", "main")

        assert info["available"] is False
        assert "delta_maintenance=false" in info["error"]

    def test_missing_log(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _use_fake(monkeypatch, FakeOps())
        info = dm._info_sync("minio", "b", "uuid", "main")
        assert info["available"] is False
        assert "Kein _delta_log" in info["error"]


class TestCheckpointSync:
    def test_creates_and_uploads_only_new_files(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        base = tmp_path / "tbl"
        _build_delta(base, versions=2)
        fake = _fake_from_base(base)
        _use_fake(monkeypatch, fake)

        result = dm._checkpoint_sync("minio", "b", "uuid", "main")

        assert result["available"] is True
        assert result["checkpoint_version"] == 1
        assert any(".checkpoint." in key for key in fake.uploaded)
        assert "_last_checkpoint" in fake.uploaded[-1]
        assert not any(
            key.endswith(".json") and "checkpoint" not in key for key in fake.uploaded
        )
        assert result["uploaded"] == len(fake.uploaded)


class TestDeleteSync:
    def test_only_expirable_removed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from deltalake import DeltaTable

        base = tmp_path / "tbl"
        _build_delta(base, versions=3)
        DeltaTable(str(base)).create_checkpoint()
        fake = _fake_from_base(base)
        _use_fake(monkeypatch, fake)
        monkeypatch.setenv("HOMELAB_DELTA_LOG_RETENTION_HOURS", "0")

        result = dm._delete_sync("minio", "b", "uuid", "main", [0, 1, 2])

        assert result["available"] is True
        assert result["deleted"] == [0, 1]
        assert len(fake.deleted) == 2
        assert all(key.endswith(".json") for key in fake.deleted)


class TestVacuumSync:
    def test_deletes_unreferenced_parquet(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        base = tmp_path / "tbl"
        _build_delta(base, versions=1)
        fake = _fake_from_base(base)
        old = datetime.now(UTC) - timedelta(days=30)
        fake.files["uuid/main/orphan.parquet"] = b"orphan"
        fake.mtimes["uuid/main/orphan.parquet"] = old
        checkpoint = (
            "uuid/main/_delta_log/00000000000000000000.checkpoint.x.parquet"
        )
        fake.files[checkpoint] = b"cp"
        fake.mtimes[checkpoint] = old
        _use_fake(monkeypatch, fake)

        result = dm._vacuum_sync("minio", "b", "uuid", "main", 0)

        assert result["available"] is True
        assert fake.deleted == ["uuid/main/orphan.parquet"]

    def test_without_mtime_does_not_delete(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        base = tmp_path / "tbl"
        _build_delta(base, versions=1)
        fake = _fake_from_base(base)
        fake.files["uuid/main/orphan.parquet"] = b"orphan"
        fake.capabilities = StorageCapabilities(
            delta_read=True,
            delta_write=True,
            delta_maintenance=True,
            list_with_mtime=False,
            delete_object=True,
        )
        _use_fake(monkeypatch, fake)

        result = dm._vacuum_sync("minio", "b", "uuid", "main", 0)

        assert result["available"] is False
        assert "list_with_mtime=false" in result["error"]
        assert fake.deleted == []


class TestAsyncApi:
    def test_info_without_branch(self) -> None:
        result = asyncio.run(dm.delta_maintenance_info("minio", "b", "uuid", ""))
        assert result["available"] is False

    def test_delete_without_versions(self) -> None:
        result = asyncio.run(
            dm.delete_delta_versions("minio", "b", "uuid", "main", [])
        )
        assert result["available"] is False
        assert "Keine Versionen" in result["error"]
