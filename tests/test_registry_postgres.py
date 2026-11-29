from __future__ import annotations

import json

from homelab.registry.postgres import PostgresRegistryBackend


class _FakePostgresClient:
    def __init__(self) -> None:
        self.rows: dict[str, tuple[str, dict]] = {}
        self.queries: list[str] = []

    def execute(self, query: str, params=None) -> None:
        self.queries.append(query)
        if query.strip().startswith("CREATE TABLE"):
            return
        if query.strip().startswith("INSERT INTO"):
            virtual_path, dataset_uuid, metadata_json = params
            if virtual_path not in self.rows:
                self.rows[virtual_path] = (dataset_uuid, json.loads(metadata_json))

    def fetchone(self, query: str, params=None):
        if "WHERE virtual_path = %s" in query:
            path = params[0]
            row = self.rows.get(path)
            if row:
                return (row[0],)
        return None

    def fetchall(self, query: str, params=None):
        return [
            (path, dataset_uuid, metadata)
            for path, (dataset_uuid, metadata) in self.rows.items()
        ]


def test_postgres_registry_get_or_create_uuid_is_stable() -> None:
    backend = PostgresRegistryBackend(client=_FakePostgresClient(), table="registry")

    first = backend.get_or_create_uuid("tests/a", metadata={"virtual_path": "tests/a"})
    second = backend.get_or_create_uuid("tests/a", metadata={"virtual_path": "tests/a"})

    assert first == second
    assert len(first) == 32


def test_postgres_registry_load_entries() -> None:
    backend = PostgresRegistryBackend(client=_FakePostgresClient(), table="registry")
    backend.save_entries([])

    dataset_uuid = backend.get_or_create_uuid("tests/a", metadata={"virtual_path": "tests/a"})
    entries = backend.load_entries()
    assert len(entries) == 1
    assert entries[0].virtual_path == "tests/a"
    assert entries[0].dataset_uuid == dataset_uuid


def test_postgres_registry_derives_table_from_connector_and_bucket() -> None:
    table = PostgresRegistryBackend.derive_table_name(
        connector="seaweedfs",
        bucket="homelab-dev",
    )
    assert table == "homelab_dataset_registry_seaweedfs_homelab_dev"


def test_postgres_registry_creates_table_schema_on_init() -> None:
    client = _FakePostgresClient()
    PostgresRegistryBackend(client=client, table="registry")
    create_sql = "\n".join(client.queries)
    assert "CREATE TABLE IF NOT EXISTS registry" in create_sql
    assert "virtual_path TEXT PRIMARY KEY" in create_sql
    assert "dataset_uuid TEXT UNIQUE NOT NULL" in create_sql
    assert "metadata JSONB NOT NULL" in create_sql
