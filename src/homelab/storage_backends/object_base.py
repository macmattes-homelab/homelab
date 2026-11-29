from __future__ import annotations

from abc import ABC, abstractmethod


class ObjectStorage(ABC):
    @abstractmethod
    def list_objects(self, prefix: str) -> list[str]:
        ...

    @abstractmethod
    def upload_bytes(
        self,
        key: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> None:
        ...

    @abstractmethod
    def download_object(self, key: str, destination: str) -> None:
        ...

    @abstractmethod
    def object_exists(self, key: str, bucket: str | None = None) -> bool:
        ...

    @abstractmethod
    def delete(self, path: str, branch: str) -> None:
        ...
