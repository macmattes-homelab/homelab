from __future__ import annotations

import inspect
import json
import logging
import re
import shutil
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import pandas as pd
import polars as pl
import pyarrow as pa
import pyarrow.parquet as pq
from deltalake import DeltaTable, write_deltalake
from deltalake.exceptions import TableNotFoundError

from homelab.env import get_env

from .base import DatasetFormat

logger = logging.getLogger(__name__)

_DELTA_MODES = {"overwrite", "append", "incremental"}
_DELTA_WRITE_MODES = {"overwrite", "append"}


def _resolve_delta_write_mode(value: str | None) -> str:
    if value is None:
        return "overwrite"
    mode = value.lower().strip()
    if mode in _DELTA_WRITE_MODES:
        return mode
    return "overwrite"


def _validate_delta_write_mode(value: str) -> str:
    mode = value.lower().strip()
    if mode not in _DELTA_WRITE_MODES:
        raise ValueError(
            f"Ungültiger write-mode für delta: '{value}'. "
            f"Erlaubt: {sorted(_DELTA_WRITE_MODES)}"
        )
    return mode


# Von der installierten ``write_deltalake``-Version unterstützte Parameter.
# Damit werden Homelab-Kwargs auf die tatsächliche deltalake-API gemappt und
# niemals unbekannte kwargs durchgereicht (z. B. ``merge_schema`` kennt
# deltalake 0.17 nicht – dort heißt es ``schema_mode="merge"``).
_WRITE_DELTA_LAKE_PARAMS = set(inspect.signature(write_deltalake).parameters)


