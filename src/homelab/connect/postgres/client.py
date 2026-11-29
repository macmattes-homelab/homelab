from __future__ import annotations

import io
import json
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any
from urllib.parse import unquote, urlparse

from homelab.connect.config.manager import get_env


def _parse_database_url(url: str) -> dict[str, Any]:
    """Parst `postgresql[+asyncpg]://user:pass@host:port/db` in Einzelteile."""
    cleaned = url.replace("postgresql+asyncpg://", "postgresql://", 1)
    if cleaned.startswith("postgres://"):
        cleaned = "postgresql://" + cleaned[len("postgres://") :]
    parsed = urlparse(cleaned)
    return {
        "host": parsed.hostname,
        "port": parsed.port,
        "database": (parsed.path or "").lstrip("/") or None,
        "username": unquote(parsed.username) if parsed.username else None,
        "password": unquote(parsed.password) if parsed.password else None,
    }


def resolve_postgres_config() -> dict[str, Any] | None:
    """Ermittelt die PG-Verbindungsdaten der bestehenden homelab-Postgres.

    Reihenfolge:
      1. diskrete `HOMELAB_POSTGRES_*`-Variablen
      2. Fallback über `HOMELAB_DATABASE_URL` (z. B. im Frontend gesetzt)

    Gibt `None` zurück, wenn keine vollständige Konfiguration vorliegt.
    """
    host = get_env("HOMELAB_POSTGRES_HOST")
    database = get_env("HOMELAB_POSTGRES_DATABASE")
    username = get_env("HOMELAB_POSTGRES_USERNAME")
    password = get_env("HOMELAB_POSTGRES_PASSWORD")
    port = get_env("HOMELAB_POSTGRES_PORT")
    sslmode = get_env("HOMELAB_POSTGRES_SSLMODE")

    if host and database and username:
        return {
            "host": host,
            "port": int(port or 5432),
            "database": database,
            "username": username,
            "password": password or "",
            "sslmode": sslmode or "prefer",
        }

    db_url = get_env("HOMELAB_DATABASE_URL")
    if db_url and "postgres" in db_url:
        cfg = _parse_database_url(db_url)
        if cfg.get("host") and cfg.get("database") and cfg.get("username"):
            cfg["port"] = cfg.get("port") or 5432
            cfg["password"] = cfg.get("password") or ""
            cfg["sslmode"] = sslmode or "prefer"
            return cfg
    return None


def postgres_available() -> bool:
    """True, wenn eine nutzbare homelab-Postgres konfiguriert ist."""
    try:
        return resolve_postgres_config() is not None
    except Exception:  # noqa: BLE001  # Konfigfehler dürfen die Verfügbarkeitsprüfung nicht sprengen
        return False


class PostgresClient:
    def __init__(
        self,
        host: str | None = None,
        port: int | None = None,
        database: str | None = None,
        username: str | None = None,
        password: str | None = None,
        sslmode: str | None = None,
    ) -> None:
        cfg = resolve_postgres_config() or {}
        self.host = host or cfg.get("host") or get_env("HOMELAB_POSTGRES_HOST")
        self.port = int(port or cfg.get("port") or get_env("HOMELAB_POSTGRES_PORT", "5432"))
        self.database = database or cfg.get("database") or get_env("HOMELAB_POSTGRES_DATABASE")
        self.username = username or cfg.get("username") or get_env("HOMELAB_POSTGRES_USERNAME")
        self.password = password or cfg.get("password") or get_env("HOMELAB_POSTGRES_PASSWORD", "homelab")
        self.sslmode = sslmode or cfg.get("sslmode") or get_env("HOMELAB_POSTGRES_SSLMODE", "prefer")

        missing = [
            name
            for name, value in (
                ("HOMELAB_POSTGRES_HOST", self.host),
                ("HOMELAB_POSTGRES_DATABASE", self.database),
                ("HOMELAB_POSTGRES_USERNAME", self.username),
                ("HOMELAB_POSTGRES_PASSWORD", self.password),
            )
            if not value
        ]
        if missing:
            raise OSError(
                "Postgres Konfiguration fehlt: "
                + ", ".join(missing)
                + ". Setze die ENV-Variablen oder hinterlege sie im Vault."
            )

    def _connect(self):
        try:
            import psycopg2  # optionale Dependency, ImportError wird mit Hinweis gemeldet
        except ImportError as exc:
            raise ImportError(
                "psycopg2 is required for Postgres backend. Install 'psycopg2-binary'."
            ) from exc

        return psycopg2.connect(
            host=self.host,
            port=self.port,
            dbname=self.database,
            user=self.username,
            password=self.password,
            sslmode=self.sslmode,
        )

    @contextmanager
    def cursor(self) -> Iterator[Any]:
        conn = self._connect()
        try:
            with conn, conn.cursor() as cur:
                yield cur
        finally:
            conn.close()

    @contextmanager
    def connection(self) -> Iterator[Any]:
        """Rohe Verbindung (z. B. für `pandas.read_sql`); wird immer geschlossen."""
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator[Any]:
        """Cursor innerhalb EINER Transaktion (Commit bei Erfolg, sonst Rollback)."""
        conn = self._connect()
        try:
            with conn, conn.cursor() as cur:
                yield cur
        finally:
            conn.close()

    def execute(self, query: str, params: Iterable[Any] | None = None) -> None:
        with self.cursor() as cur:
            cur.execute(query, tuple(params or ()))

    def fetchone(self, query: str, params: Iterable[Any] | None = None) -> tuple | None:
        with self.cursor() as cur:
            cur.execute(query, tuple(params or ()))
            return cur.fetchone()

    def fetchall(self, query: str, params: Iterable[Any] | None = None) -> list[tuple]:
        with self.cursor() as cur:
            cur.execute(query, tuple(params or ()))
            return list(cur.fetchall())

    def copy_from_csv(self, cursor: Any, sql: str, buffer: io.StringIO) -> None:
        """Bulk-Insert via `COPY … FROM STDIN` mit einem CSV-Puffer."""
        cursor.copy_expert(sql, buffer)

    def ping(self) -> bool:
        try:
            return self.fetchone("SELECT 1") is not None
        except Exception:  # noqa: BLE001  # jede Verbindungsstörung bedeutet "nicht erreichbar"
            return False

    @staticmethod
    def as_bool(value: str | None, default: bool = False) -> bool:
        if value is None:
            return default
        return value.strip().lower() in ("1", "true", "yes", "on")

    @staticmethod
    def quote_ident(name: str) -> str:
        return '"' + str(name).replace('"', '""') + '"'

    @staticmethod
    def dumps_json(value: dict) -> str:
        return json.dumps(value or {})
