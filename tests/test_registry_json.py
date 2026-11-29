from __future__ import annotations

import uuid

import pytest

from homelab.registry import (
    DatasetPathRegistry,
    JsonRegistryBackend,
    ObjectStorageJsonRegistryBackend,
)


def test_registry_write_and_read_roundtrip(tmp_path) -> None:
    registry_path = tmp_path / "registry" / "path_to_uuid.json"
    dataset_uuid = str(uuid.uuid4())

    writer = DatasetPathRegistry(JsonRegistryBackend(registry_path))
    writer.load()
    writer.register(
        virtual_path="tests/test_dataset_binary/test",
        dataset_uuid=dataset_uuid,
        metadata={"owner": "ci"},
    )
    writer.save()

    reader = DatasetPathRegistry(JsonRegistryBackend(registry_path))
    reader.load()

    assert reader.resolve_uuid("tests/test_dataset_binary/test") == dataset_uuid
    assert reader.resolve_path(dataset_uuid) == "tests/test_dataset_binary/test"
    assert reader.get_entry("tests/test_dataset_binary/test").metadata["owner"] == "ci"


def test_registry_rejects_same_path_with_different_uuid(tmp_path) -> None:
    registry = DatasetPathRegistry(JsonRegistryBackend(tmp_path / "registry.json"))
    registry.load()
    registry.register("tests/a", str(uuid.uuid4()))

    with pytest.raises(ValueError, match="already mapped"):
        registry.register("tests/a", str(uuid.uuid4()))


def test_registry_rejects_same_uuid_with_different_path(tmp_path) -> None:
    dataset_uuid = str(uuid.uuid4())
    registry = DatasetPathRegistry(JsonRegistryBackend(tmp_path / "registry.json"))
    registry.load()
    registry.register("tests/a", dataset_uuid)

    with pytest.raises(ValueError, match="already mapped"):
        registry.register("tests/b", dataset_uuid)


class _DummyObjectStorage:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def object_exists(self, key: str, bucket=None) -> bool:
        return key in self.objects

    def upload_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        self.objects[key] = data

    def download_object(self, key: str, destination: str) -> None:
        from pathlib import Path

        Path(destination).write_bytes(self.objects[key])


def test_object_storage_registry_write_and_read_roundtrip() -> None:
    storage = _DummyObjectStorage()
    key = "_registry/path_to_uuid.json"
    dataset_uuid = str(uuid.uuid4())

    writer = DatasetPathRegistry(ObjectStorageJsonRegistryBackend(storage, key=key))
    writer.load()
    writer.register("tests/test_dataset_binary/test", dataset_uuid)
    writer.save()

    assert key in storage.objects

    reader = DatasetPathRegistry(ObjectStorageJsonRegistryBackend(storage, key=key))
    reader.load()
    assert reader.resolve_uuid("tests/test_dataset_binary/test") == dataset_uuid
