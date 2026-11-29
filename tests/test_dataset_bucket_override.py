"""Tests für den optionalen Per-Dataset-Bucket-Override.

Deckt drei Ebenen ab:
  * Factory: ``object_storage_available``/``get_object_storage`` mit ``bucket``.
  * Dataset: Weitergabe des Buckets an Storage-/Object-Storage-Factory.
  * Metadaten: Persistenz des Buckets in ``_metadata.json``/``_dataset.json``.

Es findet keine echte Storage-I/O statt — Storage-Klassen/Clients sind gemockt.
"""

from __future__ import annotations

import json
from pathlib import Path

from homelab.dataset import Dataset
from homelab.storage import factory
from homelab.storage.factory import get_object_storage, object_storage_available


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
    monkeypatch.setattr(
        "homelab.dataset.get_dataset_cache_path",
        _cache_path_factory(tmp_path / "cache"),
    )


class _DummyObjectStorage:
    """Minimales In-Memory-Object-Storage für Sync-/Registry-Tests."""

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
# object_storage_available mit explizitem Bucket
# ---------------------------------------------------------------------------

def _patch_env(monkeypatch, **values) -> None:
    """Ersetzt factory.get_env isoliert (kein .env-/Vault-Zugriff im Test)."""
    monkeypatch.setattr(factory, "get_env", lambda key, default=None, **_: values.get(key, default))


def test_available_minio_uses_explicit_bucket_without_env(monkeypatch) -> None:
    _patch_env(
        monkeypatch,
        HOMELAB_MINIO_ENDPOINT="http://minio:9000",
        HOMELAB_MINIO_ACCESS_KEY="ak",
        HOMELAB_MINIO_SECRET_KEY="sk",
    )

    assert object_storage_available("minio") is False
    assert object_storage_available("minio", bucket="override-bucket") is True


def test_available_seaweedfs_uses_explicit_bucket_without_env(monkeypatch) -> None:
    _patch_env(
        monkeypatch,
        HOMELAB_SEAWEEDFS_ENDPOINT="http://seaweed:8333",
        HOMELAB_SEAWEEDFS_ACCESS_KEY="ak",
        HOMELAB_SEAWEEDFS_SECRET_KEY="sk",
    )

    assert object_storage_available("seaweedfs") is False
    assert object_storage_available("seaweedfs", bucket="override-bucket") is True


def test_available_s3_uses_explicit_bucket_without_env(monkeypatch) -> None:
    _patch_env(
        monkeypatch,
        HOMELAB_S3_ACCESS_KEY="ak",
        HOMELAB_S3_SECRET_KEY="sk",
    )

    assert object_storage_available("s3") is False
    assert object_storage_available("s3", bucket="override-bucket") is True


def test_available_without_bucket_falls_back_to_env(monkeypatch) -> None:
    _patch_env(
        monkeypatch,
        HOMELAB_MINIO_ENDPOINT="http://minio:9000",
        HOMELAB_MINIO_ACCESS_KEY="ak",
        HOMELAB_MINIO_SECRET_KEY="sk",
        HOMELAB_MINIO_BUCKET="env-bucket",
    )

    assert object_storage_available("minio") is True
    assert object_storage_available("minio", bucket="") is True


# ---------------------------------------------------------------------------
# get_object_storage/get_storage reichen den Bucket durch
# ---------------------------------------------------------------------------

def test_get_object_storage_forwards_bucket_to_seaweedfs(monkeypatch) -> None:
    _patch_env(
        monkeypatch,
        HOMELAB_SEAWEEDFS_ENDPOINT="http://seaweed:8333",
        HOMELAB_SEAWEEDFS_ACCESS_KEY="ak",
        HOMELAB_SEAWEEDFS_SECRET_KEY="sk",
        HOMELAB_SEAWEEDFS_BUCKET="env-bucket",
    )

    captured: dict[str, object] = {}

    class _FakeSeaweed:
        def __init__(self, bucket: str | None = None) -> None:
            captured["bucket"] = bucket

    monkeypatch.setattr(factory, "SeaweedFSObjectStorage", _FakeSeaweed)

    get_object_storage("seaweedfs", bucket="my-bucket")

    assert captured["bucket"] == "my-bucket"


