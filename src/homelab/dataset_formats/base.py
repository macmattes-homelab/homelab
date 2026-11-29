from __future__ import annotations

from typing import Any


class DatasetFormat:
    name: str = ""
    # Nur tabellarische Formate können als PostgreSQL-Tabelle gespiegelt werden.
    supports_sql_mirror: bool = False

    def __init__(self, dataset: Any) -> None:
        self.dataset = dataset

    @staticmethod
    def resolve_mode(value: str | None) -> str:
        return (value or "overwrite").lower().strip()

    def meta_defaults(self) -> dict[str, Any]:
        return {}

    def read(self) -> Any:
        raise RuntimeError(f"Unbekanntes Format: {self.dataset.format}")

    def write(self, *args: Any, **kwargs: Any) -> None:
        raise RuntimeError(
            f"write() wird für Format '{self.dataset.format}' nicht unterstützt"
        )

    def list_files(self) -> list[str]:
        raise RuntimeError("list_files() nur im binary-Format")

    def upload_file(self, src: str | Any, dest: str) -> None:
        raise RuntimeError("upload_file() nur im binary-Format")

    def download_file(self, relpath: str, out: str | Any) -> None:
        raise RuntimeError("download_file() nur im binary-Format")

    def exists(self) -> bool:
        return False

    def vacuum(self, retention_hours: int | None = 0) -> None:
        raise RuntimeError("vacuum() nur im delta-Format")
