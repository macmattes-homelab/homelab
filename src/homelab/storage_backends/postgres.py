# File: homelab/storage_backends/postgres.py

from __future__ import annotations

import pandas as pd

from .base import Storage


class PostgresStorage(Storage):
    """Direkter SQL-Storage: Datasets liegen ausschließlich in PostgreSQL.

    Dieses Backend ist ein *Marker* für die Storage-Auswahl
    (``HOMELAB_STORAGE_BACKEND=postgres``). Die eigentliche Datenhaltung
    übernimmt das Format ``sql`` (:class:`~homelab.dataset_formats.sql.SqlFormat`)
    über den gemeinsamen :class:`~homelab.sql_storage.table_store.PostgresTableStore`.

    Die Parquet-orientierten Basis-Methoden der ``Storage``-Schnittstelle werden
    deshalb nicht unterstützt.

    Ein ``bucket``-Override wird aus API-Kompatibilität akzeptiert, hat hier
    aber keine Wirkung: Datenbank/Schema kommen weiterhin aus der ENV
    (``HOMELAB_POSTGRES_DATABASE`` / ``HOMELAB_SQL_STORAGE_SCHEMA``).
    """

    def __init__(self, bucket: str | None = None) -> None:
        self.bucket: str | None = bucket

    def _unsupported(self) -> None:
        raise NotImplementedError(
            "Direkter SQL-Storage nutzt das Format 'sql' "
            "(Dataset(..., fmt='sql')) — Parquet-Operationen sind nicht verfügbar."
        )

    def read_parquet(self, path: str, branch: str) -> pd.DataFrame:
        self._unsupported()

    def write_parquet(
        self,
        path: str,
        df: pd.DataFrame,
        branch: str,
        mode: str = "overwrite",
        **kwargs,
    ) -> None:
        self._unsupported()

    def delete(self, path: str, branch: str) -> None:
        self._unsupported()
