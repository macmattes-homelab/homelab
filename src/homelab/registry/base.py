from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass(frozen=True)
class RegistryEntry:
    virtual_path: str
    dataset_uuid: str
    metadata: dict[str, str] = field(default_factory=dict)


class RegistryBackend(ABC):
    @abstractmethod
    def load_entries(self) -> list[RegistryEntry]:
        raise NotImplementedError

    @abstractmethod
    def save_entries(self, entries: list[RegistryEntry]) -> None:
        raise NotImplementedError


class DatasetPathRegistry:
    def __init__(self, backend: RegistryBackend) -> None:
        self.backend = backend
        self._path_to_entry: dict[str, RegistryEntry] = {}
        self._uuid_to_path: dict[str, str] = {}

    @staticmethod
    def _normalize_path(path: str) -> str:
        return path.strip().strip("/")

    def load(self) -> None:
        self._path_to_entry.clear()
        self._uuid_to_path.clear()

        for entry in self.backend.load_entries():
            path = self._normalize_path(entry.virtual_path)
            self._path_to_entry[path] = RegistryEntry(
                virtual_path=path,
                dataset_uuid=entry.dataset_uuid,
                metadata=dict(entry.metadata or {}),
            )
            self._uuid_to_path[entry.dataset_uuid] = path

    def save(self) -> None:
        entries = sorted(
            self._path_to_entry.values(),
            key=lambda item: item.virtual_path,
        )
        self.backend.save_entries(entries)

    def register(
        self,
        virtual_path: str,
        dataset_uuid: str,
        metadata: dict[str, str] | None = None,
    ) -> RegistryEntry:
        path = self._normalize_path(virtual_path)
        metadata = dict(metadata or {})

        existing_by_path = self._path_to_entry.get(path)
        if existing_by_path and existing_by_path.dataset_uuid != dataset_uuid:
            raise ValueError(
                f"Virtual path '{path}' already mapped to dataset UUID '{existing_by_path.dataset_uuid}'."
            )

        existing_by_uuid = self._uuid_to_path.get(dataset_uuid)
        if existing_by_uuid and existing_by_uuid != path:
            raise ValueError(
                f"Dataset UUID '{dataset_uuid}' already mapped to virtual path '{existing_by_uuid}'."
            )

        entry = RegistryEntry(
            virtual_path=path,
            dataset_uuid=dataset_uuid,
            metadata=metadata,
        )
        self._path_to_entry[path] = entry
        self._uuid_to_path[dataset_uuid] = path
        return entry

    def resolve_uuid(self, virtual_path: str) -> str | None:
        entry = self._path_to_entry.get(self._normalize_path(virtual_path))
        return entry.dataset_uuid if entry else None

    def resolve_path(self, dataset_uuid: str) -> str | None:
        return self._uuid_to_path.get(dataset_uuid)

    def get_entry(self, virtual_path: str) -> RegistryEntry | None:
        return self._path_to_entry.get(self._normalize_path(virtual_path))

