"""Delta-Log-Wartung: Checkpoints erzeugen, alte Versionen sicher entfernen, Vacuum.

Delta hält seinen Verlauf als unveränderliche Kette von ``_delta_log/<20>.json``.
Einzelne Versionen (mitten in der Kette oder vor dem letzten Checkpoint) dürfen
NICHT einfach gelöscht werden — sonst bricht die Log-Kette und die Tabelle ist
unlesbar. Sicher entfernbar sind ausschließlich Versionen, die

  * **vor dem letzten Checkpoint** liegen (der Checkpoint rekonstruiert den
    Zustand vollständig ohne diese Log-Einträge), UND
  * deren Retention-Fenster abgelaufen ist
    (``HOMELAB_DELTA_LOG_RETENTION_HOURS``, Default 720 h).

Zusätzlich kann ``Vacuum`` nicht mehr referenzierte Daten-Dateien löschen.

Die Storage-Zugriffe laufen ausschließlich über :class:`DeltaStorageOps`.
Welche Aktionen möglich sind, entscheiden die vom Backend deklarierten
:class:`StorageCapabilities` - nicht der Provider-Name.

Dieses Modul ist unabhängig vom Frontend (kein FastAPI/Jinja).
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from homelab.delta.storage import DeltaStorageOps, get_delta_storage_ops

try:
    from deltalake import DeltaTable as _DeltaTable
except ImportError:  # pragma: no cover - deltalake kommt mit dem homelab-Paket
    _DeltaTable = None  # type: ignore[assignment,misc]

logger = logging.getLogger(__name__)

DELTA_LOG_DIR = "_delta_log"

# Retention des Delta-Logs (Stunden), sofern kein Checkpoint/Timestamp vorliegt.
DEFAULT_LOG_RETENTION_HOURS = 720

_CHECKPOINT_RE = re.compile(r"^(\d{20})\.checkpoint")


def _log_retention_hours() -> int:
    """Retention-Fenster des Delta-Logs in Stunden (ENV, Default 720 h)."""
    raw = os.getenv("HOMELAB_DELTA_LOG_RETENTION_HOURS", "")
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return DEFAULT_LOG_RETENTION_HOURS
    return max(0, value)


def _iso(ms: int | None) -> str | None:
    if ms is None:
        return None
    try:
        return datetime.fromtimestamp(ms / 1000, tz=UTC).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def _ops_for(
    provider: str, bucket: str, backend: Any | None = None
) -> DeltaStorageOps:
    # Bei backend=None bewusst der 2-Argument-Aufruf: bestehende Aufrufer
    # bleiben kompatibel; explizite Backends werden durchgereicht.
    if backend is None:
        return get_delta_storage_ops(provider, bucket)
    return get_delta_storage_ops(provider, bucket, backend=backend)


def _base(ops: DeltaStorageOps) -> dict[str, Any]:
    """Gemeinsamer Ergebnis-Kontext: Provider + Capabilities."""
    return {
        "provider": ops.provider,
        "capabilities": ops.capabilities.as_dict(),
    }


def _unavailable(ops: DeltaStorageOps, error: str) -> dict[str, Any]:
    return {**_base(ops), "available": False, "error": error}


# ── Delta-Log lokal spiegeln ────────────────────────────────────


def _log_prefix(dataset_id: str, branch: str) -> str:
    return f"{dataset_id}/{branch}/{DELTA_LOG_DIR}/"


def _load_log(
    ops: DeltaStorageOps, dataset_id: str, branch: str, dest: Path
) -> int:
    """Lädt alle ``_delta_log``-Dateien nach ``dest/_delta_log``; gibt Anzahl zurück."""
    prefix = _log_prefix(dataset_id, branch)
    count = 0
    for meta in ops.list(prefix):
        name = meta.key.rsplit("/", 1)[-1]
        if not name:
            continue
        ops.download(meta.key, dest / DELTA_LOG_DIR / name)
        count += 1
    return count


def _upload_log(
    ops: DeltaStorageOps,
    dataset_id: str,
    branch: str,
    source: Path,
    *,
    skip: set[str] | None = None,
) -> int:
    """Lädt den lokalen Log-Stand hoch.

    ``skip`` enthält Dateien, die vor dem Checkpoint bereits remote lagen.
    Dadurch werden beim Checkpoint nur die neu erzeugten Dateien übertragen;
    ``_last_checkpoint`` wird immer zuletzt geschrieben.
    """
    log_dir = source / DELTA_LOG_DIR
    if not log_dir.is_dir():
        return 0
    prefix = _log_prefix(dataset_id, branch)
    skip_names = skip or set()
    count = 0
    for f in sorted(log_dir.iterdir()):
        if not f.is_file() or f.name == "_last_checkpoint":
            continue
        if f.name in skip_names:
            continue
        content_type = (
            "application/json"
            if f.name.endswith(".json")
            else "application/octet-stream"
        )
        ops.upload(f"{prefix}{f.name}", f.read_bytes(), content_type)
        count += 1
    last_checkpoint = log_dir / "_last_checkpoint"
    if last_checkpoint.is_file():
        ops.upload(
            f"{prefix}_last_checkpoint",
            last_checkpoint.read_bytes(),
            "application/json",
        )
        count += 1
    return count


def _checkpoint_version(base: Path) -> int | None:
    log = base / DELTA_LOG_DIR
    best: int | None = None
    if log.is_dir():
        for f in log.glob("*.checkpoint*.parquet"):
            match = _CHECKPOINT_RE.match(f.name)
            if match:
                version = int(match.group(1))
                best = version if best is None else max(best, version)
    return best


def _expirable_versions(base: Path, retention_hours: int) -> list[int]:
    """Versionen vor dem letzten Checkpoint, deren Retention abgelaufen ist."""
    if _DeltaTable is None:
        return []
    checkpoint = _checkpoint_version(base)
    if checkpoint is None:
        return []
    cutoff_ms = int(
        (datetime.now(UTC) - timedelta(hours=retention_hours)).timestamp() * 1000
    )
    out: list[int] = []
    for entry in _DeltaTable(str(base)).history():
        version = int(entry["version"])
        timestamp = entry.get("timestamp")
        if version < checkpoint and (timestamp is None or int(timestamp) <= cutoff_ms):
            out.append(version)
    return sorted(out)


# ── Öffentliche API (sync) ──────────────────────────────────────


def _info_sync(
    provider: str,
    bucket: str,
    dataset_id: str,
    branch: str,
    backend: Any | None = None,
) -> dict[str, Any]:
    ops = _ops_for(provider, bucket, backend)
    caps = ops.capabilities
    if _DeltaTable is None:
        return _unavailable(ops, "deltalake nicht installiert")
    if not caps.delta_read:
        return _unavailable(
            ops,
            f"Backend '{provider}' deklariert keine Delta-Lese-Capability "
            "(delta_read=false)",
        )
    if not caps.delta_maintenance:
        return _unavailable(
            ops,
            f"Delta-Wartung für Backend '{provider}' nicht verfügbar "
            "(Capability delta_maintenance=false)",
        )
    retention = _log_retention_hours()
    tmp = Path(tempfile.mkdtemp())
    try:
        if _load_log(ops, dataset_id, branch, tmp) == 0:
            return _unavailable(ops, "Kein _delta_log in diesem Branch")
        tbl = _DeltaTable(str(tmp))
        checkpoint = _checkpoint_version(tmp)
        cutoff_ms = int(
            (datetime.now(UTC) - timedelta(hours=retention)).timestamp() * 1000
        )
        raw = tbl.history()
        latest = max((int(h["version"]) for h in raw), default=-1)
        versions: list[dict[str, Any]] = []
        for entry in raw:
            version = int(entry["version"])
            timestamp = entry.get("timestamp")
            ts_ms = int(timestamp) if timestamp is not None else None
            expirable = (
                checkpoint is not None
                and version < checkpoint
                and (ts_ms is None or ts_ms <= cutoff_ms)
            )
            versions.append(
                {
                    "version": version,
                    "timestamp_ms": ts_ms,
                    "timestamp": _iso(ts_ms),
                    "operation": entry.get("operation"),
                    "expirable": expirable,
                    "is_latest": version == latest,
                }
            )
        versions.sort(key=lambda item: item["version"])
        return {
            **_base(ops),
            "available": True,
            "versions": versions,
            "checkpoint_version": checkpoint,
            "retention_hours": retention,
            "latest_version": latest if latest >= 0 else None,
            "can_checkpoint": (
                caps.delta_write
                and latest >= 0
                and (checkpoint is None or checkpoint < latest)
            ),
            "can_delete": caps.delete_object,
            "can_vacuum": caps.delete_object and caps.list_with_mtime,
            "stats": ops.stats(),
        }
    except Exception as e:  # noqa: BLE001  # pragma: no cover - defensive
        logger.warning(
            "Delta-Wartung info fehlgeschlagen (%s/%s/%s/%s): %s",
            provider,
            bucket,
            dataset_id,
            branch,
            e,
        )
        return _unavailable(ops, str(e))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _checkpoint_sync(
    provider: str,
    bucket: str,
    dataset_id: str,
    branch: str,
    backend: Any | None = None,
) -> dict[str, Any]:
    ops = _ops_for(provider, bucket, backend)
    if _DeltaTable is None:
        return _unavailable(ops, "deltalake nicht installiert")
    if not ops.capabilities.delta_write:
        return _unavailable(
            ops,
            f"Backend '{provider}' deklariert keine Delta-Schreib-Capability "
            "(delta_write=false)",
        )
    tmp = Path(tempfile.mkdtemp())
    try:
        if _load_log(ops, dataset_id, branch, tmp) == 0:
            return _unavailable(ops, "Kein _delta_log in diesem Branch")
        log_dir = tmp / DELTA_LOG_DIR
        existing = {f.name for f in log_dir.iterdir() if f.is_file()}
        _DeltaTable(str(tmp)).create_checkpoint()
        checkpoint = _checkpoint_version(tmp)
        uploaded = _upload_log(ops, dataset_id, branch, tmp, skip=existing)
        return {
            **_base(ops),
            "available": True,
            "checkpoint_version": checkpoint,
            "uploaded": uploaded,
            "stats": ops.stats(),
        }
    except Exception as e:  # noqa: BLE001  # pragma: no cover - defensive
        logger.warning("Delta-Checkpoint fehlgeschlagen (%s/%s): %s", dataset_id, branch, e)
        return _unavailable(ops, str(e))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _delete_sync(
    provider: str,
    bucket: str,
    dataset_id: str,
    branch: str,
    versions: list[int],
    retention_hours: int | None = None,
    backend: Any | None = None,
) -> dict[str, Any]:
    ops = _ops_for(provider, bucket, backend)
    if _DeltaTable is None:
        return _unavailable(ops, "deltalake nicht installiert")
    if not ops.capabilities.delete_object:
        return _unavailable(
            ops,
            f"Backend '{provider}' deklariert keine Objekt-Lösch-Capability "
            "(delete_object=false)",
        )
    tmp = Path(tempfile.mkdtemp())
    try:
        if _load_log(ops, dataset_id, branch, tmp) == 0:
            return _unavailable(ops, "Kein _delta_log in diesem Branch")
        retention = (
            _log_retention_hours()
            if retention_hours is None
            else max(0, int(retention_hours))
        )
        expirable = set(_expirable_versions(tmp, retention))
        deleted: list[int] = []
        for version in versions:
            if version not in expirable:
                continue
            f = tmp / DELTA_LOG_DIR / f"{version:020d}.json"
            if f.exists():
                f.unlink()
            deleted.append(version)
        keys = [
            f"{_log_prefix(dataset_id, branch)}{version:020d}.json" for version in deleted
        ]
        removed = ops.delete(keys)
        return {
            **_base(ops),
            "available": True,
            "deleted": sorted(deleted),
            "expirable": sorted(expirable),
            "removed_objects": removed,
            "stats": ops.stats(),
        }
    except Exception as e:  # noqa: BLE001  # pragma: no cover - defensive
        logger.warning("Delta-Versionen löschen fehlgeschlagen (%s/%s): %s", dataset_id, branch, e)
        return _unavailable(ops, str(e))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _vacuum_sync(
    provider: str,
    bucket: str,
    dataset_id: str,
    branch: str,
    retention_hours: int | None,
    backend: Any | None = None,
) -> dict[str, Any]:
    ops = _ops_for(provider, bucket, backend)
    caps = ops.capabilities
    if _DeltaTable is None:
        return _unavailable(ops, "deltalake nicht installiert")
    if not caps.delete_object:
        return _unavailable(
            ops,
            f"Backend '{provider}' deklariert keine Objekt-Lösch-Capability "
            "(delete_object=false)",
        )
    if not caps.list_with_mtime:
        return _unavailable(
            ops,
            f"Vacuum benötigt mtimes aus dem Listing; Backend '{provider}' "
            "deklariert list_with_mtime=false",
        )
    retention = 0 if retention_hours is None else max(0, int(retention_hours))
    tmp = Path(tempfile.mkdtemp())
    try:
        if _load_log(ops, dataset_id, branch, tmp) == 0:
            return _unavailable(ops, "Kein _delta_log in diesem Branch")
        active = {Path(f).name for f in _DeltaTable(str(tmp)).files()}
        cutoff = datetime.now(UTC) - timedelta(hours=retention)
        candidates: list[str] = []
        for meta in ops.list(f"{dataset_id}/{branch}/"):
            key = meta.key
            if f"/{DELTA_LOG_DIR}/" in key or not key.endswith(".parquet"):
                continue
            if Path(key).name in active:
                continue
            # Ohne mtime wird nicht gelöscht (Sicherheit vor Speicherfreigabe).
            if meta.last_modified is None or meta.last_modified > cutoff:
                continue
            candidates.append(key)
        deleted = ops.delete(candidates)
        return {
            **_base(ops),
            "available": True,
            "deleted": deleted,
            "retention_hours": retention,
            "stats": ops.stats(),
        }
    except Exception as e:  # noqa: BLE001  # pragma: no cover - defensive
        logger.warning("Delta-Vacuum fehlgeschlagen (%s/%s): %s", dataset_id, branch, e)
        return _unavailable(ops, str(e))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Öffentliche API (async) ─────────────────────────────────────


async def delta_maintenance_info(
    provider: str,
    bucket: str,
    dataset_id: str,
    branch: str,
    backend: Any | None = None,
) -> dict[str, Any]:
    """Verlauf, Checkpoint-Stand und sicher entfernbare Versionen."""
    if not branch:
        return {
            "provider": provider,
            "capabilities": _ops_for(provider, bucket, backend).capabilities.as_dict(),
            "available": False,
            "error": "Kein Branch angegeben",
        }
    return await asyncio.to_thread(
        _info_sync, provider, bucket, dataset_id, branch, backend
    )


async def create_delta_checkpoint(
    provider: str,
    bucket: str,
    dataset_id: str,
    branch: str,
    backend: Any | None = None,
) -> dict[str, Any]:
    """Erzeugt einen Checkpoint für die aktuelle Version des Branches."""
    if not branch:
        return {
            "provider": provider,
            "capabilities": _ops_for(provider, bucket, backend).capabilities.as_dict(),
            "available": False,
            "error": "Kein Branch angegeben",
        }
    return await asyncio.to_thread(
        _checkpoint_sync, provider, bucket, dataset_id, branch, backend
    )


async def delete_delta_versions(
    provider: str,
    bucket: str,
    dataset_id: str,
    branch: str,
    versions: list[int],
    retention_hours: int | None = None,
    backend: Any | None = None,
) -> dict[str, Any]:
    """Entfernt ausgewählte, sichere Log-Versionen (vor dem letzten Checkpoint).

    ``retention_hours=None`` nutzt den ENV-Default (HOMELAB_DELTA_LOG_RETENTION_HOURS).
    ``backend`` ist ein optionales Dataset-/Backend-Objekt; ohne Angabe gelten
    die globalen Env/Vault-Defaults.
    """
    if not branch:
        return {
            "provider": provider,
            "capabilities": _ops_for(provider, bucket, backend).capabilities.as_dict(),
            "available": False,
            "error": "Kein Branch angegeben",
        }
    if not versions:
        return {
            "provider": provider,
            "capabilities": _ops_for(provider, bucket, backend).capabilities.as_dict(),
            "available": False,
            "error": "Keine Versionen ausgewählt",
        }
    return await asyncio.to_thread(
        _delete_sync,
        provider,
        bucket,
        dataset_id,
        branch,
        versions,
        retention_hours,
        backend,
    )


async def vacuum_delta(
    provider: str,
    bucket: str,
    dataset_id: str,
    branch: str,
    retention_hours: int | None = 0,
    backend: Any | None = None,
) -> dict[str, Any]:
    """Löscht nicht mehr referenzierte Daten-Dateien des Branches."""
    if not branch:
        return {
            "provider": provider,
            "capabilities": _ops_for(provider, bucket, backend).capabilities.as_dict(),
            "available": False,
            "error": "Kein Branch angegeben",
        }
    return await asyncio.to_thread(
        _vacuum_sync, provider, bucket, dataset_id, branch, retention_hours, backend
    )
