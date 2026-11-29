from __future__ import annotations

import json
from pathlib import Path

import pytest

import homelab.transform as transform_mod
from homelab.dataset import Dataset
from homelab.storage.factory import is_sql_backend, resolve_backend
from homelab.transform import Input, InputHandle, Output, OutputHandle


def _cache_path_factory(base: Path):
    def _cache_path(name: str, branch: str) -> Path:
        return base / name.strip("/") / branch

    return _cache_path


def _isolate(monkeypatch, tmp_path: Path, *, mode: str = "local-hybrid") -> None:
    """Lenkt Registry und Cache in tmp_path, damit keine echten Dateien entstehen."""
    monkeypatch.setenv("HOMELAB_DATASET_REGISTRY_BACKEND", "json")
    monkeypatch.setenv("HOMELAB_DATASET_REGISTRY_PATH", str(tmp_path / "registry.json"))
    monkeypatch.setenv("HOMELAB_STORAGE_MODE", mode)
    monkeypatch.setenv("HOMELAB_GIT_BRANCH", "test")
    monkeypatch.setattr("homelab.dataset.get_dataset_cache_path", _cache_path_factory(tmp_path / "cache"))


class _DummyObjectStorage:
    """Minimales In-Memory-Object-Storage fuer Registry-/Sync-Tests."""

    def __init__(self) -> None:
        self.uploaded: dict[str, bytes] = {}

    def object_exists(self, key: str) -> bool:
        return key in self.uploaded

    def list_objects(self, prefix: str) -> list[str]:
        return [key for key in self.uploaded if key.startswith(prefix)]

    def upload_bytes(
        self, key: str, data: bytes, content_type: str = "application/octet-stream"
    ) -> None:
        self.uploaded[key] = data

    def download_object(self, key: str, destination: str) -> None:
        Path(destination).write_bytes(self.uploaded[key])


# ---------------------------------------------------------------------------
# Factory-Override
# ---------------------------------------------------------------------------

def test_resolve_backend_override_beats_env(monkeypatch) -> None:
    monkeypatch.setenv("HOMELAB_STORAGE_BACKEND", "minio")
    assert resolve_backend() == "minio"
    assert resolve_backend("SeaweedFS") == "seaweedfs"


def test_is_sql_backend() -> None:
    assert is_sql_backend("postgres") is True
    assert is_sql_backend("sql") is True
    assert is_sql_backend("seaweedfs") is False


# ---------------------------------------------------------------------------
# Dataset backend-Override
# ---------------------------------------------------------------------------

def test_dataset_explicit_local_backend(monkeypatch, tmp_path: Path) -> None:
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr("homelab.dataset.get_storage", lambda *a, **k: object())

    ds = Dataset("tests/override_local", backend="local")

    assert ds.storage_backend == "local"
    assert ds.storage_mode == "local-only"
    assert ds.object_storage is None
    assert ds.format == "delta"


def test_dataset_explicit_postgres_forces_sql_format(monkeypatch, tmp_path: Path) -> None:
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr("homelab.dataset.get_storage", lambda *a, **k: object())

    ds = Dataset("tests/override_pg", backend="postgres")

    assert ds.storage_backend == "postgres"
    assert ds.format == "sql"
    assert ds.storage_mode == "db-only"
    assert ds.object_storage is None


def test_dataset_explicit_postgres_with_non_sql_format_raises(monkeypatch, tmp_path: Path) -> None:
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr("homelab.dataset.get_storage", lambda *a, **k: object())

    with pytest.raises(ValueError):
        Dataset("tests/override_pg_conflict", backend="postgres", fmt="delta")


def test_dataset_explicit_object_backend_missing_raises(monkeypatch, tmp_path: Path) -> None:
    _isolate(monkeypatch, tmp_path, mode="local-hybrid")
    monkeypatch.setattr("homelab.dataset.get_storage", lambda *a, **k: object())
    monkeypatch.setattr("homelab.dataset.object_storage_available", lambda backend, bucket=None: False)

    with pytest.raises(ValueError):
        Dataset("tests/override_seaweedfs", backend="seaweedfs")


def test_dataset_explicit_object_backend_upgrades_local_only(monkeypatch, tmp_path: Path) -> None:
    _isolate(monkeypatch, tmp_path, mode="local-only")
    monkeypatch.setattr("homelab.dataset.get_storage", lambda *a, **k: object())
    monkeypatch.setattr("homelab.dataset.object_storage_available", lambda backend, bucket=None: True)
    monkeypatch.setattr("homelab.dataset.get_object_storage", lambda *a, **k: _DummyObjectStorage())

    ds = Dataset("tests/override_seaweedfs_hybrid", backend="seaweedfs")

    assert ds.storage_backend == "seaweedfs"
    assert ds.storage_mode == "local-hybrid"
    assert ds.object_storage is not None


