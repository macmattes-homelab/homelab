# File: homelab/dataset.py

import getpass
import json
import logging
import os
import shutil
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import polars as pl

from homelab.dataset_formats import get_format_backend
from homelab.env import find_project_root, get_dataset_cache_path, get_env, get_env_bool
from homelab.registry import (
    DatasetPathRegistry,
    JsonRegistryBackend,
    ObjectStorageJsonRegistryBackend,
    PostgresRegistryBackend,
)
from homelab.sql_storage import PostgresTableStore, sql_store_available
from homelab.storage.factory import (
    get_object_storage,
    get_storage,
    is_sql_backend,
    object_storage_available,
    resolve_backend,
)
from homelab.util import get_branch

logger = logging.getLogger(__name__)

# Rang der Rollen; beim Merge von Berechtigungen gewinnt die höhere Rolle.
_ROLE_RANK = {"read": 1, "write": 2, "admin": 3}


def _max_role(a: str | None, b: str | None) -> str | None:
    if a is None:
        return b
    if b is None:
        return a
    return a if _ROLE_RANK.get(a, 0) >= _ROLE_RANK.get(b, 0) else b


def _split_project(project: str | None) -> tuple[str, str] | None:
    if not project or "/" not in project:
        return None
    org, repo = project.split("/", 1)
    if not org or not repo:
        return None
    return org, repo


def _project_exists(project: str | None) -> bool | None:
    """True/False, ob das Projekt-Repo existiert; None wenn nicht prüfbar."""
    parts = _split_project(project)
    if parts is None:
        return None
    try:
        from homelab.connect.gitea.client import GiteaClient

        client = GiteaClient.from_env()
        if not client.token:
            return None
        return client.repo_exists(*parts)
    except Exception as e:  # noqa: BLE001  # Existenzprüfung darf nie werfen
        logger.warning("Projekt-Existenzprüfung für %s fehlgeschlagen: %s", project, e)
        return None


def _project_permissions(project: str | None) -> dict[str, str]:
    """Effektive Nutzer->Rolle des Projekts (Kollaboratoren + Org-Teams)."""
    parts = _split_project(project)
    if parts is None:
        return {}
    try:
        from homelab.connect.gitea.client import GiteaClient

        client = GiteaClient.from_env()
        if not client.token:
            return {}
        return client.resolve_repo_permissions(*parts)
    except Exception as e:  # noqa: BLE001  # Rechte-Lookup darf den Write nicht sprengen
        logger.warning("Projekt-Berechtigungen für %s nicht ladbar: %s", project, e)
        return {}


def _merge_project_permissions(
    existing: dict[str, str] | None,
    project: str | None,
    owner: str | None,
) -> dict[str, str]:
    """Merged bestehende Dataset-Rechte mit den Projekt-Rechten (höher gewinnt).

    Der ``owner`` behält immer mindestens ``admin``.
    """
    perms: dict[str, str] = dict(existing or {})
    for user, role in _project_permissions(project).items():
        perms[user] = _max_role(perms.get(user), role)  # type: ignore[assignment]
    if owner:
        perms[str(owner)] = _max_role(perms.get(str(owner)), "admin")  # type: ignore[assignment]
    return perms


