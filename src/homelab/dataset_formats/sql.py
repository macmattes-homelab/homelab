from __future__ import annotations

from typing import Any

import pandas as pd
import polars as pl

from homelab.env import get_env

from .base import DatasetFormat

_SQL_MODES = {"overwrite", "append"}


class SqlFormat(DatasetFormat):
    """Tabellarisches Dataset, das direkt in PostgreSQL liegt (kein S3).

    Nutzt denselben Tabellen-Kern wie der SQL-Mirror, aber mit einem eigenen
    Objekt-Präfix (``HOMELAB_SQL_STORAGE_PREFIX``, Default ``hm_store_``),
    damit sich direkter Storage und Mirror nie überschreiben.
    """

    name = "sql"
    supports_sql_mirror = False

    @staticmethod
    def resolve_mode(value: str | None) -> str:
        if value is None:
            return "overwrite"
        mode = value.lower().strip()
        if mode not in _SQL_MODES:
            raise ValueError(
                f"Ungültiger HOMELAB_DATASET_MODE für sql: '{value}'. "
                f"Erlaubt: {sorted(_SQL_MODES)}"
            )
        return mode

    def _store(self) -> Any:
        from homelab.sql_storage.table_store import PostgresTableStore

        return PostgresTableStore(
            prefix=get_env("HOMELAB_SQL_STORAGE_PREFIX", "hm_store_") or "hm_store_",
            schema=get_env("HOMELAB_SQL_STORAGE_SCHEMA", "public") or "public",
        )

    def read(self) -> pd.DataFrame | pl.DataFrame:
        return self._store().read(self.dataset.dataset_uuid, self.dataset.branch)

    def write(
        self,
        df: pd.DataFrame | pl.DataFrame,
        mode: str | None = None,
        merge_schema: bool = False,
        overwrite_schema: bool = False,
        replace_where: str | None = None,
        **kwargs: Any,
    ) -> None:
        write_mode = self.resolve_mode(mode or self.dataset.mode)
        self._store().write(
            df,
            dataset_uuid=self.dataset.dataset_uuid,
            branch=self.dataset.branch,
            mode=write_mode,
            merge_schema=merge_schema,
            overwrite_schema=overwrite_schema,
            replace_where=replace_where,
            name=self.dataset.name,
            source_repo=self.dataset.source_repo,
        )
        self.dataset._sync_meta()

    def exists(self) -> bool:
        try:
            return bool(self._store().exists(self.dataset.dataset_uuid, self.dataset.branch))
        except Exception:  # noqa: BLE001  # fehlende/ungueltige Tabelle = nicht vorhanden
            return False

    def drop(self) -> None:
        self._store().drop_dataset(self.dataset.dataset_uuid)