def test_dataset_default_uses_env_backend(monkeypatch, tmp_path: Path) -> None:
    _isolate(monkeypatch, tmp_path, mode="local-hybrid")
    monkeypatch.setenv("HOMELAB_STORAGE_BACKEND", "seaweedfs")
    monkeypatch.setattr("homelab.dataset.get_storage", lambda *a, **k: object())
    monkeypatch.setattr("homelab.dataset.object_storage_available", lambda backend, bucket=None: True)
    monkeypatch.setattr("homelab.dataset.get_object_storage", lambda *a, **k: _DummyObjectStorage())

    ds = Dataset("tests/env_backend")

    assert ds.storage_backend == "seaweedfs"
    # Ohne expliziten Override bleibt das Format beim ENV-Default (delta).
    assert ds.format == "delta"


def test_dataset_default_falls_back_to_local_when_unavailable(monkeypatch, tmp_path: Path) -> None:
    """Ohne Override bleibt der bisherige stille Fallback auf local-only."""
    _isolate(monkeypatch, tmp_path, mode="local-hybrid")
    monkeypatch.setenv("HOMELAB_STORAGE_BACKEND", "seaweedfs")
    monkeypatch.setattr("homelab.dataset.get_storage", lambda *a, **k: object())
    monkeypatch.setattr("homelab.dataset.object_storage_available", lambda backend, bucket=None: False)

    ds = Dataset("tests/env_backend_unavailable")

    assert ds.storage_mode == "local-only"
    assert ds.object_storage is None


# ---------------------------------------------------------------------------
# Metadaten-Persistenz
# ---------------------------------------------------------------------------

def test_storage_backend_persisted_in_dataset_metadata(monkeypatch, tmp_path: Path) -> None:
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr("homelab.dataset.get_storage", lambda *a, **k: object())

    ds = Dataset("tests/persist_backend", backend="local", branch="main")

    meta_path = tmp_path / "cache" / "tests/persist_backend" / "_dataset.json"
    assert meta_path.exists()
    payload = json.loads(meta_path.read_text(encoding="utf-8"))
    assert payload["storage_backend"] == "local"
    assert payload["uuid"] == ds.dataset_uuid


# ---------------------------------------------------------------------------
# Mirror-Verhalten
# ---------------------------------------------------------------------------

def test_mirror_rejected_for_direct_sql_storage(monkeypatch, tmp_path: Path) -> None:
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr("homelab.dataset.get_storage", lambda *a, **k: object())

    ds = Dataset("tests/mirror_pg", backend="postgres")

    assert ds.supports_sql_mirror is False
    with pytest.raises(ValueError):
        ds.resolve_mirror_sql(True)


# ---------------------------------------------------------------------------
# transform.Output/OutputHandle
# ---------------------------------------------------------------------------

def test_output_dataclass_accepts_storage() -> None:
    spec = Output("datasets/x", storage="seaweedfs")
    assert spec.storage == "seaweedfs"


def test_output_handle_forces_sql_for_postgres_storage() -> None:
    handle = OutputHandle("datasets/x", None, "main", "postgres")
    assert handle.fmt == "sql"
    assert handle.storage == "postgres"


def test_output_handle_rejects_sql_conflict() -> None:
    with pytest.raises(ValueError):
        OutputHandle("datasets/x", "delta", "main", "postgres")


def test_output_handle_without_storage_uses_env_fmt() -> None:
    handle = OutputHandle("datasets/x", None, "main", None)
    assert handle.storage is None
    assert handle.fmt == "delta"


# ---------------------------------------------------------------------------
# transform.Input/InputHandle
# ---------------------------------------------------------------------------

def test_input_dataclass_accepts_storage() -> None:
    spec = Input("datasets/x", storage="seaweedfs")
    assert spec.storage == "seaweedfs"


def test_input_handle_forces_sql_for_postgres_storage() -> None:
    handle = InputHandle("datasets/x", None, "main", "postgres")
    assert handle.fmt == "sql"
    assert handle.storage == "postgres"


def test_input_handle_passes_storage_to_dataset(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class _FakeDataset:
        def __init__(self, name, branch=None, fmt=None, backend=None):
            captured["name"] = name
            captured["backend"] = backend
            captured["fmt"] = fmt

    monkeypatch.setattr(transform_mod, "Dataset", _FakeDataset)
    handle = InputHandle("datasets/x", None, "main", "seaweedfs")
    _ = handle.ds

    assert captured["backend"] == "seaweedfs"
    assert captured["fmt"] == "delta"


def test_output_handle_passes_storage_to_dataset(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class _FakeDataset:
        def __init__(self, name, branch=None, fmt=None, backend=None):
            captured["backend"] = backend
            captured["fmt"] = fmt

    monkeypatch.setattr(transform_mod, "Dataset", _FakeDataset)
    handle = OutputHandle("datasets/x", None, "main", "postgres")
    _ = handle.ds

    assert captured["backend"] == "postgres"
    assert captured["fmt"] == "sql"
