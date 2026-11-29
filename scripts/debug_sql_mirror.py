#!/usr/bin/env python3
"""Diagnose-Skript für den SQL-Mirror / direkten SQL-Storage.

Zeigt Schritt für Schritt, WARUM ein Dataset nicht in Postgres geschrieben wird:
 1. Relevante ENV-Variablen (maskiert)
 2. Auflösung der PG-Konfiguration (ENV -> Vault)
 3. Verbindungstest (ping / version)
 4. Echter Mirror-Test-Write mit vollem Traceback

Aufruf (mit Vault-Umgebung, z. B. im Pipeline-/homelab-base-Container):
    python3 scripts/debug_sql_mirror.py

Optionale ENV:
    PGDEBUG_DATASET       (Default: pgdebug/sql_mirror_check)
    PGDEBUG_MODE          (Default: append)
"""

from __future__ import annotations

import os
import sys
import traceback

_ENV_KEYS = [
    "HOMELAB_POSTGRES_HOST",
    "HOMELAB_POSTGRES_PORT",
    "HOMELAB_POSTGRES_DATABASE",
    "HOMELAB_POSTGRES_USERNAME",
    "HOMELAB_POSTGRES_PASSWORD",
    "HOMELAB_DATABASE_URL",
    "HOMELAB_VAULT_ENDPOINT",
    "HOMELAB_VAULT_SECRET_PATH",
    "HOMELAB_VAULT_TOKEN",
    "VAULT_TOKEN",
    "HOMELAB_VAULT_ENABLED",
    "HOMELAB_SQL_MIRROR_ENABLED",
    "HOMELAB_SQL_MIRROR_PREFIX",
    "HOMELAB_SQL_STORAGE_PREFIX",
]


def _mask(value: str | None) -> str:
    if not value:
        return "<leer>"
    if len(value) <= 4:
        return "***"
    return value


def main() -> int:
    print("== 1. ENV ==")
    for key in _ENV_KEYS:
        raw = os.environ.get(key)
        shown = "***" if ("PASSWORD" in key or "TOKEN" in key) and raw else _mask(raw)
        print(f"  {key} = {shown}")

    print("\n== 2. Config-Auflösung (ENV -> Vault) ==")
    try:
        from homelab.connect.postgres.client import (
            postgres_available,
            resolve_postgres_config,
        )

        cfg = resolve_postgres_config()
        if cfg:
            masked = {
                k: ("***" if "password" in k else v) for k, v in cfg.items()
            }
            print(f"  resolve_postgres_config() = {masked}")
        else:
            print("  resolve_postgres_config() = None  <-- Ursache: keine (vollständige) Config")
        print(f"  postgres_available() = {postgres_available()}")
    except Exception:
        traceback.print_exc()
        return 1

    if not cfg:
        print(
            "\n>> Fehlt HOMELAB_POSTGRES_HOST/DATABASE/USERNAME (oder HOMELAB_DATABASE_URL).\n"
            ">> Im Vault (secret/data/homelab/dev) prüfen bzw. ENV setzen.\n"
            ">> Für den Vault-Fallback wird HOMELAB_VAULT_TOKEN (oder VAULT_TOKEN) benötigt."
        )
        return 2

    print("\n== 3. Verbindungstest ==")
    try:
        from homelab.connect.postgres.client import PostgresClient

        client = PostgresClient()
        print(f"  ping = {client.ping()}")
        row = client.fetchone("SELECT version()")
        print(f"  version = {row[0] if row else None}")
    except Exception:
        traceback.print_exc()
        print("\n>> Config ok, aber Verbindung schlägt fehl -> Host/Port/Netz/Credentials prüfen.")
        return 3

    print("\n== 4. Mirror-Test-Write ==")
    name = os.environ.get("PGDEBUG_DATASET", "pgdebug/sql_mirror_check")
    mode = os.environ.get("PGDEBUG_MODE", "append")
    try:
        import pandas as pd

        from homelab.dataset import Dataset

        ds = Dataset(name, fmt="delta")
        print(f"  Dataset: {name}  uuid={ds.dataset_uuid}  branch={ds.branch}")
        print(f"  supports_sql_mirror = {ds.supports_sql_mirror}")
        df = pd.DataFrame({"datum": ["2026-01-01"], "anzahl": [1], "gesamt_minuten": [60]})
        ds.write(df, mode=mode, mirror_sql=True)
        print(f"  ✅ Mirror-Write ok -> Tabelle: {ds.sql_table_name}")
        meta = ds.get_metadata().get("dataset", {}).get("sql_mirror", {})
        print(f"  Metadaten sql_mirror = {meta}")
    except Exception:
        traceback.print_exc()
        print(
            "\n>> Wenn oben 'SQL-Mirror wird für Format … nicht unterstützt' steht: "
            "homelab-Version ohne Mirror (Base-Image aktualisieren)."
        )
        return 4

    print("\nFertig – alles ok.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
