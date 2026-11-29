from __future__ import annotations

import shutil
from pathlib import Path

from .base import DatasetFormat


class BinaryFormat(DatasetFormat):
    name = "binary"

    @staticmethod
    def resolve_mode(value: str | None) -> str:
        if value is not None and value.lower().strip() != "snapshot":
            raise ValueError(
                f"Ungültiger HOMELAB_DATASET_MODE für binary: '{value}'. Erlaubt: ['snapshot']"
            )
        return "snapshot"

    def read(self) -> None:
        raise RuntimeError(
            "binary-Datasets können nicht als Tabelle gelesen werden; nutze list_files()."
        )

    def list_files(self) -> list[str]:
        prefix = self.dataset.storage_prefix
        if (
            self.dataset.storage_mode in ("local-only", "local-hybrid")
            and self.dataset._data_base.exists()
        ):
            return [
                str(p.relative_to(self.dataset._data_base))
                for p in self.dataset._data_base.rglob("*")
                if p.is_file() and not p.name.startswith("_")
            ]

        files: list[str] = []
        for key in self.dataset.object_storage.list_objects(prefix):
            if key.endswith("/_metadata.json"):
                continue
            rel = key[len(prefix) + 1 :]
            files.append(rel)
        return files

    def upload_file(self, src: str | Path, dest: str) -> None:
        src = Path(src)
        key = f"{self.dataset.storage_prefix}/{dest}"

        if self.dataset.storage_mode == "external-only":
            self.dataset.object_storage.upload_bytes(
                key=key,
                data=src.read_bytes(),
                content_type="application/octet-stream",
            )
        else:
            dst = self.dataset._data_base / dest
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            # local-hybrid: zusätzlich transparent nach Remote spiegeln.
            if self.dataset.storage_mode == "local-hybrid" and self.dataset.object_storage:
                self.dataset.object_storage.upload_bytes(
                    key=key,
                    data=src.read_bytes(),
                    content_type="application/octet-stream",
                )

        self.dataset._sync_meta()

    def download_file(self, relpath: str, out: str | Path) -> None:
        out = Path(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        local = self.dataset._data_base / relpath

        if self.dataset.storage_mode != "external-only" and local.exists():
            shutil.copy2(local, out)
            print(f"[Dataset] ⬇️  Datei aus lokalem Cache geladen: {out}")
            return

        key = f"{self.dataset.storage_prefix}/{relpath}"
        self.dataset.object_storage.download_object(key, str(out))
        print(f"[Dataset] ⬇️  Datei aus BlobStorage geladen: {out}")

    def exists(self) -> bool:
        return bool(self.dataset.get_metadata())
