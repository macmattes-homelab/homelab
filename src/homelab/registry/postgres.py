from __future__ import annotations

import json
import re
import uuid

from homelab.connect.config.manager import get_env
from homelab.connect.postgres.client import PostgresClient

from .base import RegistryBackend, RegistryEntry

try:
    import psycopg2

    _PG_INTEGRITY_ERRORS: tuple[type[Exception], ...] = (psycopg2.IntegrityError,)
except ImportError:
    _PG_INTEGRITY_ERRORS = ()


class PostgresRegistryBackend(RegistryBackend):
    def __init__(
        self,
        client: PostgresClient | None = None,
        table: str | None = None,
    ) -> None:
        self.client = client or PostgresClient()
        self.table = table or "homelab_dataset_registry"
        self._ensure_table()

    @classmethod
    def _normalize_ident_part(cls, value: str) -> str:
        normalized = re.sub(r"[^a-zA-Z0-9_]+", "_", (value or "").strip().lower())
        normalized = re.sub(r"_+", "_", normalized).strip("_")
        return normalized or "default"

    @classmethod
    def derive_table_name(
        cls,
        connector: str,
        bucket: str,
        base_name: str = "homelab_dataset_registry",
    ) -> str:
        left = cls._normalize_ident_part(connector)
        right = cls._normalize_ident_part(bucket)
        table = f"{base_name}_{left}_{right}"
        # PostgreSQL identifier limit is 63 bytes/chars
        return table[:63]

    @classmethod
    def from_context(
        cls,
        connector: str,
        bucket: str,
    ) -> PostgresRegistryBackend:
        table_override = get_env("HOMELAB_POSTGRES_REGISTRY_TABLE")
        table = table_override or cls.derive_table_name(connector=connector, bucket=bucket)
        return cls(
            client=PostgresClient(),
            table=table,
        )

    def _ensure_table(self) -> None:
        self.client.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {self.table} (
                virtual_path TEXT PRIMARY KEY,
                dataset_uuid TEXT UNIQUE NOT NULL,
                metadata JSONB NOT NULL DEFAULT '{{}}'::jsonb,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )

    def load_entries(self) -> list[RegistryEntry]:
        rows = self.client.fetchall(
            f"SELECT virtual_path, dataset_uuid, metadata FROM {self.table}"  # Werte parametrisiert; Tabellenname sanitized (derive_table_name)
        )
        entries: list[RegistryEntry] = []
        for virtual_path, dataset_uuid, metadata in rows:
            if isinstance(metadata, str):
                metadata = json.loads(metadata)
            entries.append(
                RegistryEntry(
                    virtual_path=virtual_path,
                    dataset_uuid=dataset_uuid,
                    metadata=dict(metadata or {}),
                )
            )
        return entries

    def save_entries(self, entries: list[RegistryEntry]) -> None:
        for entry in entries:
            self.client.execute(
                f"INSERT INTO {self.table} (virtual_path, dataset_uuid, metadata) "  # Werte parametrisiert; Tabellenname sanitized (derive_table_name)
                "VALUES (%s, %s, %s::jsonb) "
                "ON CONFLICT (virtual_path) DO UPDATE "
                "SET metadata = EXCLUDED.metadata, "
                "updated_at = NOW()",
                (
                    entry.virtual_path,
                    entry.dataset_uuid,
                    json.dumps(entry.metadata or {}),
                ),
            )

    def get_or_create_uuid(self, virtual_path: str, metadata: dict | None = None) -> str:
        path = virtual_path.strip().strip("/")
        existing = self.client.fetchone(
            f"SELECT dataset_uuid FROM {self.table} WHERE virtual_path = %s",  # Werte parametrisiert; Tabellenname sanitized
            (path,),
        )
        if existing:
            return existing[0]

        payload = json.dumps(metadata or {"virtual_path": path})
        for _ in range(5):
            candidate = uuid.uuid4().hex
            try:
                self.client.execute(
                    f"INSERT INTO {self.table} (virtual_path, dataset_uuid, metadata) "  # Werte parametrisiert; Tabellenname sanitized (derive_table_name)
                    "VALUES (%s, %s, %s::jsonb) "
                    "ON CONFLICT (virtual_path) DO NOTHING",
                    (path, candidate, payload),
                )
                row = self.client.fetchone(
                    f"SELECT dataset_uuid FROM {self.table} WHERE virtual_path = %s",  # Werte parametrisiert; Tabellenname sanitized
                    (path,),
                )
                if row:
                    return row[0]
            except _PG_INTEGRITY_ERRORS:
                continue
        raise RuntimeError(f"Could not allocate dataset_uuid for virtual path '{path}'")
