from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

import homelab.dataset as dataset_mod
from homelab.dataset import Dataset


class _FakeObjectStorage:
    """Minimales In-Memory-Object-Storage für local-hybrid-Tests."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def upload_bytes(
        self, key: str, data: bytes, content_type: str = "application/octet-stream"
    ) -> None:
        self.objects[key] = data

    def list_objects(self, prefix: str) -> list[str]:
        return [key for key in self.objects if key.startswith(prefix)]

    def object_exists(self, key: str) -> bool:
        return key in self.objects

    def download_object(self, key: str, destination: str) -> None:
        path = Path(destination)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.objects[key])

    def delete(self, dataset_path: str, branch: str) -> None:
        prefix = f"{dataset_path}/{branch}/"
        for key in list(self.objects):
            if key.startswith(prefix):
                self.objects.pop(key, None)


@pytest.fixture
def hybrid_storage(monkeypatch, tmp_path: Path) -> _FakeObjectStorage:
    storage = _FakeObjectStorage()
    monkeypatch.setenv("HOMELAB_STORAGE_MODE", "local-hybrid")
    monkeypatch.setenv("HOMELAB_STORAGE_BACKEND", "seaweedfs")
    monkeypatch.setenv("HOMELAB_GIT_BRANCH", "test")
    monkeypatch.setenv("HOMELAB_DATASET_REGISTRY_BACKEND", "json")
    monkeypatch.setenv("HOMELAB_DATASET_REGISTRY_PATH", str(tmp_path / "registry.json"))
    monkeypatch.delenv("HOMELAB_DATASET_MODE", raising=False)

    monkeypatch.setattr(
        dataset_mod,
        "get_dataset_cache_path",
        lambda name, branch: tmp_path / "cache" / name.strip("/") / branch,
    )
    monkeypatch.setattr(dataset_mod, "get_object_storage", lambda *a, **k: storage)
    monkeypatch.setattr(dataset_mod, "object_storage_available", lambda backend, bucket=None: True)
    monkeypatch.setattr(dataset_mod, "get_storage", lambda *a, **k: object())
    return storage


def test_hybrid_delta_write_uploads_data(hybrid_storage: _FakeObjectStorage) -> None:
    """local-hybrid muss geschriebene Delta-Dateien nach Remote spiegeln.

    Regression: Zuvor wurden nur _metadata.json/_dataset.json hochgeladen —
    im Object Storage erschien das Dataset ohne Daten.
    """
    ds = Dataset("tests/hybrid_delta", fmt="delta")
    ds.write(pd.DataFrame({"v": [1, 2, 3]}))

    prefix = f"{ds.dataset_uuid}/test/"
    keys = hybrid_storage.list_objects(prefix)
    assert any(key.endswith(".parquet") for key in keys), keys
    assert any("_delta_log" in key and key.endswith(".json") for key in keys), keys
    # Metadaten sind weiterhin vorhanden
    assert f"{prefix}_metadata.json" in hybrid_storage.objects


def test_hybrid_delta_append_uploads_second_version(hybrid_storage: _FakeObjectStorage) -> None:
    ds = Dataset("tests/hybrid_delta_append", fmt="delta")
    ds.write(pd.DataFrame({"v": [1, 2, 3]}), mode="overwrite")
    ds.write(pd.DataFrame({"v": [4, 5]}), mode="append")

    prefix = f"{ds.dataset_uuid}/test/"
    log_versions = [
        key for key in hybrid_storage.list_objects(prefix)
        if "_delta_log" in key and key.endswith(".json")
    ]
    assert len(log_versions) >= 2, log_versions


def test_hybrid_binary_upload_uploads_data(
    hybrid_storage: _FakeObjectStorage, tmp_path: Path
) -> None:
    ds = Dataset("tests/hybrid_binary", fmt="binary")
    src = tmp_path / "payload.bin"
    src.write_bytes(b"abc123")

    ds.upload_file(src, "payload/file.bin")

    assert f"{ds.dataset_uuid}/test/payload/file.bin" in hybrid_storage.objects


def test_local_only_write_does_not_touch_remote(monkeypatch, tmp_path: Path) -> None:
    """local-only bleibt rein lokal — kein Upload."""
    storage = _FakeObjectStorage()
    monkeypatch.setenv("HOMELAB_STORAGE_MODE", "local-only")
    monkeypatch.setenv("HOMELAB_STORAGE_BACKEND", "local")
    monkeypatch.setenv("HOMELAB_GIT_BRANCH", "test")
    monkeypatch.setenv("HOMELAB_DATASET_REGISTRY_BACKEND", "json")
    monkeypatch.setenv("HOMELAB_DATASET_REGISTRY_PATH", str(tmp_path / "registry.json"))
    monkeypatch.setattr(
        dataset_mod,
        "get_dataset_cache_path",
        lambda name, branch: tmp_path / "cache" / name.strip("/") / branch,
    )
    monkeypatch.setattr(dataset_mod, "get_object_storage", lambda *a, **k: storage)
    monkeypatch.setattr(dataset_mod, "get_storage", lambda *a, **k: object())

    ds = Dataset("tests/local_only", fmt="delta")
    ds.write(pd.DataFrame({"v": [1]}))

    assert storage.objects == {}
