# File: homelab/storage_backends/local.py

from abc import ABC
from functools import cached_property
from pathlib import Path

import pandas as pd

from homelab.env import get_env
from homelab.storage.config import use_blob_storage

from .base import Storage
from .blob import BlobStorage


class LocalStorage(Storage, ABC):
    """
    Lokales Storage-Backend mit optionalem Fallback auf BlobStorage.

    Merkmale:
      - Speichert Parquet-Dateien unter ~/.homelab-cache oder CUSTOM_PFAD
      - Liest bei Cache-Miss optional aus MinIO (BlobStorage)
      - Einfache Methoden: read_parquet, write_parquet, delete, list_objects

    Attributes:
        cache_dir (Path): Lokales Cache-Verzeichnis.
        fallback_storage (Optional[Storage]): BlobStorage-Instanz oder None.
    """

    def __init__(self) -> None:
        """
        Initialisiert das lokale Storage-Backend.

        Liest ENV:
          - HOMELAB_DATASET_CACHE_PATH: Pfad zum Cache (Default ~/.homelab-cache)

        Example:
            >>> import os
            >>> os.environ.pop('HOMELAB_DATASET_CACHE_PATH', None)
            >>> storage = LocalStorage()
            >>> storage.cache_dir.name == '.homelab-cache'
            True
        """
        custom_path = get_env("HOMELAB_DATASET_CACHE_PATH")
        if custom_path:
            self.cache_dir = Path(custom_path).expanduser()
        else:
            self.cache_dir = Path.home() / ".homelab-cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    @cached_property
    def fallback_storage(self) -> Storage | None:
        """
        Gibt optionales BlobStorage-Backend zurück, wenn aktiviert.

        Steuert:
          - HOMELAB_STORAGE_BACKEND=minio + gültige MinIO-Creds → BlobStorage verfügbar
          - sonst → deaktiviert

        Returns:
            Optional[Storage]: BlobStorage() oder None.

        Example:
            >>> from homelab.storage.config import use_blob_storage
            >>> storage = LocalStorage()
            >>> storage.fallback_storage is None
            True
        """
        if use_blob_storage():
            return BlobStorage()
        return None

    def _local_file_path(self, path: str, branch: str) -> Path:
        """
        Interne Hilfsmethode: Pfad zur lokalen Parquet-Datei.

        Args:
            path (str): Dataset-Pfad (z.B. "sales").
            branch (str): Branch-Name (z.B. "main").

        Returns:
            Path: Dateisystem-Pfad für 'data.parquet'.

        Example:
            >>> storage = LocalStorage()
            >>> p = storage._local_file_path("sales", "main")
            >>> p.name
            'data.parquet'
        """
        dirpath = self.cache_dir / path / branch
        dirpath.mkdir(parents=True, exist_ok=True)
        return dirpath / "data.parquet"

    def read_parquet(self, path: str, branch: str) -> pd.DataFrame:
        """
        Liest ein Pandas DataFrame aus dem lokalen Cache oder Fallback.

        Args:
            path (str): Dataset-Pfad (z.B. "sales").
            branch (str): Branch-Name.

        Returns:
            pd.DataFrame: Geladene Tabelle.

        Raises:
            FileNotFoundError: Wenn weder Cache noch BlobStorage Daten liefert.

        Example:
            >>> storage = LocalStorage()
            >>> df = storage.read_parquet("sales", "main")
            >>> isinstance(df, pd.DataFrame)
            True
        """
        local_file = self._local_file_path(path, branch)
        if local_file.exists():
            return pd.read_parquet(local_file)

        # Cache-Miss → Fallback
        if self.fallback_storage:
            df = self.fallback_storage.read_parquet(path, branch)
            df.to_parquet(local_file)
            return df

        raise FileNotFoundError(
            f"[LocalStorage] ❌ Dataset '{path}/{branch}' nicht im lokalen Cache – "
            f"und BlobStorage ist deaktiviert."
        )

    def write_parquet(
        self,
        path: str,
        df: pd.DataFrame,
        branch: str,
        mode: str = "overwrite"
    ) -> None:
        """
        Schreibt ein Pandas DataFrame als Parquet in den lokalen Cache.

        Args:
            path (str): Dataset-Pfad.
            df (pd.DataFrame): Zu schreibendes DataFrame.
            branch (str): Branch-Name.
            mode (str): Schreibmodus (wird aktuell ignoriert).

        Note:
            Der local-Backend überschreibt immer komplett.

        Example:
            >>> storage = LocalStorage()
            >>> storage.write_parquet("sales", pd.DataFrame({'a':[1]}), "dev")
        """
        local_file = self._local_file_path(path, branch)
        df.to_parquet(local_file)

    def delete(self, path: str, branch: str) -> None:
        """
        Löscht die lokale Parquet-Datei für den gegebenen Dataset-Branch.

        Args:
            path (str): Dataset-Pfad.
            branch (str): Branch-Name.

        Example:
            >>> storage = LocalStorage()
            >>> storage.delete("sales", "old-branch")
        """
        local_file = self._local_file_path(path, branch)
        if local_file.exists():
            local_file.unlink()

    def list_objects(self, prefix: str) -> list[str]:
        """
        Listet alle Parquet-Dateien im lokalen Cache unter dem Prefix auf.

        Args:
            prefix (str): Relativer Pfad im Cache (z.B. "sales/main").

        Returns:
            List[str]: Liste von Pfaden relativ zum Cache-Root.

        Example:
            >>> storage = LocalStorage()
            >>> keys = storage.list_objects("sales/main")
            >>> all(k.endswith(".parquet") for k in keys)
            True
        """
        base = self.cache_dir / prefix
        if not base.exists():
            return []
        return [str(p.relative_to(self.cache_dir)) for p in base.rglob("*.parquet")]
