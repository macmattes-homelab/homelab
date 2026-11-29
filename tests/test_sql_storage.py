from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

import pandas as pd
import pyarrow as pa
import pytest

from homelab.dataset import Dataset
from homelab.dataset_formats import BinaryFormat, DeltaFormat, SqlFormat
from homelab.sql_storage.table_store import PostgresTableStore, arrow_type_to_pg


class _FakeCursor:
    def __init__(self, client: _FakeClient) -> None:
        self.client = client

    def execute(self, query: str, params=None) -> None:
        self.client.executed.append((query, params))

    def fetchone(self):
        return None

    def fetchall(self):
        return list(self.client.catalog_rows)


class _FakeClient:
    def __init__(self, catalog_rows=None) -> None:
        self.executed: list[tuple[str, object]] = []
        self.copied: list[tuple[str, str]] = []
        self.catalog_rows = catalog_rows or []

    def execute(self, query: str, params=None) -> None:
        self.executed.append((query, params))

    def fetchall(self, query: str, params=None):
        return list(self.catalog_rows)

    def fetchone(self, query: str, params=None):
        return None

    @contextmanager
    def transaction(self):
        yield _FakeCursor(self)

    def copy_from_csv(self, cursor, sql: str, buffer) -> None:
        self.copied.append((sql, buffer.getvalue()))


def test_arrow_type_to_pg_mapping() -> None:
    assert arrow_type_to_pg(pa.int64()) == "bigint"
    assert arrow_type_to_pg(pa.int32()) == "integer"
    assert arrow_type_to_pg(pa.float64()) == "double precision"
    assert arrow_type_to_pg(pa.bool_()) == "boolean"
    assert arrow_type_to_pg(pa.string()) == "text"
    assert arrow_type_to_pg(pa.timestamp("ns")) == "timestamptz"
    assert arrow_type_to_pg(pa.date32()) == "date"
    assert arrow_type_to_pg(pa.list_(pa.int64())) == "jsonb"


def test_capability_flags() -> None:
    assert DeltaFormat.supports_sql_mirror is True
    assert BinaryFormat.supports_sql_mirror is False
    assert SqlFormat.supports_sql_mirror is False


def test_prefixes_are_isolated() -> None:
    mirror = PostgresTableStore(prefix="hm_mirror_", client=_FakeClient())
    storage = PostgresTableStore(prefix="hm_store_", client=_FakeClient())

    assert mirror.catalog_table == "hm_mirror_metadata"
    assert storage.catalog_table == "hm_store_metadata"
    assert mirror.table_name("uuid123", "main") == "hm_mirror_uuid123__main"
    assert storage.table_name("uuid123", "main") == "hm_store_uuid123__main"


def test_table_name_is_truncated_to_pg_limit() -> None:
    store = PostgresTableStore(prefix="hm_mirror_", client=_FakeClient())
    name = store.table_name("a" * 32, "b" * 60)
    assert len(name) <= 63
    assert name.startswith("hm_mirror_")


def test_write_creates_table_and_copies_data() -> None:
    client = _FakeClient()
    store = PostgresTableStore(prefix="hm_mirror_", client=client)
    df = pd.DataFrame({"a": [1, 2], "b": ["x", "y"]})

    name = store.write(df, "abcd", "main", mode="overwrite")

    assert name == "hm_mirror_abcd__main"
    joined = "\n".join(query for query, _ in client.executed)
    assert "CREATE TABLE" in joined
    assert "TRUNCATE TABLE" in joined
    assert "hm_mirror_abcd__main" in joined
    assert any("COPY" in sql for sql, _ in client.copied)
    # Katalog-Metadaten-Tabelle wird ebenfalls angelegt
    assert "hm_mirror_metadata" in joined


def test_write_stores_name_in_catalog() -> None:
    """Der virtuelle Pfad wird im Katalog persistiert (Auflösung im Frontend)."""
    client = _FakeClient()
    store = PostgresTableStore(prefix="hm_store_", client=client)
    df = pd.DataFrame({"a": [1]})

    store.write(df, "abcd", "main", name="delta-test/sql_only")

    upserts = [
        params for query, params in client.executed
        if "INSERT INTO" in query and "hm_store_metadata" in query
    ]
    assert upserts
    assert upserts[-1][-2] == "delta-test/sql_only"