class Dataset:
    """
    Dataset-Abstraktion für Homelab:
      • delta   – Delta-Lake
      • binary  – File-Datasets
    """

    def __init__(
        self,
        dataset: str,
        branch: str | None = None,
        fmt: str | None = None,
        mode: str | None = None,
        backend: str | None = None,
        bucket: str | None = None,
    ) -> None:
        self.name: str = dataset.strip("/")
        self.branch: str = branch or get_branch()

        # Storage-Backend: expliziter Per-Dataset-Override schlägt ENV.
        self._backend_explicit: bool = backend is not None
        self.storage_backend: str = resolve_backend(backend)

        # Optionaler Per-Dataset-Bucket-Override (leer/whitespace → None/ENV).
        self.bucket: str | None = (bucket or "").strip() or None

        # Format auflösen: ein SQL-Backend (postgres) erzwingt das sql-Format.
        fmt_explicit = fmt is not None
        fmt_normalized = (fmt or "delta").lower().strip()
        if is_sql_backend(self.storage_backend):
            if fmt_explicit and fmt_normalized != "sql":
                raise ValueError(
                    f"Storage-Backend '{self.storage_backend}' nutzt das Format "
                    f"'sql' (direkter SQL-Storage). fmt='{fmt_normalized}' ist "
                    "damit nicht kombinierbar."
                )
            self.format = "sql"
        else:
            self.format = fmt_normalized

        mode_env = get_env("HOMELAB_STORAGE_MODE", "local-hybrid").lower().strip()
        if mode_env == "hybrid":
            mode_env = "local-hybrid"
        elif mode_env in ("external", "extern-only"):
            mode_env = "external-only"
        self.storage_mode = mode_env

        is_local_backend = self.storage_backend in (
            "local",
            "local-only",
            "file",
            "filesystem",
        )
        if is_sql_backend(self.storage_backend):
            # Direkter SQL-Storage: Daten liegen ausschließlich in der Postgres.
            self.storage_mode = "db-only"
        elif is_local_backend:
            self.storage_mode = "local-only"
        elif self.storage_mode in ("external-only", "local-hybrid"):
            if not object_storage_available(self.storage_backend, bucket=self.bucket):
                if self._backend_explicit:
                    raise ValueError(
                        f"Storage-Backend '{self.storage_backend}' ist nicht "
                        "konfiguriert oder nicht erreichbar (Credentials/"
                        "Aktivierung prüfen)."
                    )
                self.storage_mode = "local-only"
        elif self._backend_explicit:
            # Explizites Objekt-Backend trotz ENV 'local-only': Der Wunsch des
            # Aufrufers gewinnt → lokaler Cache + Objekt-Storage.
            if not object_storage_available(self.storage_backend, bucket=self.bucket):
                raise ValueError(
                    f"Storage-Backend '{self.storage_backend}' ist nicht "
                    "konfiguriert oder nicht erreichbar (Credentials/"
                    "Aktivierung prüfen)."
                )
            self.storage_mode = "local-hybrid"

        self.storage = get_storage(self.storage_backend, bucket=self.bucket)

        if self.storage_mode in ("external-only", "local-hybrid"):
            self.object_storage = get_object_storage(
                self.storage_backend, bucket=self.bucket
            )
        else:
            self.object_storage = None

        self.dataset_uuid: str = self._resolve_or_create_dataset_uuid(self.name)

        self._format_backend = get_format_backend(self.format)(self)
        raw_mode = mode if mode is not None else get_env("HOMELAB_DATASET_MODE")
        self._mode_configured: bool = raw_mode is not None
        self.mode: str = self._format_backend.resolve_mode(raw_mode)
        # Effektiver Modus des letzten Writes; None = in diesem Prozess noch nichts geschrieben.
        self.write_mode: str | None = None

        self._data_base: Path = get_dataset_cache_path(self.name, self.branch)
        self._meta_path: Path = self._data_base / "_metadata.json"
        self._dataset_meta_path: Path = self._data_base.parent / "_dataset.json"

        self._sync_meta()

    def __getattr__(self, name: str) -> Any:
        backend = object.__getattribute__(self, "_format_backend")
        if hasattr(backend, name):
            return getattr(backend, name)
        raise AttributeError(
            f"'{self.__class__.__name__}' object has no attribute '{name}'"
        )

    @property
    def format_backend(self) -> Any:
        """Gibt den aktiven Format-Backend-Handler (delta/binary) zurück."""
        return self._format_backend

    @property
    def storage_dataset_id(self) -> str:
        return self.dataset_uuid

    @property
    def storage_prefix(self) -> str:
        return f"{self.storage_dataset_id}/{self.branch}"

    def _registry_path(self) -> Path:
        configured_path = get_env("HOMELAB_DATASET_REGISTRY_PATH")
        if configured_path:
            return Path(configured_path).expanduser()
        return find_project_root() / ".cache" / "_registry" / "path_to_uuid.json"

    def _build_registry(self) -> DatasetPathRegistry:
        backend_choice = (get_env("HOMELAB_DATASET_REGISTRY_BACKEND", "auto") or "auto").lower().strip()

        if backend_choice == "postgres":
            connector, bucket = self._registry_postgres_context()
            backend = PostgresRegistryBackend.from_context(connector=connector, bucket=bucket)
            registry = DatasetPathRegistry(backend)
            registry.load()
            return registry

        if self.object_storage and self.storage_mode in ("external-only", "local-hybrid"):
            registry_key = get_env("HOMELAB_DATASET_REGISTRY_KEY", "_registry/path_to_uuid.json")
            backend = ObjectStorageJsonRegistryBackend(self.object_storage, key=registry_key)
        else:
            backend = JsonRegistryBackend(self._registry_path())

        registry = DatasetPathRegistry(backend)
        registry.load()
        return registry

    def _registry_postgres_context(self) -> tuple[str, str]:
        connector = (self.storage_backend or "local").lower().strip()

        if connector in ("minio", "s3", "blob", "seaweedfs"):
            bucket = (
                get_env("HOMELAB_S3_BUCKET")
                or get_env("HOMELAB_SEAWEEDFS_BUCKET")
                or get_env("HOMELAB_MINIO_BUCKET")
                or "default"
            )
        elif connector in ("seafile", "webdav"):
            bucket = get_env("HOMELAB_SEAFILE_ROOT_PATH", "default") or "default"
        else:
            bucket = "default"
        return connector, bucket

    def _resolve_or_create_dataset_uuid(self, virtual_path: str) -> str:
        registry = self._build_registry()
        if hasattr(registry.backend, "get_or_create_uuid"):
            return registry.backend.get_or_create_uuid(
                virtual_path=virtual_path,
                metadata={"virtual_path": virtual_path},
            )

        existing_uuid = registry.resolve_uuid(virtual_path)
        if existing_uuid:
            return existing_uuid

        dataset_uuid = uuid.uuid4().hex
        registry.register(
            virtual_path=virtual_path,
            dataset_uuid=dataset_uuid,
            metadata={"virtual_path": virtual_path},
        )
        registry.save()
        return dataset_uuid

    # ---------------------------------------------------------------------
    # Metadata
    # ---------------------------------------------------------------------
    def _read_meta(self) -> dict:
        """Liest die Metadaten-Datei (_metadata.json) und gibt sie als Dict zurück."""
        if not self._meta_path.exists() and self.storage_mode in (
            "local-hybrid",
            "external-only",
        ):
            key = f"{self.storage_prefix}/_metadata.json"
            if self.object_storage.object_exists(key):
                self._meta_path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    self.object_storage.download_object(key, str(self._meta_path))
                except Exception as e:  # noqa: BLE001  # Storage-Backend kann beliebige Fehler werfen, wird geloggt
                    logger.warning(
                        "Konnte _metadata.json nicht aus Object Storage laden (%s): %s",
                        key,
                        e,
                    )
                    return {}
        if self._meta_path.exists():
            try:
                return json.loads(self._meta_path.read_text(encoding="utf-8"))
            except Exception as e:  # noqa: BLE001  # defekte Metadaten-Datei, wird geloggt
                logger.warning(
                    "Konnte _metadata.json nicht lesen (%s): %s", self._meta_path, e
                )
                return {}
        return {}

    def _write_meta(self, data: dict) -> None:
        """Schreibt Metadaten als JSON-Datei."""
        self._meta_path.parent.mkdir(parents=True, exist_ok=True)
        self._meta_path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    def _detect_format_fallback(self) -> str:
        """Versucht das Dataset-Format aus der Struktur zu erkennen."""
        base = self._data_base
        if (base / "_delta_log").exists():
            return "delta"
        if any(base.glob("*.parquet")):
            return "parquet"
        if any(base.glob("*.json")):
            return "binary"
        return "unknown"

    def _sync_meta(self) -> None:
        """Synchronisiert und ergänzt Metadaten (uuid, format, mode etc.)."""
        now = datetime.now(UTC).isoformat()
        owner = getpass.getuser()
        # Dataset-weiten Owner (z. B. vom Frontend gesetzt) beibehalten, damit er
        # beim Anlegen neuer Branches nicht durch den OS-Benutzer ersetzt wird.
        _existing = self._read_dataset_metadata()
        if isinstance(_existing, dict) and _existing.get("owner"):
            owner = str(_existing["owner"])

        m = self._read_meta()
        if not isinstance(m, dict):
            m = {}

        ds = m.get("dataset", {})
        if not isinstance(ds, dict):
            ds = {}

        # UUID und Format nachpflegen
        ds["uuid"] = self.dataset_uuid
        ds["format"] = getattr(self, "format", ds.get("format", self._detect_format_fallback()))
        # Gewähltes Storage-Backend persistieren (für DAG-Icon + Absprung-Link).
        if getattr(self, "storage_backend", None):
            ds["storage_backend"] = self.storage_backend
        # Optionaler Per-Dataset-Bucket-Override persistieren (für UI-Anzeige).
        if getattr(self, "bucket", None):
            ds["bucket"] = self.bucket
        # Projekt-Bindung (source_repo) + Berechtigungen nur bei einem echten
        # Write pflegen. Rein lesende Konstruktionen lassen die persistierten
        # Werte unverändert (kein Gitea-Lookup, keine Bindungssetzung).
        if self.write_mode is not None:
            writer = self.source_repo
            bound = ds.get("source_repo") or None
            if writer:
                if not bound:
                    bound = writer
                elif bound != writer and _project_exists(bound) is False:
                    # Original-Projekt existiert nicht mehr -> Rebind erlaubt.
                    logger.info(
                        "Dataset %s: Projekt-Bindung %s -> %s übernommen "
                        "(vorheriges Projekt existiert nicht mehr).",
                        self.name, bound, writer,
                    )
                    bound = writer
                # bound != writer und Projekt existiert (oder unklar): Bindung
                # bleibt bestehen (harte Durchsetzung erfolgt in write()).
            if bound:
                ds["source_repo"] = bound
                ds["permissions"] = _merge_project_permissions(
                    ds.get("permissions"), bound, ds.get("owner") or owner
                )
        # Modus: der effektive Write-Modus gewinnt. Ein rein lesender Konstruktor
        # (ohne Write) darf einen bereits persistierten Modus nicht mit dem
        # ENV-Default ('overwrite') überschreiben.
        if self.write_mode is not None:
            ds["mode"] = self.write_mode
        elif self._mode_configured or not ds.get("mode"):
            ds["mode"] = self.mode
        ds["name"] = self.name
        ds["virtual_path"] = self.name
        ds.setdefault("owner", owner)
        ds.setdefault("created", now)
        ds["last_changed"] = now
        m["dataset"] = ds

        # Branch-Metadaten
        br = m.get("branch", {})
        if not isinstance(br, dict):
            br = {}
        br.setdefault("created", now)
        br["last_changed"] = now
        br["owner"] = owner
        m["branch"] = br

        # Defaults
        defaults = m.get("defaults", {})
        if not isinstance(defaults, dict):
            defaults = {}
        defaults.setdefault("vacuum_retention_hours", 0)
        for key, value in self._format_backend.meta_defaults().items():
            defaults.setdefault(key, value)
        m["defaults"] = defaults

        self._write_meta(m)
        if self.storage_mode in ("local-hybrid", "external-only"):
            key = f"{self.storage_prefix}/_metadata.json"
            data = json.dumps(m, indent=2, ensure_ascii=False).encode("utf-8")
            self.object_storage.upload_bytes(
                key=key,
                data=data,
                content_type="application/json",
            )
        self._persist_dataset_metadata(ds)

    def _read_dataset_metadata(self) -> dict[str, Any]:
        if self._dataset_meta_path.exists():
            try:
                return json.loads(self._dataset_meta_path.read_text(encoding="utf-8"))
            except Exception as e:  # noqa: BLE001  # defekte Metadaten-Datei, wird geloggt
                logger.warning(
                    "Konnte Dataset-Metadaten nicht lesen (%s): %s",
                    self._dataset_meta_path,
                    e,
                )
                return {}
        return {}

    def _persist_dataset_metadata(self, dataset_info: dict[str, Any]) -> None:
        # Bestehende dataset-weite Metadaten (z. B. origin/owner/description, die
        # das Frontend setzt) übernehmen. Sonst überschreibt das Anlegen eines
        # NEUEN Branches (dessen Branch-Metadaten leer sind) die dataset-weite
        # _dataset.json und origin/owner gehen verloren.
        existing = self._read_dataset_metadata()
        # In external-only kann die lokale _dataset.json fehlen/stale sein.
        # Die Remote-Version einlesen, damit top-level Keys (z. B. maintenance)
        # beim Schreiben nicht verloren gehen.
        if self.object_storage and self.storage_mode in ("external-only", "local-hybrid"):
            tmpdir = Path(tempfile.mkdtemp())
            try:
                dest = tmpdir / "_dataset.json"
                self.object_storage.download_object(
                    f"{self.storage_dataset_id}/_dataset.json", str(dest)
                )
                remote = json.loads(dest.read_text(encoding="utf-8"))
                if isinstance(remote, dict):
                    merged = dict(remote)
                    if isinstance(existing, dict):
                        merged.update(existing)
                    existing = merged
            except Exception:  # Datei fehlt/defekt: lokal weiter
                logger.debug("Remote-_dataset.json nicht lesbar", exc_info=True)
            finally:
                shutil.rmtree(tmpdir, ignore_errors=True)
        if isinstance(existing, dict):
            for key, value in existing.items():
                dataset_info.setdefault(key, value)
        self._dataset_meta_path.parent.mkdir(parents=True, exist_ok=True)
        dataset_info["virtual_path"] = self.name
        dataset_info["uuid"] = self.dataset_uuid
        dataset_info["last_synced_branch"] = self.branch
        dataset_info["last_synced"] = datetime.now(UTC).isoformat()

        self._dataset_meta_path.write_text(
            json.dumps(dataset_info, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

        if self.object_storage:
            key = f"{self.storage_dataset_id}/_dataset.json"
            self.object_storage.upload_bytes(
                key=key,
                data=json.dumps(dataset_info, indent=2, ensure_ascii=False).encode("utf-8"),
                content_type="application/json",
            )

    def get_metadata(self) -> dict[str, Any]:
        """Gibt aktuelle Metadaten als Dict zurück."""
        return self._read_meta()

    @property
    def owner(self) -> str | None:
        """Owner des aktuellen Branch aus den Metadaten (None wenn unbekannt)."""
        meta = self._read_meta()
        branch_meta = meta.get("branch")
        if not isinstance(branch_meta, dict):
            return None
        owner = branch_meta.get("owner")
        return str(owner) if owner else None

    @property
    def source_repo(self) -> str | None:
        """Herkunfts-Repo ``org/repo`` (aus CI-ENV), None außerhalb der Pipeline.

        Wird in ``_dataset.json`` und im SQL-Katalog persistiert, damit das
        Frontend die Projekt-Berechtigungen auf das Dataset anwenden kann.
        """
        raw = (
            os.environ.get("HOMELAB_SOURCE_REPO")
            or os.environ.get("GITHUB_REPOSITORY")
            or ""
        ).strip().strip("/")
        if "/" not in raw:
            return None
        return raw

    def list_files(self) -> list[str]:
        return self._format_backend.list_files()

    def upload_file(self, src: str | Path, dest: str) -> None:
        return self._format_backend.upload_file(src, dest)

    def download_file(self, relpath: str, out: str | Path) -> None:
        return self._format_backend.download_file(relpath, out)

    # ---------------------------------------------------------------------
    # SQL-Mirror / Direkter SQL-Storage
    # ---------------------------------------------------------------------
    @property
    def supports_sql_mirror(self) -> bool:
        """True, wenn das aktive Format als SQL-Tabelle gespiegelt werden kann."""
        return bool(getattr(self._format_backend, "supports_sql_mirror", False))

    @staticmethod
    def _mirror_prefix() -> str:
        return get_env("HOMELAB_SQL_MIRROR_PREFIX", "hm_mirror_") or "hm_mirror_"

    @staticmethod
    def _mirror_schema() -> str:
        return get_env("HOMELAB_SQL_MIRROR_SCHEMA", "public") or "public"

    def _mirror_store(self) -> PostgresTableStore:
        return PostgresTableStore(prefix=self._mirror_prefix(), schema=self._mirror_schema())

    def _storage_store(self) -> PostgresTableStore:
        return PostgresTableStore(
            prefix=get_env("HOMELAB_SQL_STORAGE_PREFIX", "hm_store_") or "hm_store_",
            schema=get_env("HOMELAB_SQL_STORAGE_SCHEMA", "public") or "public",
        )

    def resolve_mirror_sql(self, mirror_sql: bool | None) -> bool:
        """Auflösung, ob ein Write gespiegelt wird (per-Write > ENV > Default off)."""
        if mirror_sql is False:
            return False
        if not self.supports_sql_mirror:
            if mirror_sql is True:
                if self.format == "sql":
                    raise ValueError(
                        "Direkter SQL-Storage (Format 'sql') hat kein Mirror-Ziel: "
                        "die Daten liegen bereits in der Postgres."
                    )
                raise ValueError(
                    f"SQL-Mirror wird für Format '{self.format}' nicht unterstützt "
                    "(nur tabellarische Formate)."
                )
            return False
        want = (
            mirror_sql
            if mirror_sql is not None
            else get_env_bool("HOMELAB_SQL_MIRROR_ENABLED", False)
        )
        if not want:
            return False
        if not sql_store_available():
            logger.warning(
                "SQL-Mirror übersprungen (%s/%s): keine Postgres konfiguriert/erreichbar. "
                "Konfig vorhanden? HOMELAB_POSTGRES_HOST=%s HOMELAB_POSTGRES_DATABASE=%s "
                "HOMELAB_POSTGRES_USERNAME=%s HOMELAB_DATABASE_URL=%s HOMELAB_VAULT_TOKEN=%s",
                self.name,
                self.branch,
                bool(get_env("HOMELAB_POSTGRES_HOST")),
                bool(get_env("HOMELAB_POSTGRES_DATABASE")),
                bool(get_env("HOMELAB_POSTGRES_USERNAME")),
                bool(get_env("HOMELAB_DATABASE_URL")),
                bool(get_env("HOMELAB_VAULT_TOKEN") or get_env("VAULT_TOKEN")),
            )
            return False
        return True

    def _set_mirror_meta(
        self,
        *,
        enabled: bool,
        table: str | None,
        error: str | None = None,
        row_count: int | None = None,
    ) -> None:
        now = datetime.now(UTC).isoformat()
        meta = self._read_meta()
        ds = meta.get("dataset", {})
        if not isinstance(ds, dict):
            ds = {}
        block = ds.get("sql_mirror", {})
        if not isinstance(block, dict):
            block = {}
        block["enabled"] = enabled
        block["schema"] = self._mirror_schema()
        if table:
            block["table"] = table
        block["last_synced"] = now
        block["last_error"] = error
        if row_count is not None:
            block["row_count"] = row_count
        ds["sql_mirror"] = block
        meta["dataset"] = ds
        self._write_meta(meta)
        self._sync_meta()

    def _mirror_write(
        self,
        df: pd.DataFrame | pl.DataFrame,
        mode: str | None,
        merge_schema: bool = False,
        overwrite_schema: bool = False,
        replace_where: str | None = None,
    ) -> None:
        mirror_mode = "append" if mode in ("append", "incremental") else "overwrite"
        store = self._mirror_store()
        table = store.table_name(self.dataset_uuid, self.branch)
        try:
            store.write(
                df,
                dataset_uuid=self.dataset_uuid,
                branch=self.branch,
                mode=mirror_mode,
                merge_schema=merge_schema,
                overwrite_schema=overwrite_schema,
                replace_where=replace_where,
                name=self.name,
                source_repo=self.source_repo,
            )
            self._set_mirror_meta(enabled=True, table=table, error=None)
        except Exception as e:  # Mirror-Fehler darf den Write nicht sprengen
            # Voller Traceback, damit die Ursache (Config/Connect/SQL) sichtbar ist.
            logger.exception(
                "SQL-Mirror-Write fehlgeschlagen (%s/%s -> %s.%s)",
                self.name,
                self.branch,
                self._mirror_schema(),
                table,
            )
            self._set_mirror_meta(enabled=True, table=table, error=f"{type(e).__name__}: {e}")

    @property
    def sql_table_name(self) -> str | None:
        """Tabellenname des aktiven SQL-Ziels (Mirror bzw. direkter Storage)."""
        meta = self._read_meta()
        ds = meta.get("dataset", {})
        block = ds.get("sql_mirror") if isinstance(ds, dict) else None
        if isinstance(block, dict) and block.get("table"):
            return str(block["table"])
        if self.format == "sql":
            try:
                return self._storage_store().table_name(self.dataset_uuid, self.branch)
            except Exception:  # noqa: BLE001  # Anzeige darf nie werfen
                return None
        return None

    def drop_mirror_table(self, branch: str | None = None) -> None:
        if not self.supports_sql_mirror or not sql_store_available():
            return
        try:
            store = self._mirror_store()
            if branch:
                store.drop_branch(self.dataset_uuid, branch)
            else:
                store.drop_dataset(self.dataset_uuid)
        except Exception as e:  # noqa: BLE001  # Drop ist best-effort
            logger.warning("SQL-Mirror-Drop fehlgeschlagen (%s): %s", self.name, e)

    def drop_storage_table(self, branch: str | None = None) -> None:
        if self.format != "sql" or not sql_store_available():
            return
        try:
            store = self._storage_store()
            if branch:
                store.drop_branch(self.dataset_uuid, branch)
            else:
                store.drop_dataset(self.dataset_uuid)
        except Exception as e:  # noqa: BLE001  # Drop ist best-effort
            logger.warning("SQL-Storage-Drop fehlgeschlagen (%s): %s", self.name, e)

    def sync_sql(self) -> None:
        """Baut den SQL-Mirror aus dem aktuellen Delta-Stand neu auf."""
        if not self.supports_sql_mirror:
            raise ValueError(f"Format '{self.format}' unterstützt keinen SQL-Mirror.")
        if not sql_store_available():
            raise OSError("Keine Postgres konfiguriert/erreichbar.")
        df = self.read()
        if isinstance(df, pl.DataFrame):
            df = df.to_pandas()
        self._mirror_write(df, mode="overwrite")
        print(f"[Dataset] 🔄 SQL-Mirror neu aufgebaut: {self.sql_table_name}")

    # ---------------------------------------------------------------------
    # Read / Write
    # ---------------------------------------------------------------------
    def read(self) -> pd.DataFrame | pl.DataFrame:
        return self._format_backend.read()

    def _sync_pull(self) -> None:
        """Lädt Daten vom Object Storage in den lokalen Cache (für local-hybrid)."""
        if not self.object_storage:
            return

        prefix = self.storage_prefix
        remote_files = self.object_storage.list_objects(prefix)

        for rf in remote_files:
            # rf ist der volle Key (z.B. "dataset/branch/file.parquet")
            # Wir müssen den Prefix entfernen, um den lokalen Pfad zu bestimmen
            if not rf.startswith(prefix + "/") and rf != prefix:
                continue

            # Relativen Pfad berechnen
            if rf == prefix:
                # Exakter Match auf Ordner-Objekt (falls existent)
                continue

            # Prefix ist "dataset/branch"
            # rf ist "dataset/branch/file.txt"
            # rel_path sollte "file.txt" sein
            # len(prefix) + 1 für den Slash
            rel_path = rf[len(prefix):].lstrip("/")

            if not rel_path:
                continue

            local_path = self._data_base / rel_path
            if not local_path.exists():
                local_path.parent.mkdir(parents=True, exist_ok=True)
                self.object_storage.download_object(rf, str(local_path))

    # ---------------------------------------------------------------------
    # Write & Delete
    # ---------------------------------------------------------------------
    def _enforce_project_binding(self) -> None:
        """Verhindert Writes eines anderen Projekts auf ein gebundenes Dataset.

        Nur wenn das gebundene Original-Projekt nicht mehr existiert, darf ein
        anderes Projekt übernehmen (Rebind in ``_sync_meta``). Nicht prüfbar
        (kein Gitea-Zugang) ⇒ tolerieren, nicht abbrechen.
        """
        writer = self.source_repo
        if not writer:
            return
        meta = self._read_meta()
        ds = meta.get("dataset") if isinstance(meta, dict) else None
        bound = ds.get("source_repo") if isinstance(ds, dict) else None
        if not bound or bound == writer:
            return
        if _project_exists(bound) is True:
            raise RuntimeError(
                f"Dataset '{self.name}' ist an Projekt '{bound}' gebunden; "
                f"Schreiben durch '{writer}' ist nicht erlaubt (ein anderes "
                "Projekt darf erst übernehmen, wenn das Original gelöscht ist)."
            )
        # exists False (Rebind erlaubt) oder None (nicht prüfbar): fortsetzen.

    def write(
        self,
        df: pd.DataFrame | pl.DataFrame,
        mode: str | None = None,
        merge_schema: bool = False,
        overwrite_schema: bool = False,
        replace_where: str | None = None,
        mirror_sql: bool | None = None,
        **kwargs,
    ) -> None:
        # Harte Projekt-Bindung: niemals zulassen, dass ein anderes (noch
        # existierendes) Projekt in ein bereits gebundenes Dataset schreibt.
        self._enforce_project_binding()
        effective_mode = mode or self.mode
        # Effektiven Modus merken, damit _sync_meta ihn in _dataset.json schreibt.
        self.write_mode = effective_mode
        self._format_backend.write(
            df,
            mode=effective_mode,
            merge_schema=merge_schema,
            overwrite_schema=overwrite_schema,
            replace_where=replace_where,
            **kwargs,
        )
        if self.resolve_mirror_sql(mirror_sql):
            self._mirror_write(
                df,
                mode=effective_mode,
                merge_schema=merge_schema,
                overwrite_schema=overwrite_schema,
                replace_where=replace_where,
            )

    def delete(self) -> None:
        """Löscht das Dataset vollständig (inkl. SQL-Mirror/Storage-Tabellen)."""
        if self.storage_mode in ("local-only", "local-hybrid"):
            shutil.rmtree(self._data_base, ignore_errors=True)
        elif self.object_storage is not None:
            self.object_storage.delete(self.storage_dataset_id, self.branch)
        self.drop_mirror_table()
        self.drop_storage_table()

    def exists(self) -> bool:
        if hasattr(self._format_backend, "exists"):
            return self._format_backend.exists()
        return self._data_base.exists() or (
            self.object_storage
            and self.object_storage.object_exists(f"{self.storage_prefix}/")
        )

    def vacuum(self, retention_hours: int | None = 0) -> None:
        return self._format_backend.vacuum(retention_hours=retention_hours)
