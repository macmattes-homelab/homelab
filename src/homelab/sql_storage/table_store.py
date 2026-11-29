"""Gemeinsamer Tabellen-Kern für SQL-Mirror und direkten SQL-Storage.

Beide Konzepte teilen sich diese Implementierung und unterscheiden sich nur im
Objekt-Präfix (und damit im Katalog-Namen):

  * SQL-Mirror       → Präfix ``hm_mirror_`` (katalog ``hm_mirror_metadata``)
  * Direkter Storage → Präfix ``hm_store_``  (katalog ``hm_store_metadata``)
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import re
from typing import Any

import pandas as pd
import polars as pl
import pyarrow as pa

from homelab.connect.postgres.client import PostgresClient, postgres_available

logger = logging.getLogger(__name__)

PG_IDENT_MAX = 63
VALID_MODES = {"overwrite", "append"}


def _quote_ident(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _normalize_ident_part(value: str) -> str:
    normalized = re.sub(r"[^a-zA-Z0-9_]+", "_", (value or "").strip().lower())
    normalized = re.sub(r"_+", "_", normalized).strip("_")
    return normalized or "x"


def arrow_type_to_pg(dtype: pa.DataType) -> str:
    """Mappt einen Arrow-Typ auf einen PostgreSQL-Spaltentyp."""
    if pa.types.is_boolean(dtype):
        return "boolean"
    if pa.types.is_int8(dtype) or pa.types.is_int16(dtype):
        return "smallint"
    if pa.types.is_int32(dtype):
        return "integer"
    if pa.types.is_int64(dtype):
        return "bigint"
    if pa.types.is_uint8(dtype) or pa.types.is_uint16(dtype) or pa.types.is_uint32(dtype):
        return "bigint"
    if pa.types.is_uint64(dtype):
        return "numeric(20,0)"
    if pa.types.is_float32(dtype):
        return "real"
    if pa.types.is_float64(dtype):
        return "double precision"
    if pa.types.is_decimal(dtype):
        return f"numeric({dtype.precision},{dtype.scale})"
    if pa.types.is_date(dtype):
        return "date"
    if pa.types.is_timestamp(dtype):
        return "timestamptz"
    if pa.types.is_time(dtype):
        return "time"
    if pa.types.is_binary(dtype) or pa.types.is_large_binary(dtype):
        return "bytea"
    if (
        pa.types.is_list(dtype)
        or pa.types.is_large_list(dtype)
        or pa.types.is_struct(dtype)
        or pa.types.is_map(dtype)
    ):
        return "jsonb"
    return "text"


def _is_nested(dtype: pa.DataType) -> bool:
    return bool(
        pa.types.is_list(dtype)
        or pa.types.is_large_list(dtype)
        or pa.types.is_struct(dtype)
        or pa.types.is_map(dtype)
    )


def _is_binary(dtype: pa.DataType) -> bool:
    return bool(pa.types.is_binary(dtype) or pa.types.is_large_binary(dtype))


# Von pandas eingeschleppte Index-Spalte (z. B. nach Filter/Dedup mit
# nicht-fortlaufendem Index). Gehört nie in die Zieltabelle.
_PANDAS_INDEX_COLUMN = "__index_level_0__"


def _drop_index_column(table: pa.Table) -> pa.Table:
    if _PANDAS_INDEX_COLUMN in table.column_names:
        return table.drop([_PANDAS_INDEX_COLUMN])
    return table


def _to_arrow(df: Any) -> pa.Table:
    if isinstance(df, pa.Table):
        return _drop_index_column(df)
    if isinstance(df, pl.DataFrame):
        return _drop_index_column(df.to_arrow())
    # preserve_index=False: der pandas-Index darf NICHT als Spalte landen,
    # sonst schlägt ein append an eine bestehende Tabelle fehl
    # ("column __index_level_0__ ... does not exist").
    return _drop_index_column(pa.Table.from_pandas(df, preserve_index=False))


def sql_store_available() -> bool:
    """True, wenn die homelab-Postgres konfiguriert ist (Fail-safe-Gate)."""
    try:
        return postgres_available()
    except Exception:  # noqa: BLE001  # Verfügbarkeitsprüfung darf nie werfen
        return False


class PostgresTableStore:
    """Spiegelt tabellarische Datasets als PostgreSQL-Tabellen."""

    def __init__(
        self,
        prefix: str = "hm_mirror_",
        client: PostgresClient | None = None,
        schema: str = "public",
    ) -> None:
        self.prefix = prefix
        self.schema = schema
        self.client = client or PostgresClient()
        # Präfix beibehalten (inkl. abschließendem "_"), nur unsichere Zeichen ersetzen
        safe_prefix = re.sub(r"[^a-zA-Z0-9_]+", "_", prefix or "")
        self.catalog_table = f"{safe_prefix}metadata"

    # ------------------------------------------------------------------
    # Identifier
    # ------------------------------------------------------------------
    @property
    def catalog_qualified(self) -> str:
        return f"{_quote_ident(self.schema)}.{_quote_ident(self.catalog_table)}"

    def _qualified(self, table_name: str) -> str:
        return f"{_quote_ident(self.schema)}.{_quote_ident(table_name)}"

    def table_name(self, dataset_uuid: str, branch: str) -> str:
        base = f"{self.prefix}{dataset_uuid}__{_normalize_ident_part(branch)}"
        if len(base) <= PG_IDENT_MAX:
            return base
        digest = hashlib.sha1(branch.encode("utf-8")).hexdigest()[:8]
        head = f"{self.prefix}{dataset_uuid}__"
        keep = max(PG_IDENT_MAX - len(head) - 9, 1)
        return f"{head}{_normalize_ident_part(branch)[:keep]}_{digest}"

    # ------------------------------------------------------------------
    # Katalog
    # ------------------------------------------------------------------
    def ensure_catalog(self) -> None:
        self.client.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {self.catalog_qualified} (
                dataset_uuid TEXT NOT NULL,
                branch       TEXT NOT NULL,
                schema_name  TEXT NOT NULL DEFAULT 'public',
                table_name   TEXT NOT NULL,
                columns      JSONB NOT NULL DEFAULT '{{}}'::jsonb,
                row_count    BIGINT,
                name         TEXT,
                source_repo  TEXT,
                created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                last_error   TEXT,
                PRIMARY KEY (dataset_uuid, branch)
            )
            """
        )
        # Bestehende Kataloge (vor Einfuehrung der Spalte) migrieren. Der
        # virtuelle Pfad wird im Katalog gehalten, damit das Frontend den
        # Dataset-Namen ohne externes Registry aufloesen kann.
        self.client.execute(
            f"ALTER TABLE {self.catalog_qualified} ADD COLUMN IF NOT EXISTS name TEXT"
        )
        # Herkunfts-Repo (org/repo) fuer die Projekt-Berechtigungen.
        self.client.execute(
            f"ALTER TABLE {self.catalog_qualified} ADD COLUMN IF NOT EXISTS source_repo TEXT"
        )

    def catalog_exists(self) -> bool:
        try:
            row = self.client.fetchone(
                "SELECT to_regclass(%s)", (f"{self.schema}.{self.catalog_table}",)
            )
            return bool(row and row[0])
        except Exception:  # noqa: BLE001  # fehlender Katalog ist kein Fehler
            return False

    def _upsert_catalog(
        self,
        cur: Any,
        dataset_uuid: str,
        branch: str,
        table_name: str,
        columns_json: str,
        row_count: int,
        error: str | None = None,
        name: str | None = None,
        source_repo: str | None = None,
    ) -> None:
        cur.execute(
            f"""
            INSERT INTO {self.catalog_qualified}
                (dataset_uuid, branch, schema_name, table_name, columns, row_count, last_error, name, source_repo)
            VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s)
            ON CONFLICT (dataset_uuid, branch) DO UPDATE SET
                schema_name = EXCLUDED.schema_name,
                table_name  = EXCLUDED.table_name,
                columns     = EXCLUDED.columns,
                row_count   = EXCLUDED.row_count,
                last_error  = EXCLUDED.last_error,
                name        = COALESCE(EXCLUDED.name, {self.catalog_qualified}.name),
                source_repo = COALESCE(EXCLUDED.source_repo, {self.catalog_qualified}.source_repo),
                updated_at  = NOW()
            """,
            (
                dataset_uuid,
                branch,
                self.schema,
                table_name,
                columns_json,
                row_count,
                error,
                name,
                source_repo,
            ),
        )

    def _catalog_has_column(self, column: str) -> bool:
        try:
            row = self.client.fetchone(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = %s AND table_name = %s AND column_name = %s",
                (self.schema, self.catalog_table, column),
            )
            return bool(row)
        except Exception:  # noqa: BLE001  # fehlende Spalte = kein Fehler
            return False

    def list_datasets(self) -> list[dict[str, Any]]:
        if not self.catalog_exists():
            return []
        # Aeltere Kataloge haben ggf. noch keine `name`/`source_repo`-Spalte.
        has_name = self._catalog_has_column("name")
        has_repo = self._catalog_has_column("source_repo")
        cols = ["dataset_uuid", "branch", "table_name", "row_count", "updated_at"]
        if has_name:
            cols.append("name")
        if has_repo:
            cols.append("source_repo")
        rows = self.client.fetchall(
            f"SELECT {', '.join(cols)} FROM {self.catalog_qualified} "
            f"ORDER BY dataset_uuid, branch"
        )
        result: list[dict[str, Any]] = []
        for row in rows:
            item = {
                "dataset_uuid": row[0],
                "branch": row[1],
                "table_name": row[2],
                "row_count": row[3],
                "updated_at": row[4].isoformat() if row[4] else None,
            }
            idx = 5
            if has_name:
                item["name"] = row[idx]
                idx += 1
            if has_repo:
                item["source_repo"] = row[idx]
            result.append(item)
        return result

    # ------------------------------------------------------------------
    # Tabelle
    # ------------------------------------------------------------------
    def _table_exists(self, cur: Any, table_name: str) -> bool:
        cur.execute("SELECT to_regclass(%s)", (f"{self.schema}.{table_name}",))
        row = cur.fetchone()
        return bool(row and row[0])

    def _create_table(self, cur: Any, table_name: str, arrow_schema: pa.Schema) -> None:
        columns = ", ".join(
            f"{_quote_ident(field.name)} {arrow_type_to_pg(field.type)}"
            for field in arrow_schema
        )
        cur.execute(f"CREATE TABLE {self._qualified(table_name)} ({columns})")

    def _existing_columns(self, cur: Any, table_name: str) -> set[str]:
        """Spaltennamen der bereits existierenden Tabelle."""
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = %s AND table_name = %s",
            (self.schema, table_name),
        )
        return {row[0] for row in cur.fetchall()}

    def _add_missing_columns(self, cur: Any, table_name: str, arrow_schema: pa.Schema) -> None:
        existing = self._existing_columns(cur, table_name)
        for field in arrow_schema:
            if field.name not in existing:
                cur.execute(
                    f"ALTER TABLE {self._qualified(table_name)} "
                    f"ADD COLUMN {_quote_ident(field.name)} {arrow_type_to_pg(field.type)}"
                )

    def _insert(self, cur: Any, table_name: str, table: pa.Table) -> None:
        columns = table.column_names
        df = table.to_pandas()
        for field in table.schema:
            if _is_nested(field.type):
                df[field.name] = df[field.name].map(
                    lambda value: None if value is None else json.dumps(value, default=str)
                )
            elif _is_binary(field.type):
                df[field.name] = df[field.name].map(
                    lambda value: None if value is None else "\\x" + bytes(value).hex()
                )
        buffer = io.StringIO()
        df.to_csv(buffer, index=False, header=False, na_rep="")
        buffer.seek(0)
        column_list = ", ".join(_quote_ident(col) for col in columns)
        sql = (
            f"COPY {self._qualified(table_name)} ({column_list}) "
            f"FROM STDIN WITH (FORMAT csv, NULL '')"
        )
        self.client.copy_from_csv(cur, sql, buffer)

    # ------------------------------------------------------------------
    # Schreiben / Lesen / Löschen
    # ------------------------------------------------------------------
    def write(
        self,
        df: Any,
        dataset_uuid: str,
        branch: str,
        mode: str = "overwrite",
        merge_schema: bool = False,
        overwrite_schema: bool = False,
        replace_where: str | None = None,
        name: str | None = None,
        source_repo: str | None = None,
    ) -> str:
        table = _to_arrow(df)
        if table.num_columns == 0:
            raise ValueError("SQL-Storage: DataFrame ohne Spalten kann nicht geschrieben werden.")

        resolved_mode = (mode or "overwrite").lower().strip()
        if resolved_mode not in VALID_MODES:
            resolved_mode = "overwrite"

        table_name = self.table_name(dataset_uuid, branch)
        self.ensure_catalog()
        with self.client.transaction() as cur:
            exists = self._table_exists(cur, table_name)
            if exists and overwrite_schema:
                cur.execute(f"DROP TABLE IF EXISTS {self._qualified(table_name)}")
                exists = False
            if not exists:
                self._create_table(cur, table_name, table.schema)
            else:
                if merge_schema:
                    self._add_missing_columns(cur, table_name, table.schema)
                # Nur Spalten schreiben, die es in der Zieltabelle gibt. So kann
                # ein Write nie an einer unerwarteten Zusatzspalte scheitern.
                existing = self._existing_columns(cur, table_name)
                keep = [name for name in table.column_names if name in existing]
                if not keep:
                    raise ValueError(
                        "SQL-Storage: keine gemeinsame Spalte mit Tabelle "
                        f"'{table_name}' ({sorted(existing)})."
                    )
                if len(keep) != table.num_columns:
                    dropped = sorted(set(table.column_names) - set(keep))
                    logger.warning(
                        "SQL-Storage: ignoriere Spalten %s (nicht in %s vorhanden)",
                        dropped,
                        table_name,
                    )
                    table = table.select(keep)

            if replace_where:
                cur.execute(
                    f"DELETE FROM {self._qualified(table_name)} WHERE {replace_where}"
                )
            elif resolved_mode == "overwrite":
                cur.execute(f"TRUNCATE TABLE {self._qualified(table_name)}")

            self._insert(cur, table_name, table)
            columns_json = json.dumps(
                {field.name: arrow_type_to_pg(field.type) for field in table.schema}
            )
            self._upsert_catalog(
                cur, dataset_uuid, branch, table_name, columns_json, table.num_rows,
                name=name, source_repo=source_repo,
            )
        return table_name

    def read(self, dataset_uuid: str, branch: str) -> pl.DataFrame:
        table_name = self.table_name(dataset_uuid, branch)
        with self.client.connection() as conn:
            df = pd.read_sql(f"SELECT * FROM {self._qualified(table_name)}", conn)
        return pl.from_pandas(df)

    def exists(self, dataset_uuid: str, branch: str) -> bool:
        try:
            row = self.client.fetchone(
                "SELECT to_regclass(%s)",
                (f"{self.schema}.{self.table_name(dataset_uuid, branch)}",),
            )
            return bool(row and row[0])
        except Exception:  # noqa: BLE001  # fehlende Tabelle = False
            return False

    def drop_branch(self, dataset_uuid: str, branch: str) -> None:
        table_name = self.table_name(dataset_uuid, branch)
        self.ensure_catalog()
        with self.client.transaction() as cur:
            cur.execute(f"DROP TABLE IF EXISTS {self._qualified(table_name)} CASCADE")
            cur.execute(
                f"DELETE FROM {self.catalog_qualified} WHERE dataset_uuid = %s AND branch = %s",
                (dataset_uuid, branch),
            )

    def drop_dataset(self, dataset_uuid: str) -> None:
        self.ensure_catalog()
        rows = self.client.fetchall(
            f"SELECT schema_name, table_name FROM {self.catalog_qualified} "
            f"WHERE dataset_uuid = %s",
            (dataset_uuid,),
        )
        with self.client.transaction() as cur:
            for schema_name, table_name in rows:
                cur.execute(
                    f"DROP TABLE IF EXISTS {_quote_ident(schema_name)}.{_quote_ident(table_name)} CASCADE"
                )
            cur.execute(
                f"DELETE FROM {self.catalog_qualified} WHERE dataset_uuid = %s",
                (dataset_uuid,),
            )