def test_write_stores_source_repo_in_catalog() -> None:
    """Herkunfts-Repo (org/repo) wird im Katalog persistiert (Berechtigungen)."""
    client = _FakeClient()
    store = PostgresTableStore(prefix="hm_store_", client=client)
    df = pd.DataFrame({"a": [1]})

    store.write(
        df, "abcd", "main", name="x", source_repo="HomeLab-analysis/delta-test"
    )

    upserts = [
        params for query, params in client.executed
        if "INSERT INTO" in query and "hm_store_metadata" in query
    ]
    assert upserts[-1][-1] == "HomeLab-analysis/delta-test"


def test_ensure_catalog_migrates_columns() -> None:
    client = _FakeClient()
    store = PostgresTableStore(prefix="hm_store_", client=client)

    store.ensure_catalog()

    joined = "\n".join(query for query, _ in client.executed)
    assert "ADD COLUMN IF NOT EXISTS name" in joined
    assert "ADD COLUMN IF NOT EXISTS source_repo" in joined


def test_list_datasets_includes_name_and_repo(monkeypatch) -> None:
    client = _FakeClient(
        catalog_rows=[
            ("u1", "main", "hm_store_u1__main", 3, None,
             "delta-test/sql_only", "HomeLab-analysis/delta-test")
        ]
    )
    store = PostgresTableStore(prefix="hm_store_", client=client)
    monkeypatch.setattr(store, "catalog_exists", lambda: True)
    monkeypatch.setattr(store, "_catalog_has_column", lambda column: True)

    rows = store.list_datasets()

    assert rows[0]["name"] == "delta-test/sql_only"
    assert rows[0]["source_repo"] == "HomeLab-analysis/delta-test"


def test_drop_dataset_drops_catalog_tables() -> None:
    client = _FakeClient(catalog_rows=[("public", "hm_mirror_x__main")])
    store = PostgresTableStore(prefix="hm_mirror_", client=client)

    store.drop_dataset("x")

    joined = "\n".join(query for query, _ in client.executed)
    assert "DROP TABLE IF EXISTS" in joined
    assert "DELETE FROM" in joined


def test_resolve_mirror_sql_rejects_non_capable_format() -> None:
    ds = Dataset.__new__(Dataset)
    ds._format_backend = SimpleNamespace(supports_sql_mirror=False)
    ds.format = "binary"
    ds.name = "x"
    ds.branch = "main"

    with pytest.raises(ValueError):
        ds.resolve_mirror_sql(True)
    assert ds.resolve_mirror_sql(None) is False


def test_resolve_mirror_sql_failsafe_without_db(monkeypatch) -> None:
    import homelab.dataset as dataset_module

    ds = Dataset.__new__(Dataset)
    ds._format_backend = SimpleNamespace(supports_sql_mirror=True)
    ds.format = "delta"
    ds.name = "x"
    ds.branch = "main"

    monkeypatch.setattr(dataset_module, "sql_store_available", lambda: False)
    assert ds.resolve_mirror_sql(True) is False

    monkeypatch.setattr(dataset_module, "sql_store_available", lambda: True)
    assert ds.resolve_mirror_sql(True) is True
    assert ds.resolve_mirror_sql(False) is False


def test_to_arrow_drops_pandas_index_column() -> None:
    """Ein nicht-fortlaufender pandas-Index darf nicht als Spalte landen."""
    from homelab.sql_storage.table_store import _to_arrow

    df = pd.DataFrame({"a": [1, 2]})
    df.index = [10, 11]

    table = _to_arrow(df)

    assert table.column_names == ["a"]


def test_append_ignores_columns_missing_in_target_table(monkeypatch) -> None:
    """append schreibt nur Spalten, die in der Zieltabelle existieren."""
    client = _FakeClient()
    store = PostgresTableStore(prefix="hm_mirror_", client=client)
    df = pd.DataFrame({"a": [1, 2], "extra": [3, 4]})
    df.index = [10, 11]

    monkeypatch.setattr(store, "_table_exists", lambda cur, name: True)
    monkeypatch.setattr(store, "_existing_columns", lambda cur, name: {"a"})

    store.write(df, "abcd", "main", mode="append")

    sql, csv = client.copied[-1]
    assert '("a")' in sql
    assert "extra" not in sql
    assert "__index_level_0__" not in sql
    assert csv.splitlines() == ["1", "2"]


def test_append_without_common_columns_raises(monkeypatch) -> None:
    client = _FakeClient()
    store = PostgresTableStore(prefix="hm_mirror_", client=client)

    monkeypatch.setattr(store, "_table_exists", lambda cur, name: True)
    monkeypatch.setattr(store, "_existing_columns", lambda cur, name: {"other"})

    with pytest.raises(ValueError):
        store.write(pd.DataFrame({"a": [1]}), "abcd", "main", mode="append")
