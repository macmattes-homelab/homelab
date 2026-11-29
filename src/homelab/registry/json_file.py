from __future__ import annotations

import json
import tempfile
from pathlib import Path

from .base import RegistryBackend, RegistryEntry


class JsonRegistryBackend(RegistryBackend):
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def load_entries(self) -> list[RegistryEntry]:
        if not self.path.exists():
            return []

        data = json.loads(self.path.read_text(encoding="utf-8"))
        entries = data.get("entries", [])
        return [
            RegistryEntry(
                virtual_path=item["virtual_path"],
                dataset_uuid=item["dataset_uuid"],
                metadata=dict(item.get("metadata", {})),
            )
            for item in entries
        ]

    def save_entries(self, entries: list[RegistryEntry]) -> None:
        payload = {
            "version": 1,
            "entries": [
                {
                    "virtual_path": entry.virtual_path,
                    "dataset_uuid": entry.dataset_uuid,
                    "metadata": entry.metadata,
                }
                for entry in entries
            ],
        }

        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.path.with_suffix(f"{self.path.suffix}.tmp")
        tmp_path.write_text(
            json.dumps(payload, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        tmp_path.replace(self.path)


class ObjectStorageJsonRegistryBackend(RegistryBackend):
    def __init__(self, object_storage, key: str = "_registry/path_to_uuid.json") -> None:
        self.object_storage = object_storage
        self.key = key.strip("/")

    def load_entries(self) -> list[RegistryEntry]:
        if not self.object_storage.object_exists(self.key):
            return []

        with tempfile.NamedTemporaryFile(suffix=".json") as tmp:
            self.object_storage.download_object(self.key, tmp.name)
            data = json.loads(Path(tmp.name).read_text(encoding="utf-8"))

        entries = data.get("entries", [])
        return [
            RegistryEntry(
                virtual_path=item["virtual_path"],
                dataset_uuid=item["dataset_uuid"],
                metadata=dict(item.get("metadata", {})),
            )
            for item in entries
        ]

    def save_entries(self, entries: list[RegistryEntry]) -> None:
        payload = {
            "version": 1,
            "entries": [
                {
                    "virtual_path": entry.virtual_path,
                    "dataset_uuid": entry.dataset_uuid,
                    "metadata": entry.metadata,
                }
                for entry in entries
            ],
        }
        self.object_storage.upload_bytes(
            key=self.key,
            data=json.dumps(payload, indent=2, sort_keys=True).encode("utf-8"),
            content_type="application/json",
        )
