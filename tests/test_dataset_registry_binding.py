from __future__ import annotations

import json
from pathlib import Path

from homelab.dataset import Dataset


class _DummyObjectStorage:
    def __init__(self) -> None:
        self.uploaded: list[str] = []
        self.objects: dict[str, bytes] = {}

    def upload_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        self.uploaded.append(key)
        self.objects[key] = data

    def list_objects(self, prefix: str):
        return [key for key in self.objects if key.startswith(prefix)]

    def object_exists(self, key: str) -> bool:
        return key in self.objects

    def download_object(self, key: str, destination: str) -> None:
        Path(destination).write_bytes(self.objects[key])

    def delete(self, dataset_path: str, branch: str) -> None:
        prefix = f"{dataset_path}/{branch}/"
        for key in list(self.objects):
            if key.startswith(prefix):
                self.objects.pop(key, None)


def _cache_path_factory(base: Path):
    def _cache_path(dataset_name: str, branch: str) -> Path:
        path = base / dataset_name / branch
        path.mkdir(parents=True, exist_ok=True)
        return path

    return _cache_path


def test_dataset_registry_reuses_uuid_for_same_virtual_path(monkeypatch, tmp_path: Path) -> None:
    registry_path = tmp_path / "path_to_uuid.json"

    monkeypatch.setenv("HOMELAB_DATASET_REGISTRY_BACKEND", "json")
    monkeypatch.setenv("HOMELAB_DATASET_REGISTRY_PATH", str(registry_path))
    monkeypatch.setenv("HOMELAB_STORAGE_MODE", "local-only")
    monkeypatch.setattr("homelab.dataset.get_storage", lambda *a, **k: object())
    monkeypatch.setattr("homelab.dataset.object_storage_available", lambda backend, bucket=None: False)
    monkeypatch.setattr("homelab.dataset.get_dataset_cache_path", _cache_path_factory(tmp_path / "cache"))

    ds1 = Dataset("tests/test_dataset_binary/test", branch="1.0.5", fmt="binary")
    ds2 = Dataset("tests/test_dataset_binary/test", branch="1.0.6", fmt="binary")

    assert ds1.dataset_uuid == ds2.dataset_uuid
    assert len(ds1.dataset_uuid) == 32

    payload = json.loads(registry_path.read_text(encoding="utf-8"))
    assert payload["entries"][0]["virtual_path"] == "tests/test_dataset_binary/test"
    assert payload["entries"][0]["dataset_uuid"] == ds1.dataset_uuid
    dataset_meta_path = tmp_path / "cache" / "tests/test_dataset_binary/test" / "_dataset.json"
    assert dataset_meta_path.exists()
    dataset_meta = json.loads(dataset_meta_path.read_text(encoding="utf-8"))
    assert dataset_meta["virtual_path"] == "tests/test_dataset_binary/test"
    assert dataset_meta["uuid"] == ds1.dataset_uuid


def test_dataset_binary_upload_uses_uuid_prefix_in_object_storage(monkeypatch, tmp_path: Path) -> None:
    registry_path = tmp_path / "path_to_uuid.json"
    object_storage = _DummyObjectStorage()

    monkeypatch.setenv("HOMELAB_DATASET_REGISTRY_BACKEND", "json")
    monkeypatch.setenv("HOMELAB_DATASET_REGISTRY_PATH", str(registry_path))
    monkeypatch.setenv("HOMELAB_STORAGE_MODE", "external-only")
    monkeypatch.setattr("homelab.dataset.get_storage", lambda *a, **k: object())
    monkeypatch.setattr("homelab.dataset.object_storage_available", lambda backend, bucket=None: True)
    monkeypatch.setattr("homelab.dataset.get_object_storage", lambda *a, **k: object_storage)
    monkeypatch.setattr("homelab.dataset.get_dataset_cache_path", _cache_path_factory(tmp_path / "cache"))

    ds = Dataset("tests/test_dataset_binary/test", branch="1.0.5", fmt="binary")
    source_file = tmp_path / "input.bin"
    source_file.write_bytes(b"abc123")
    ds.upload_file(source_file, "payload/file.bin")

    expected_prefix = f"{ds.dataset_uuid}/1.0.5/"
    assert any(key.startswith(expected_prefix) for key in object_storage.uploaded)
    assert f"{ds.dataset_uuid}/1.0.5/payload/file.bin" in object_storage.uploaded
    assert "_registry/path_to_uuid.json" in object_storage.uploaded
    assert f"{ds.dataset_uuid}/_dataset.json" in object_storage.uploaded


def test_dataset_uses_postgres_registry_backend_when_configured(monkeypatch, tmp_path: Path) -> None:
    class _DummyPgBackend:
        def __init__(self) -> None:
            self.called = False

        def load_entries(self):
            return []

        def save_entries(self, entries):
            return None

        def get_or_create_uuid(self, virtual_path: str, metadata=None) -> str:
            self.called = True
            return "0123456789abcdef0123456789abcdef"

    dummy_backend = _DummyPgBackend()
    called_with = {}

    monkeypatch.setenv("HOMELAB_DATASET_REGISTRY_BACKEND", "postgres")
    monkeypatch.setenv("HOMELAB_STORAGE_BACKEND", "minio")
    monkeypatch.setenv("HOMELAB_MINIO_BUCKET", "homelab-dev")
    monkeypatch.setenv("HOMELAB_STORAGE_MODE", "local-only")
    monkeypatch.setattr("homelab.dataset.get_storage", lambda *a, **k: object())
    monkeypatch.setattr("homelab.dataset.object_storage_available", lambda backend, bucket=None: False)
    monkeypatch.setattr("homelab.dataset.get_dataset_cache_path", _cache_path_factory(tmp_path / "cache"))

    def _fake_from_context(connector: str, bucket: str):
        called_with["connector"] = connector
        called_with["bucket"] = bucket
        return dummy_backend

    monkeypatch.setattr(
        "homelab.dataset.PostgresRegistryBackend.from_context",
        _fake_from_context,
    )

    ds = Dataset("tests/test_dataset_binary/test", branch="1.0.5", fmt="binary")
    assert ds.dataset_uuid == "0123456789abcdef0123456789abcdef"
    assert dummy_backend.called
    assert called_with == {"connector": "minio", "bucket": "homelab-dev"}