def test_get_storage_forwards_bucket_to_blob(monkeypatch) -> None:
    _patch_env(
        monkeypatch,
        HOMELAB_MINIO_ENDPOINT="http://minio:9000",
        HOMELAB_MINIO_ACCESS_KEY="ak",
        HOMELAB_MINIO_SECRET_KEY="sk",
        HOMELAB_MINIO_BUCKET="env-bucket",
    )

    captured: dict[str, object] = {}

    class _FakeBlob:
        def __init__(self, bucket: str | None = None) -> None:
            captured["bucket"] = bucket

    monkeypatch.setattr(factory, "BlobStorage", _FakeBlob)

    factory.get_storage("minio", bucket="my-bucket")

    assert captured["bucket"] == "my-bucket"


def test_get_object_storage_without_bucket_passes_none(monkeypatch) -> None:
    _patch_env(
        monkeypatch,
        HOMELAB_SEAWEEDFS_ENDPOINT="http://seaweed:8333",
        HOMELAB_SEAWEEDFS_ACCESS_KEY="ak",
        HOMELAB_SEAWEEDFS_SECRET_KEY="sk",
        HOMELAB_SEAWEEDFS_BUCKET="env-bucket",
    )

    captured: dict[str, object] = {}

    class _FakeSeaweed:
        def __init__(self, bucket: str | None = None) -> None:
            captured["bucket"] = bucket

    monkeypatch.setattr(factory, "SeaweedFSObjectStorage", _FakeSeaweed)

    get_object_storage("seaweedfs")

    assert captured["bucket"] is None


# ---------------------------------------------------------------------------
# Dataset: Weitergabe + Normalisierung + Backward-Compat
# ---------------------------------------------------------------------------

def test_dataset_forwards_bucket_to_factories(monkeypatch, tmp_path: Path) -> None:
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "homelab.dataset.object_storage_available",
        lambda backend, bucket=None: True,
    )

    calls: dict[str, object] = {}

    def _fake_get_storage(backend=None, bucket=None):
        calls["storage_bucket"] = bucket
        return object()

    def _fake_get_object_storage(backend=None, bucket=None):
        calls["object_bucket"] = bucket
        return _DummyObjectStorage()

    monkeypatch.setattr("homelab.dataset.get_storage", _fake_get_storage)
    monkeypatch.setattr("homelab.dataset.get_object_storage", _fake_get_object_storage)

    ds = Dataset("tests/bucket_forward", backend="seaweedfs", bucket="  my-bucket  ")

    assert ds.bucket == "my-bucket"
    assert calls["storage_bucket"] == "my-bucket"
    assert calls["object_bucket"] == "my-bucket"


def test_dataset_without_bucket_forwards_none(monkeypatch, tmp_path: Path) -> None:
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "homelab.dataset.object_storage_available",
        lambda backend, bucket=None: True,
    )
    monkeypatch.setattr("homelab.dataset.get_storage", lambda backend=None, bucket=None: object())
    monkeypatch.setattr(
        "homelab.dataset.get_object_storage",
        lambda backend=None, bucket=None: _DummyObjectStorage(),
    )

    ds = Dataset("tests/bucket_default", backend="seaweedfs")

    assert ds.bucket is None


def test_dataset_blank_bucket_normalizes_to_none(monkeypatch, tmp_path: Path) -> None:
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr("homelab.dataset.get_storage", lambda backend=None, bucket=None: object())

    ds = Dataset("tests/bucket_blank", backend="local", bucket="   ")

    assert ds.bucket is None