def _build_write_options(
    write_mode: str,
    *,
    merge_schema: bool = False,
    overwrite_schema: bool = False,
    replace_where: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Mappt Homelab-Write-Optionen auf die deltalake-``write_deltalake``-API.

    - ``merge_schema`` / ``overwrite_schema`` → ``schema_mode`` ("merge"|
      "overwrite"); bei älteren deltalake-Versionen ohne ``schema_mode`` fällt
      es auf das boolesche ``overwrite_schema`` zurück.
    - ``replace_where`` → ``predicate`` (Fallback ``replace_where``).
    - Sonstige ``extra``-Kwargs werden nur durchgereicht, wenn die installierte
      deltalake-Version sie tatsächlich kennt.
    """
    opts: dict[str, Any] = {"mode": write_mode}

    if merge_schema or overwrite_schema:
        schema_mode = "merge" if merge_schema else "overwrite"
        if "schema_mode" in _WRITE_DELTA_LAKE_PARAMS:
            opts["schema_mode"] = schema_mode
            # deltalake 0.17 unterstützt schema_mode="merge" nur mit Rust-Engine
            # (die pyarrow-Engine wirft sonst ValueError).
            if schema_mode == "merge" and "engine" in _WRITE_DELTA_LAKE_PARAMS:
                opts["engine"] = "rust"
        elif "overwrite_schema" in _WRITE_DELTA_LAKE_PARAMS and overwrite_schema:
            # Sehr alte deltalake-Versionen kennen nur boolesches overwrite_schema
            # (kein merge) – merge wird dann bewusst ignoriert.
            opts["overwrite_schema"] = True

    if replace_where:
        if "predicate" in _WRITE_DELTA_LAKE_PARAMS:
            opts["predicate"] = replace_where
        elif "replace_where" in _WRITE_DELTA_LAKE_PARAMS:
            opts["replace_where"] = replace_where

    for key, value in (extra or {}).items():
        if key in _WRITE_DELTA_LAKE_PARAMS:
            opts[key] = value

    return opts


class DeltaFormat(DatasetFormat):
    name = "delta"
    supports_sql_mirror = True

    @staticmethod
    def resolve_mode(value: str | None) -> str:
        if value is None:
            return "overwrite"
        mode = value.lower().strip()
        if mode not in _DELTA_MODES:
            raise ValueError(
                f"Ungültiger HOMELAB_DATASET_MODE für delta: '{value}'. "
                f"Erlaubt: {sorted(_DELTA_MODES)}"
            )
        return mode

    def meta_defaults(self) -> dict[str, Any]:
        raw_mode = get_env("HOMELAB_DATASET_MODE", self.dataset.mode)
        return {"delta_write_mode": _resolve_delta_write_mode(raw_mode)}

    def _read_delta(self, uri: Path) -> pl.DataFrame:
        try:
            tbl = DeltaTable(str(uri))
            return pl.from_arrow(tbl.to_pyarrow_table())
        except TableNotFoundError:
            raise FileNotFoundError(f"Kein Delta-Log unter {uri}") from None

    def _download_delta(self, dest: Path) -> None:
        prefix = f"{self.dataset.storage_prefix}/"
        for key in self.dataset.object_storage.list_objects(prefix.rstrip("/")):
            if key.startswith(prefix):
                rel = key[len(prefix) :]
                out = dest / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                self.dataset.object_storage.download_object(key, str(out))

    def _upload_delta(self, source: Path) -> None:
        prefix = self.dataset.storage_prefix
        for f in source.rglob("*"):
            if not f.is_file() or f.name == "_metadata.json":
                continue
            rel = f.relative_to(source)
            key = f"{prefix}/{rel.as_posix()}"
            ct = (
                "application/json"
                if f.suffix == ".json"
                else "application/octet-stream"
            )
            self.dataset.object_storage.upload_bytes(
                key=key, data=f.read_bytes(), content_type=ct
            )

    def _read_last_delta_batch(self, uri: Path) -> pl.DataFrame:
        """Liest nur den letzten Append-Batch (Dateien des letzten Delta-Commits)."""
        tbl = DeltaTable(str(uri))
        latest = tbl.version()
        # Die Add-Aktionen des letzten Commits stehen im Log-JSON. Bewusst NICHT
        # über ``get_add_actions()``: das liefert die Add-Aktionen aller *aktiven*
        # Dateien, nicht nur die des letzten Commits.
        log_file = uri / "_delta_log" / f"{latest:020d}.json"
        added: list[str] = []
        if log_file.exists():
            for line in log_file.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                add = entry.get("add")
                if isinstance(add, dict) and add.get("path"):
                    added.append(unquote(str(add["path"])))
        if not added:
            # z. B. reiner Metadaten-Commit -> kompletter Bestand
            return pl.from_arrow(tbl.to_pyarrow_table())
        tables = [pq.read_table(str(uri / path.lstrip("/"))) for path in added]
        return pl.from_arrow(pa.concat_tables(tables))

    def read(self) -> pd.DataFrame | pl.DataFrame:
        if self.dataset.mode == "incremental":
            print(f"[Dataset] 📈 Lese inkrementelle Daten ({self.dataset.name}) …")
            if self.dataset.storage_mode == "external-only":
                # Im external-only-Modus liegt lokal kein Delta-Log; für den
                # inkrementellen Read erst herunterladen (wie beim Voll-Read).
                tmp = Path(tempfile.mkdtemp())
                try:
                    self._download_delta(tmp)
                    return self._read_last_delta_batch(tmp)
                finally:
                    shutil.rmtree(tmp)
            return self._read_last_delta_batch(self.dataset._data_base)

        if self.dataset.storage_mode == "external-only":
            tmp = Path(tempfile.mkdtemp())
            self._download_delta(tmp)
            df = self._read_delta(tmp)
            shutil.rmtree(tmp)
            return df

        try:
            return self._read_delta(self.dataset._data_base)
        except FileNotFoundError:
            if self.dataset.storage_mode == "local-hybrid":
                self.dataset._data_base.mkdir(parents=True, exist_ok=True)
                self._download_delta(self.dataset._data_base)
                return self._read_delta(self.dataset._data_base)
            raise

    def write(
        self,
        df: pd.DataFrame | pl.DataFrame,
        mode: str | None = None,
        merge_schema: bool = False,
        overwrite_schema: bool = False,
        replace_where: str | None = None,
        maintenance: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        defaults = self.dataset.get_metadata().get("defaults", {})
        write_mode = mode or defaults.get("delta_write_mode", "overwrite")
        write_mode = _validate_delta_write_mode(write_mode)
        arr = df.to_arrow() if isinstance(df, pl.DataFrame) else pa.Table.from_pandas(df)

        opts = _build_write_options(
            write_mode,
            merge_schema=merge_schema,
            overwrite_schema=overwrite_schema,
            replace_where=replace_where,
            extra=kwargs,
        )

        if self.dataset.storage_mode == "external-only":
            tmp = Path(tempfile.mkdtemp())
            # Bestehende Tabelle zuerst lokal laden: sonst startet jeder Write in
            # einem leeren Temp-Verzeichnis und ueberschreibt die Remote-Version 0
            # (mode="append" wuerde wie "overwrite" wirken und Daten verlieren).
            self._download_delta(tmp)
            write_deltalake(str(tmp), arr, **opts)
            self._upload_delta(tmp)
            shutil.rmtree(tmp)
        else:
            dst = self.dataset._data_base
            dst.mkdir(parents=True, exist_ok=True)
            write_deltalake(str(dst), arr, **opts)
            # local-hybrid: den lokalen Write transparent nach Remote spiegeln.
            # Sonst landen nur die Metadaten (_metadata.json/_dataset.json) im
            # Object Storage und das Dataset erscheint dort ohne Daten.
            if self.dataset.storage_mode == "local-hybrid" and self.dataset.object_storage:
                self._upload_delta(dst)

        self.dataset._sync_meta()
        self._auto_maintain(maintenance)

    # ── Automatische Wartung nach dem Write ─────────────────────────────
    def _maintenance_config(self, override: dict[str, Any] | None) -> dict[str, Any]:
        config: dict[str, Any] = {
            "mode": get_env("HOMELAB_DATASET_MAINTENANCE_MODE", "auto") or "auto",
            "log_retention_hours": int(get_env("HOMELAB_DATASET_MAINTENANCE_LOG_RETENTION_HOURS", "48") or 48),
            "vacuum_retention_hours": int(get_env("HOMELAB_DATASET_MAINTENANCE_VACUUM_RETENTION_HOURS", "0") or 0),
            "checkpoint_every": int(get_env("HOMELAB_DATASET_MAINTENANCE_CHECKPOINT_EVERY", "10") or 10),
        }
        meta: dict[str, Any] = {}
        try:
            if self.dataset.object_storage:
                key = f"{self.dataset.storage_dataset_id}/_dataset.json"
                tmpdir = Path(tempfile.mkdtemp())
                dest = tmpdir / "_dataset.json"
                try:
                    self.dataset.object_storage.download_object(key, str(dest))
                    meta = json.loads(dest.read_text(encoding="utf-8"))
                finally:
                    shutil.rmtree(tmpdir, ignore_errors=True)
        except Exception:  # noqa: BLE001 — fehlende Datei/Storage: Defaults nutzen
            meta = self.dataset._read_dataset_metadata()
        maintenance = meta.get("maintenance", {}) if isinstance(meta, dict) else {}
        if isinstance(maintenance, dict):
            config.update(maintenance)
        if isinstance(override, dict):
            config.update(override)
        return config

    @staticmethod
    def _boto_client(storage: Any) -> Any:
        client = getattr(storage, "client", None)
        return getattr(client, "client", None)

    def _list_with_mtime(self, storage: Any, prefix: str) -> dict[str, datetime]:
        client = self._boto_client(storage)
        if client is None:
            return {}
        out: dict[str, datetime] = {}
        paginator = client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=storage.bucket, Prefix=prefix):
            for obj in page.get("Contents", []):
                out[obj["Key"]] = obj["LastModified"]
        return out

    def _delete_keys(self, storage: Any, keys: list[str]) -> int:
        if not keys:
            return 0
        client = self._boto_client(storage)
        deleted = 0
        if client is not None:
            for i in range(0, len(keys), 1000):
                chunk = keys[i:i + 1000]
                client.delete_objects(
                    Bucket=storage.bucket,
                    Delete={"Objects": [{"Key": k} for k in chunk]},
                )
                deleted += len(chunk)
            return deleted
        inner = getattr(getattr(storage, "client", None), "client", None)
        for key in keys:
            inner.delete_object(Bucket=storage.bucket, Key=key)
            deleted += 1
        return deleted

    def _auto_maintain(self, override: dict[str, Any] | None = None) -> None:
        config = self._maintenance_config(override)
        if str(config.get("mode", "auto")).lower() != "auto":
            return
        try:
            if self.dataset.storage_mode != "external-only" or not self.dataset.object_storage:
                # Lokal/lokal-hybrid: vorhandene, günstige Pfade nutzen.
                every = int(config.get("checkpoint_every") or 0)
                if every > 0 and self._run_on_local(self._checkpoint_version) is None:
                    self.create_checkpoint()
                self.vacuum(int(config.get("vacuum_retention_hours") or 0))
                return

            storage = self.dataset.object_storage
            prefix = self.dataset.storage_prefix
            log_prefix = f"{prefix}/_delta_log/"
            keys = storage.list_objects(log_prefix)
            if not keys:
                return
            mtimes = self._list_with_mtime(storage, log_prefix)
            versions = []
            for key in keys:
                m = re.match(r"(\d{20})\.json$", Path(key).name)
                if m:
                    versions.append(int(m.group(1)))
            latest = max(versions) if versions else None
            if latest is None:
                return

            tmp = Path(tempfile.mkdtemp())
            try:
                logdir = tmp / "_delta_log"
                logdir.mkdir(parents=True, exist_ok=True)
                for key in keys:
                    storage.download_object(key, str(logdir / Path(key).name))

                checkpoint = self._checkpoint_version(tmp)
                every = int(config.get("checkpoint_every") or 0)
                if every > 0 and (checkpoint is None or latest - checkpoint >= every):
                    DeltaTable(str(tmp)).create_checkpoint()
                    existing = set(keys)
                    for f in logdir.iterdir():
                        key = f"{log_prefix}{f.name}"
                        if key not in existing and f.is_file():
                            storage.upload_bytes(key, f.read_bytes())
                    checkpoint = self._checkpoint_version(tmp)

                if checkpoint is not None:
                    active = {Path(f).name for f in DeltaTable(str(tmp)).files()}
                    data_keys = [
                        k for k in storage.list_objects(f"{prefix}/")
                        if k.endswith(".parquet") and "/_delta_log/" not in k
                    ]
                    vacuum_retention = int(config.get("vacuum_retention_hours") or 0)
                    now = datetime.now(UTC)
                    to_delete = []
                    for key in data_keys:
                        if Path(key).name in active:
                            continue
                        mtime = mtimes.get(key)
                        if (
                            vacuum_retention > 0
                            and mtime is not None
                            and (now - mtime) < timedelta(hours=vacuum_retention)
                        ):
                            continue
                        to_delete.append(key)
                    deleted = self._delete_keys(storage, to_delete)
                    if deleted:
                        logger.info("Delta-Auto-Vacuum %s: %s Datei(en)", prefix, deleted)

                    log_retention = int(config.get("log_retention_hours") or 0)
                    old_versions = []
                    for key in keys:
                        m = re.match(r"(\d{20})\.json$", Path(key).name)
                        if not m:
                            continue
                        version = int(m.group(1))
                        if version >= checkpoint:
                            continue
                        mtime = mtimes.get(key)
                        if (
                            log_retention > 0
                            and mtime is not None
                            and (now - mtime) < timedelta(hours=log_retention)
                        ):
                            continue
                        old_versions.append(key)
                    removed = self._delete_keys(storage, old_versions)
                    if removed:
                        logger.info("Delta-Auto-Cleanup %s: %s Log-Version(en)", prefix, removed)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        except Exception:  # Wartung darf den Write nie scheitern lassen
            logger.warning("Delta-Auto-Wartung fehlgeschlagen (%s)", self.dataset.storage_prefix, exc_info=True)

    def exists(self) -> bool:
        if self.dataset.storage_mode == "external-only":
            return bool(
                self.dataset.object_storage.list_objects(
                    f"{self.dataset.storage_prefix}/"
                )
            )
        return self.dataset._data_base.exists()

    def vacuum(self, retention_hours: int | None = 0) -> None:
        """Entfernt Daten-Dateien, die von der aktuellen Version nicht referenziert werden."""

        def _op(base: Path) -> None:
            tbl = DeltaTable(str(base))
            active = {Path(f).name for f in tbl.files()}
            cutoff = datetime.now(UTC) - timedelta(hours=retention_hours or 0)
            for p in Path(base).rglob("*.parquet"):
                # Checkpoint-Dateien im _delta_log nie als Daten-Dateien behandeln
                if DELTA_LOG_DIR in p.parts:
                    continue
                mtime = datetime.fromtimestamp(p.stat().st_mtime, tz=UTC)
                if p.name not in active and mtime < cutoff:
                    p.unlink()

        self._run_on_local(_op)

    # ------------------------------------------------------------------
    # Verlauf / Log-Retention (sichere Variante)
    # ------------------------------------------------------------------
    def _run_on_local(self, fn: Any) -> Any:
        """Führt eine Operation auf dem lokalen Delta-Verzeichnis aus.

        Für ``external-only`` wird heruntergeladen, operiert und wieder
        hochgeladen; sonst direkt auf dem lokalen Cache gearbeitet.
        """
        ds = self.dataset
        if ds.storage_mode == "external-only":
            tmp = Path(tempfile.mkdtemp())
            try:
                self._download_delta(tmp)
                result = fn(tmp)
                self._upload_delta(tmp)
                return result
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        ds._data_base.mkdir(parents=True, exist_ok=True)
        return fn(ds._data_base)

    @staticmethod
    def _checkpoint_version(base: Path) -> int | None:
        log = Path(base) / "_delta_log"
        best: int | None = None
        if log.is_dir():
            for f in log.glob("*.checkpoint*.parquet"):
                m = re.match(r"(\d{20})\.checkpoint", f.name)
                if m:
                    v = int(m.group(1))
                    best = v if best is None else max(best, v)
        return best

    @staticmethod
    def _log_retention_hours() -> int:
        return int(get_env("HOMELAB_DELTA_LOG_RETENTION_HOURS", "720") or 720)

    @classmethod
    def _expirable_from_base(cls, base: Path) -> list[int]:
        """Versionen, die sicher entfernbar sind: < letzter Checkpoint UND Retention abgelaufen."""
        checkpoint = cls._checkpoint_version(base)
        if checkpoint is None:
            return []
        cutoff_ms = int(
            (datetime.now(UTC) - timedelta(hours=cls._log_retention_hours())).timestamp() * 1000
        )
        out: list[int] = []
        for entry in DeltaTable(str(base)).history():
            version = int(entry.get("version"))
            timestamp = entry.get("timestamp")
            if version < checkpoint and (timestamp is None or int(timestamp) <= cutoff_ms):
                out.append(version)
        return sorted(out)

    def history(self, limit: int | None = None) -> list[dict[str, Any]]:
        def _op(base: Path) -> list[dict[str, Any]]:
            tbl = DeltaTable(str(base))
            raw = tbl.history(limit) if limit else tbl.history()
            return [
                {
                    "version": int(h.get("version")),
                    "timestamp": int(h["timestamp"]) if h.get("timestamp") is not None else None,
                    "operation": h.get("operation"),
                }
                for h in raw
            ]

        return self._run_on_local(_op)

    def log_retention_hours(self) -> int:
        return self._log_retention_hours()

    def checkpoint_version(self) -> int | None:
        return self._run_on_local(self._checkpoint_version)

    def expirable_versions(self) -> list[int]:
        return self._run_on_local(self._expirable_from_base)

    def create_checkpoint(self) -> int | None:
        def _op(base: Path) -> int | None:
            DeltaTable(str(base)).create_checkpoint()
            return self._checkpoint_version(base)

        version = self._run_on_local(_op)
        self.dataset._sync_meta()
        return version

    def delete_versions(self, versions: list[int]) -> list[int]:
        """Entfernt ausgewählte, sichere Log-Versionen (nur vor dem letzten Checkpoint)."""

        def _op(base: Path) -> list[int]:
            expirable = set(self._expirable_from_base(base))
            log = Path(base) / "_delta_log"
            deleted: list[int] = []
            for version in versions:
                if version not in expirable:
                    continue
                f = log / f"{version:020d}.json"
                if f.exists():
                    f.unlink()
                    deleted.append(version)
            return deleted

        deleted = self._run_on_local(_op)
        self.dataset._sync_meta()
        return deleted