def test_dataset_explicit_bucket_makes_backend_available(monkeypatch, tmp_path: Path) -> None:
    """Ein expliziter Bucket ersetzt den fehlenden ENV-Bucket in der Prüfung."""
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("HOMELAB_STORAGE_BACKEND", "seaweedfs")
    monkeypatch.delenv("HOMELAB_SEAWEEDFS_BUCKET", raising=False)
    for key in (
        "HOMELAB_SEAWEEDFS_ENDPOINT",
        "HOMELAB_SEAWEEDFS_ACCESS_KEY",
        "HOMELAB_SEAWEEDFS_SECRET_KEY",
    ):
        monkeypatch.setenv(key, "x")

    seen: dict[str, object] = {}

    def _available(backend, bucket=None):
        seen["bucket"] = bucket
        return bool(bucket)

    monkeypatch.setattr("homelab.dataset.object_storage_available", _available)
    monkeypatch.setattr("homelab.dataset.get_storage", lambda backend=None, bucket=None: object())
    monkeypatch.setattr(
        "homelab.dataset.get_object_storage",
        lambda backend=None, bucket=None: _DummyObjectStorage(),
    )

    ds = Dataset("tests/bucket_available", bucket="explicit-bucket")

    assert seen["bucket"] == "explicit-bucket"
    assert ds.storage_mode == "local-hybrid"
    assert ds.object_storage is not None


# ---------------------------------------------------------------------------
# Metadaten-Persistenz
# ---------------------------------------------------------------------------

def test_bucket_persisted_in_metadata(monkeypatch, tmp_path: Path) -> None:
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr("homelab.dataset.get_storage", lambda backend=None, bucket=None: object())

    ds = Dataset("tests/persist_bucket", backend="local", branch="main", bucket="my-bucket")

    meta_path = tmp_path / "cache" / "tests/persist_bucket" / "main" / "_metadata.json"
    assert meta_path.exists()
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["dataset"]["bucket"] == "my-bucket"

    dataset_meta_path = tmp_path / "cache" / "tests/persist_bucket" / "_dataset.json"
    assert dataset_meta_path.exists()
    assert json.loads(dataset_meta_path.read_text(encoding="utf-8"))["bucket"] == "my-bucket"
    assert ds.bucket == "my-bucket"


def test_bucket_not_persisted_when_unset(monkeypatch, tmp_path: Path) -> None:
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr("homelab.dataset.get_storage", lambda backend=None, bucket=None: object())

    Dataset("tests/persist_bucket_none", backend="local", branch="main")

    dataset_meta_path = tmp_path / "cache" / "tests/persist_bucket_none" / "_dataset.json"
    payload = json.loads(dataset_meta_path.read_text(encoding="utf-8"))
    assert "bucket" not in payload


# ---------------------------------------------------------------------------
# Storage-Klassen akzeptieren den Bucket-Parameter
# ---------------------------------------------------------------------------

def test_blob_storage_accepts_bucket(monkeypatch) -> None:
    from homelab.storage_backends.blob import BlobStorage

    class _FakeMinio:
        def __init__(self) -> None:
            self.default_bucket = "env-bucket"

    monkeypatch.setattr("homelab.storage_backends.blob.MinioClient", _FakeMinio)
    storage = BlobStorage(bucket="override")

    assert storage.client.default_bucket == "override"
    assert storage.bucket == "override"


def test_blob_storage_without_bucket_keeps_env_default(monkeypatch) -> None:
    from homelab.storage_backends.blob import BlobStorage

    class _FakeMinio:
        def __init__(self) -> None:
            self.default_bucket = "env-bucket"

    monkeypatch.setattr("homelab.storage_backends.blob.MinioClient", _FakeMinio)
    storage = BlobStorage()

    assert storage.client.default_bucket == "env-bucket"
    assert storage.bucket == "env-bucket"


def test_seafile_storage_uses_bucket_as_library_root(monkeypatch) -> None:
    from homelab.storage_backends.seafile import SeafileStorage

    monkeypatch.setenv("HOMELAB_SEAFILE_HOST", "https://cloud.example/seafdav")
    monkeypatch.setenv("HOMELAB_SEAFILE_USERNAME", "u@example.com")
    monkeypatch.setenv("HOMELAB_SEAFILE_TOKEN", "t")
    monkeypatch.delenv("HOMELAB_SEAFILE_ROOT_PATH", raising=False)

    storage = SeafileStorage(bucket="my-library")

    assert storage.root_path == "my-library"


def test_postgres_storage_accepts_bucket_without_effect() -> None:
    from homelab.storage_backends.postgres import PostgresStorage

    storage = PostgresStorage(bucket="ignored")
    assert storage.bucket == "ignored"
