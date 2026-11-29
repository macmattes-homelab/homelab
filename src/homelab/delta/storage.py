"""Storage-Capabilities und Delta-Operationen für die Delta-Wartung.

Die Delta-Wartung braucht nur vier Primitive: rekursiv listen (mit mtime),
GET, PUT und DELETE einzelner Objekte. Dieses Modul kapselt diese Primitive
pro Storage-Backend und deklariert die Fähigkeiten als Capability-Objekt.

Die Wartungslogik (:mod:`homelab.delta.maintenance`) entscheidet ausschließlich
über Capabilities - nicht über den Provider-Namen. Der Provider-Name dient nur
noch der Auswahl der passenden Ops-Implementierung.

Das Modul hat keine Frontend-Abhängigkeiten (kein FastAPI/Jinja). Es nutzt
ausschließlich die Storage-Backends/Clients des homelab-Kerns.
"""

from __future__ import annotations

import builtins
import logging
import re
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

from homelab.delta.s3 import as_bool as _s3_as_bool
from homelab.delta.s3 import get_s3_config, s3_client
from homelab.env import get_env

logger = logging.getLogger(__name__)


# ── Capabilities ────────────────────────────────────────────────


@dataclass(frozen=True)
class StorageCapabilities:
    """Fähigkeiten eines Storage-Backends für Delta- und Wartungsoperationen.

    Die Flags beschreiben das Backend, nicht die UI. Ein ``False`` bedeutet
    „nicht verfügbar“; eine schlechtere Performance ist **kein** ``False``.
    ``pros``/``cons`` sind reine Hinweise für die Admin-UI.
    """

    delta_read: bool = False
    delta_write: bool = False
    delta_maintenance: bool = False
    list_with_mtime: bool = False
    delete_object: bool = False
    bulk_delete: bool = False
    server_side_copy: bool = False
    presigned_urls: bool = False
    object_versioning: bool = False
    pros: tuple[str, ...] = ()
    cons: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["pros"] = list(self.pros)
        data["cons"] = list(self.cons)
        return data


@dataclass(frozen=True)
class ObjectMeta:
    """Objekt-Metadaten aus einem Listing."""

    key: str
    last_modified: datetime | None = None
    size: int | None = None


UNKNOWN_CAPABILITIES = StorageCapabilities()

MINIO_CAPABILITIES = StorageCapabilities(
    delta_read=True,
    delta_write=True,
    delta_maintenance=True,
    list_with_mtime=True,
    delete_object=True,
    bulk_delete=True,
    server_side_copy=True,
    presigned_urls=True,
    object_versioning=True,
    pros=(
        "S3-kompatibel: Bulk-Delete, serverseitige Kopie und presigned URLs",
        "Objekt-Versionierung verfügbar",
    ),
)

S3_CAPABILITIES = StorageCapabilities(
    delta_read=True,
    delta_write=True,
    delta_maintenance=True,
    list_with_mtime=True,
    delete_object=True,
    bulk_delete=True,
    server_side_copy=True,
    # Werden erst aktiv, wenn HOMELAB_S3_PRESIGNED_URLS bzw.
    # HOMELAB_S3_OBJECT_VERSIONING explizit gesetzt sind (siehe delta/s3.py).
    presigned_urls=False,
    object_versioning=False,
    pros=(
        "Generisches S3: Bulk-Delete und serverseitige Kopie über die S3-API",
        "Funktioniert mit AWS S3 und jedem S3-kompatiblen Endpunkt",
        "Credentials kommen aus dem Dataset-/Backend-Objekt; HOMELAB_S3_* ist nur Fallback",
    ),
    cons=(
        "Presigned URLs und Objekt-Versionierung nur nach expliziter Konfiguration",
    ),
)

SEAWEEDFS_CAPABILITIES = StorageCapabilities(
    delta_read=True,
    delta_write=True,
    delta_maintenance=True,
    list_with_mtime=True,
    delete_object=True,
    bulk_delete=True,
    server_side_copy=True,
    presigned_urls=True,
    object_versioning=False,
    pros=(
        "S3-kompatibel: Bulk-Delete und serverseitige Kopie",
        "Deutlich schneller als WebDAV bei vielen kleinen Dateien",
    ),
)

SEAFILE_CAPABILITIES = StorageCapabilities(
    delta_read=True,
    delta_write=True,
    delta_maintenance=True,
    list_with_mtime=True,
    delete_object=True,
    bulk_delete=False,
    server_side_copy=False,
    presigned_urls=False,
    object_versioning=False,
    pros=(
        "Delta-Log, Checkpoints und Vacuum funktionieren über WebDAV",
        "Keine zusätzliche S3-Infrastruktur nötig",
        "Listing level-weise mit Depth: 1 (kein Depth: infinity)",
    ),
    cons=(
        "Deutlich langsamer als MinIO/SeaweedFS (PROPFIND + Einzel-Requests)",
        "Kein Bulk-Delete: jeder Löschvorgang ist ein eigener Request",
        "Keine Objekt-Versionierung und keine serverseitige Kopie",
        "Keine presigned URLs; Downloads laufen über das Frontend",
        "Vacuum gibt Speicher ggf. erst nach Seafile-Trash-Cleanup frei",
    ),
)

POSTGRES_CAPABILITIES = StorageCapabilities(
    pros=("SQL-Tabellen werden direkt in PostgreSQL gehalten",),
    cons=("Kein Objekt-Storage: Delta-Log/Checkpoint/Vacuum nicht verfügbar",),
)


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _parse_http_date(value: str | None) -> datetime | None:
    """Parst einen HTTP-Date-String (WebDAV ``getlastmodified``) nach UTC."""
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return _utc(parsed)


# ── Backend-/Dataset-Konfiguration ──────────────────────────────

# Felder, die niemals in Logs oder Fehlermeldungen auftauchen dürfen.
_SECRET_FIELDS = ("access_key", "secret_key", "token")
_KEY_RE = re.compile(r"[^a-z0-9]")


def _norm_key(value: Any) -> str:
    """Normalisiert Schlüssel (``aws_access_key_id`` -> ``awsaccesskeyid``)."""
    return _KEY_RE.sub("", str(value or "").lower())


def _clean(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None or str(value).strip() == "":
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _mapping(source: Mapping[Any, Any]) -> dict[str, Any]:
    return {_norm_key(key): value for key, value in source.items()}


def _lookup(source: Any, *names: str) -> Any:
    """Liest einen Wert aus Mapping oder Objekt (auch verschachteltes ``client``)."""
    if source is None:
        return None

    candidates: list[Any] = [source]
    if isinstance(source, Mapping):
        normalized = _mapping(source)
        for name in names:
            key = _norm_key(name)
            if key in normalized and normalized[key] not in (None, ""):
                return normalized[key]
    else:
        for name in names:
            if hasattr(source, name):
                value = getattr(source, name)
                if value not in (None, ""):
                    return value
        # Viele Storage-Wrapper (S3Storage, S3Client) tragen die Verbindung im
        # inneren Client. Der äußere Wert hat immer Vorrang.
        nested = getattr(source, "client", None)
        if nested is not None and nested is not source:
            candidates.append(nested)

    for candidate in candidates[1:]:
        value = _lookup(candidate, *names)
        if value not in (None, ""):
            return value
    return None


def _endpoint(source: Any) -> str | None:
    """Endpoint inkl. Schema; MinioClient speichert das Schema separat."""
    raw = _clean(
        _lookup(source, "endpoint", "endpoint_url", "url", "base_url")
    )
    if not raw:
        return None
    if raw.startswith(("http://", "https://")):
        return raw
    secure = _lookup(source, "secure")
    scheme = "https://" if _as_bool(secure) else "http://"
    return scheme + raw


@dataclass(frozen=True)
class StorageBackendConfig:
    """Aufgelöste Verbindungsdaten eines Storage-Backends.

    ``source`` dokumentiert die Herkunft (``backend``, ``backend+env`` oder
    ``env``) und dient nur Diagnose/Tests - nie als Entscheidungsgrundlage.
    """

    provider: str
    bucket: str = ""
    endpoint: str | None = None
    access_key: str | None = field(default=None, repr=False)
    secret_key: str | None = field(default=None, repr=False)
    region: str | None = None
    addressing_style: str | None = None
    host: str | None = None
    username: str | None = None
    token: str | None = field(default=None, repr=False)
    root_path: str | None = None
    presigned_urls: bool = False
    object_versioning: bool = False
    source: str = "env"

    def __repr__(self) -> str:  # pragma: no cover - Schutz vor Secret-Leaks
        parts = []
        for name in self.__dataclass_fields__:
            value = getattr(self, name)
            if name in _SECRET_FIELDS:
                value = "<redacted>" if value else None
            parts.append(f"{name}={value!r}")
        return f"StorageBackendConfig({', '.join(parts)})"

    __str__ = __repr__

    def as_s3_dict(self) -> dict[str, str | bool | None]:
        """Mapping im Format von :mod:`homelab.delta.s3`."""
        return {
            "endpoint": self.endpoint,
            "access_key": self.access_key,
            "secret_key": self.secret_key,
            "bucket": self.bucket or None,
            "region": self.region,
            "addressing_style": self.addressing_style,
            "presigned_urls": self.presigned_urls,
            "object_versioning": self.object_versioning,
        }

    def has_s3_credentials(self) -> bool:
        return bool(self.access_key and self.secret_key)

    def has_minio_credentials(self) -> bool:
        return bool(self.endpoint and self.access_key and self.secret_key)

    def has_seafile_credentials(self) -> bool:
        return bool(self.host and self.username and self.token)


_DEFAULTS: dict[str, dict[str, Any]] = {
    "s3": {"region": "us-east-1", "addressing_style": "auto"},
    "seaweedfs": {"region": "us-east-1"},
}

_ENV_KEYS: dict[str, dict[str, str]] = {
    "minio": {
        "endpoint": "HOMELAB_MINIO_ENDPOINT",
        "access_key": "HOMELAB_MINIO_ACCESS_KEY",
        "secret_key": "HOMELAB_MINIO_SECRET_KEY",
        "bucket": "HOMELAB_MINIO_BUCKET",
    },
    "blob": {
        "endpoint": "HOMELAB_MINIO_ENDPOINT",
        "access_key": "HOMELAB_MINIO_ACCESS_KEY",
        "secret_key": "HOMELAB_MINIO_SECRET_KEY",
        "bucket": "HOMELAB_MINIO_BUCKET",
    },
    "seaweedfs": {
        "endpoint": "HOMELAB_SEAWEEDFS_ENDPOINT",
        "access_key": "HOMELAB_SEAWEEDFS_ACCESS_KEY",
        "secret_key": "HOMELAB_SEAWEEDFS_SECRET_KEY",
        "bucket": "HOMELAB_SEAWEEDFS_BUCKET",
    },
    "seafile": {
        "host": "HOMELAB_SEAFILE_HOST",
        "username": "HOMELAB_SEAFILE_USERNAME",
        "token": "HOMELAB_SEAFILE_TOKEN",
        "root_path": "HOMELAB_SEAFILE_ROOT_PATH",
    },
    "webdav": {
        "host": "HOMELAB_SEAFILE_HOST",
        "username": "HOMELAB_SEAFILE_USERNAME",
        "token": "HOMELAB_SEAFILE_TOKEN",
        "root_path": "HOMELAB_SEAFILE_ROOT_PATH",
    },
}


def _extract(provider: str, bucket: str, backend: Any) -> StorageBackendConfig:
    """Liest explizite Werte aus Mapping/Objekt, ohne Env zu berühren."""
    provider_value = _clean(_lookup(backend, "provider", "type", "backend")) or provider
    explicit_bucket = _clean(_lookup(backend, "bucket", "default_bucket", "name"))
    return StorageBackendConfig(
        provider=provider_value.lower().strip(),
        bucket=bucket or explicit_bucket or "",
        endpoint=_endpoint(backend),
        access_key=_clean(
            _lookup(
                backend,
                "access_key",
                "access_key_id",
                "aws_access_key_id",
                "minio_access_key",
            )
        ),
        secret_key=_clean(
            _lookup(
                backend,
                "secret_key",
                "secret_access_key",
                "aws_secret_access_key",
                "minio_secret_key",
            )
        ),
        region=_clean(_lookup(backend, "region", "region_name")),
        addressing_style=_clean(
            _lookup(backend, "addressing_style", "s3_addressing_style")
        ),
        host=_clean(_lookup(backend, "host", "seafile_host")),
        username=_clean(_lookup(backend, "username", "user", "seafile_username")),
        token=_clean(_lookup(backend, "token", "seafile_token")),
        root_path=_clean(_lookup(backend, "root_path", "seafile_root_path")),
        presigned_urls=_as_bool(_lookup(backend, "presigned_urls")),
        object_versioning=_as_bool(_lookup(backend, "object_versioning")),
        source="backend",
    )


def _env_values(provider: str) -> dict[str, Any]:
    """Liest die bisherigen provider-spezifischen Env/Vault-Werte."""
    provider = provider.lower().strip()
    if provider == "s3":
        return dict(get_s3_config())
    keys = _ENV_KEYS.get(provider)
    if not keys:
        return {}
    return {name: get_env(key) for name, key in keys.items()}


def _env_config(provider: str, bucket: str) -> StorageBackendConfig:
    values = _env_values(provider)
    provider = provider.lower().strip()
    return StorageBackendConfig(
        provider=provider,
        bucket=bucket or _clean(values.get("bucket")) or "",
        endpoint=_clean(values.get("endpoint")),
        access_key=_clean(values.get("access_key")),
        secret_key=_clean(values.get("secret_key")),
        region=_clean(values.get("region")),
        addressing_style=_clean(values.get("addressing_style")),
        host=_clean(values.get("host")),
        username=_clean(values.get("username")),
        token=_clean(values.get("token")),
        root_path=_clean(values.get("root_path")),
        presigned_urls=_as_bool(values.get("presigned_urls")),
        object_versioning=_as_bool(values.get("object_versioning")),
        source="env",
    )


def _is_complete(provider: str, config: StorageBackendConfig) -> bool:
    """Sind alle für das Backend nötigen Verbindungsfelder vorhanden?"""
    provider = provider.lower().strip()
    if provider == "s3":
        return config.has_s3_credentials()
    if provider in ("minio", "blob", "seaweedfs"):
        return config.has_minio_credentials()
    if provider in ("seafile", "webdav"):
        return config.has_seafile_credentials()
    return True


def _merge(
    defaults: StorageBackendConfig, explicit: StorageBackendConfig
) -> StorageBackendConfig:
    """Explizite Werte gewinnen; leere Felder werden aus ``defaults`` gefüllt."""
    values: dict[str, Any] = {}
    for name in StorageBackendConfig.__dataclass_fields__:
        value = getattr(explicit, name)
        if name in ("provider", "bucket", "source"):
            continue
        if isinstance(value, bool):
            values[name] = value or getattr(defaults, name)
        elif value in (None, ""):
            values[name] = getattr(defaults, name)
        else:
            values[name] = value
    return replace(
        defaults,
        **values,
        provider=explicit.provider or defaults.provider,
        bucket=explicit.bucket or defaults.bucket,
        source="backend+env",
    )


def resolve_backend_config(
    provider: str, bucket: str = "", backend: Any | None = None
) -> StorageBackendConfig:
    """Löst die Verbindungsdaten eines Backends auf.

    ``backend`` darf ein :class:`StorageBackendConfig`, ein Mapping oder ein
    beliebiges Backend-/Client-Objekt sein (z. B. ``Dataset.object_storage``,
    ``S3Client``, ``MinioClient``, ``SeaweedFSClient``).

    Ist die explizite Config vollständig, wird **kein** Env/Vault gelesen.
    Env/Vault bleibt reiner Default/Fallback für fehlende Felder.
    """
    provider = provider.lower().strip()
    if backend is None:
        config = _env_config(provider, bucket)
    else:
        explicit = _extract(provider, bucket, backend)
        if _is_complete(provider, explicit):
            config = explicit
        else:
            config = _merge(_env_config(provider, bucket), explicit)

    defaults = _DEFAULTS.get(provider)
    if defaults:
        config = replace(
            config,
            **{
                name: getattr(config, name) or value
                for name, value in defaults.items()
            },
        )
    return config


def backend_config_from_backend(
    provider: str, bucket: str = "", backend: Any | None = None
) -> StorageBackendConfig:
    """Alias für :func:`resolve_backend_config` (sprechenderer Name)."""
    return resolve_backend_config(provider, bucket, backend)


def backend_config_from_dataset(dataset: Any) -> StorageBackendConfig:
    """Baut die Config aus einem ``homelab.Dataset`` (oder Dataset-ähnlich).

    Das Dataset trägt Backend-Name und Bucket; die Verbindungsdaten stecken im
    bereits konstruierten Object-Storage (falls vorhanden). Genau dieses Objekt
    nutzen MinIO/SeaweedFS/Seafile ebenfalls - dadurch gibt es nur eine Quelle.
    """
    provider = _clean(
        _lookup(dataset, "storage_backend", "backend", "provider")
    ) or "local"
    bucket = _clean(_lookup(dataset, "bucket")) or ""
    storage = (
        _lookup(dataset, "object_storage")
        or _lookup(dataset, "storage")
        or dataset
    )
    return resolve_backend_config(provider, bucket, storage)


# ── Ops-Interface ───────────────────────────────────────────────


class DeltaStorageOps(ABC):
    """Operations-Interface der Delta-Wartung für ein Storage-Backend."""

    provider: str = "unknown"
    capabilities: StorageCapabilities = UNKNOWN_CAPABILITIES

    def __init__(self, bucket: str, backend: Any | None = None) -> None:
        self.bucket = bucket
        # Explizites Backend-/Dataset-Objekt (oder Mapping). None = Env/Vault.
        self.backend = backend
        self._backend_config: StorageBackendConfig | None = None
        self._stats: dict[str, int] = {}

    def _resolve_backend(self) -> StorageBackendConfig:
        """Löst die Verbindungsdaten auf (Backend-Objekt vor Env/Vault)."""
        if self._backend_config is None:
            self._backend_config = resolve_backend_config(
                self.provider, self.bucket, self.backend
            )
            if not self.bucket:
                self.bucket = self._backend_config.bucket
        return self._backend_config

    def _count(self, name: str, amount: int = 1) -> None:
        self._stats[name] = self._stats.get(name, 0) + amount

    def stats(self) -> dict[str, int]:
        """Zähler der ausgelösten Storage-Operationen (für Tests/Diagnose)."""
        return dict(self._stats)

    @abstractmethod
    def list(self, prefix: str) -> list[ObjectMeta]:
        """Listet alle Objekte unter ``prefix`` rekursiv, inkl. mtime."""

    @abstractmethod
    def download(self, key: str, destination: Path) -> None:
        """Lädt ein Objekt nach ``destination``."""

    @abstractmethod
    def upload(self, key: str, data: bytes, content_type: str) -> None:
        """Schreibt ein Objekt."""

    @abstractmethod
    def delete(self, keys: Sequence[str]) -> int:
        """Löscht einzelne Objekte; gibt die Anzahl erfolgreicher Löschungen."""

    def list_with_mtime(self, prefix: str) -> builtins.list[ObjectMeta]:
        """Listen inkl. mtime (Standard: ``list``; S3 überschreibt explizit)."""
        return self.list(prefix)

    def delete_object(self, key: str) -> bool:
        """Löscht genau ein Objekt; ``False``, wenn nichts gelöscht wurde."""
        return self.delete([key]) > 0

    def bulk_delete(self, keys: Sequence[str]) -> int:
        """Löscht mehrere Objekte; Standard ist der Einzel-Delete-Pfad."""
        return self.delete(keys)

    def server_side_copy(
        self, source_key: str, destination_key: str, *, source_bucket: str | None = None
    ) -> None:
        """Kopiert serverseitig; nur Backends mit ``server_side_copy``."""
        raise NotImplementedError(
            f"Keine serverseitige Kopie für Backend '{self.provider}'"
        )

    def presigned_url(self, key: str, expires_in: int = 3600) -> str:
        """Erzeugt eine presigned URL; nur Backends mit ``presigned_urls``."""
        raise NotImplementedError(
            f"Keine presigned URLs für Backend '{self.provider}'"
        )

    def versioning_enabled(self) -> bool:
        """Objekt-Versionierung; nur Backends mit ``object_versioning``."""
        return False


class UnsupportedDeltaOps(DeltaStorageOps):
    """Backend ohne Delta-Wartung (z. B. PostgreSQL)."""

    def __init__(self, provider: str, bucket: str, backend: Any | None = None) -> None:
        super().__init__(bucket, backend)
        self.provider = provider

    def list(self, prefix: str) -> list[ObjectMeta]:
        raise NotImplementedError(f"Kein Delta-Listing für Backend '{self.provider}'")

    def download(self, key: str, destination: Path) -> None:
        raise NotImplementedError(f"Kein Delta-Download für Backend '{self.provider}'")

    def upload(self, key: str, data: bytes, content_type: str) -> None:
        raise NotImplementedError(f"Kein Delta-Upload für Backend '{self.provider}'")

    def delete(self, keys: Sequence[str]) -> int:
        raise NotImplementedError(f"Kein Delta-Delete für Backend '{self.provider}'")


class PostgresDeltaOps(UnsupportedDeltaOps):
    provider = "postgres"
    capabilities = POSTGRES_CAPABILITIES

    def __init__(self, bucket: str, backend: Any | None = None) -> None:
        super().__init__("postgres", bucket, backend)


class MinioDeltaOps(DeltaStorageOps):
    provider = "minio"
    capabilities = MINIO_CAPABILITIES

    def _client(self) -> Any:
        from homelab.connect.minio.client import MinioClient

        config = self._resolve_backend()
        if self.backend is not None and config.has_minio_credentials():
            return MinioClient(
                endpoint=config.endpoint,
                access_key=config.access_key,
                secret_key=config.secret_key,
                bucket=self.bucket or config.bucket,
            )
        return MinioClient(bucket=self.bucket or config.bucket)

    def list(self, prefix: str) -> list[ObjectMeta]:
        client = self._client()
        self._count("list")
        rows = list(
            client.client.list_objects(self.bucket, prefix=prefix, recursive=True)
        )
        self._count("objects_listed", len(rows))
        return [
            ObjectMeta(
                key=obj.object_name,
                last_modified=_utc(getattr(obj, "last_modified", None)),
                size=getattr(obj, "size", None),
            )
            for obj in rows
        ]

    def download(self, key: str, destination: Path) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        self._count("download")
        self._client().download_object(key, str(destination), bucket=self.bucket)

    def upload(self, key: str, data: bytes, content_type: str) -> None:
        self._count("upload")
        self._client().upload_bytes(
            key=key, data=data, content_type=content_type, bucket=self.bucket
        )

    def delete(self, keys: Sequence[str]) -> int:
        if not keys:
            return 0
        client = self._client()
        self._count("delete", len(keys))
        for key in keys:
            client.client.remove_object(self.bucket, key)
        return len(keys)


class SeaweedDeltaOps(DeltaStorageOps):
    provider = "seaweedfs"
    capabilities = SEAWEEDFS_CAPABILITIES

    def _client(self) -> Any:
        from homelab.connect.seaweedfs.client import SeaweedFSClient

        config = self._resolve_backend()
        if self.backend is not None and config.has_minio_credentials():
            return SeaweedFSClient(
                endpoint=config.endpoint,
                access_key=config.access_key,
                secret_key=config.secret_key,
                bucket=self.bucket or config.bucket,
                region=config.region or "us-east-1",
            )
        return SeaweedFSClient(bucket=self.bucket or config.bucket)

    def list(self, prefix: str) -> list[ObjectMeta]:
        client = self._client()
        self._count("list")
        paginator = client.client.get_paginator("list_objects_v2")
        rows: list[dict[str, Any]] = []
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            rows.extend(page.get("Contents", []))
        self._count("objects_listed", len(rows))
        return [
            ObjectMeta(
                key=obj["Key"],
                last_modified=_utc(obj.get("LastModified")),
                size=obj.get("Size"),
            )
            for obj in rows
        ]

    def download(self, key: str, destination: Path) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        self._count("download")
        self._client().client.download_file(self.bucket, key, str(destination))

    def upload(self, key: str, data: bytes, content_type: str) -> None:
        self._count("upload")
        self._client().client.put_object(
            Bucket=self.bucket, Key=key, Body=data, ContentType=content_type
        )

    def delete(self, keys: Sequence[str]) -> int:
        if not keys:
            return 0
        client = self._client()
        self._count("delete", len(keys))
        objects = [{"Key": key} for key in keys]
        for start in range(0, len(objects), 1000):
            client.client.delete_objects(
                Bucket=self.bucket, Delete={"Objects": objects[start : start + 1000]}
            )
        return len(keys)


class S3DeltaOps(DeltaStorageOps):
    """Delta-Operationen für generisches S3 (AWS oder S3-kompatibel).

    Verbindungsdaten kommen primär aus dem übergebenen Dataset-/Backend-Objekt
    (:mod:`homelab.delta.storage`). ``HOMELAB_S3_*`` (Environment oder Vault)
    ist nur noch der globale Default/Fallback für fehlende Felder. Presigned
    URLs und Objekt-Versionierung werden nur deklariert, wenn sie im Backend
    bzw. per Env explizit aktiviert sind.
    """

    provider = "s3"
    capabilities = S3_CAPABILITIES

    def __init__(self, bucket: str, backend: Any | None = None) -> None:
        super().__init__(bucket, backend)
        try:
            config = self._resolve_backend()
        except Exception as e:  # noqa: BLE001  # Konfigurationsfehler dürfen die UI nicht sprengen
            # Nur die Fehlerart loggen: die Meldung könnte Konfigurationswerte enthalten.
            logger.warning(
                "S3-Konfiguration konnte nicht geladen werden (%s)",
                type(e).__name__,
            )
            self._config: dict[str, Any] = {}
            self._config_error: str | None = type(e).__name__
        else:
            self._config = config.as_s3_dict()
            self._config_error = None
            if not self.bucket:
                # Bucket darf aus dem Backend bzw. HOMELAB_S3_BUCKET kommen.
                self.bucket = config.bucket
            # Capability nur bei explizitem Opt-in; die API-Fähigkeit selbst
            # (Presign/Copy) bleibt unabhängig davon nutzbar.
            self.capabilities = replace(
                S3_CAPABILITIES,
                presigned_urls=config.presigned_urls,
                object_versioning=config.object_versioning,
            )

    def _enabled(self, name: str) -> bool:
        return _s3_as_bool(self._config.get(name))

    def _client(self) -> Any:
        if self._config_error:
            raise RuntimeError(f"S3 nicht konfiguriert: {self._config_error}")
        return s3_client(self.bucket, config=self._config)

    def list_with_mtime(self, prefix: str) -> builtins.list[ObjectMeta]:
        client = self._client()
        self._count("list")
        rows: list[dict[str, Any]] = []
        paginator = client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            rows.extend(page.get("Contents", []))
        self._count("objects_listed", len(rows))
        return [
            ObjectMeta(
                key=obj["Key"],
                last_modified=_utc(obj.get("LastModified")),
                size=obj.get("Size"),
            )
            for obj in rows
        ]

    def list(self, prefix: str) -> builtins.list[ObjectMeta]:
        return self.list_with_mtime(prefix)

    def download(self, key: str, destination: Path) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        self._count("download")
        response = self._client().get_object(Bucket=self.bucket, Key=key)
        body = response["Body"]
        with destination.open("wb") as handle:
            for chunk in iter(lambda: body.read(1024 * 1024), b""):
                handle.write(chunk)

    def upload(self, key: str, data: bytes, content_type: str) -> None:
        self._count("upload")
        self._client().put_object(
            Bucket=self.bucket, Key=key, Body=data, ContentType=content_type
        )

    def delete_object(self, key: str) -> bool:
        self._count("delete_object")
        self._client().delete_object(Bucket=self.bucket, Key=key)
        return True

    def bulk_delete(self, keys: Sequence[str]) -> int:
        if not keys:
            return 0
        client = self._client()
        self._count("bulk_delete", len(keys))
        removed = 0
        for start in range(0, len(keys), 1000):
            chunk = list(keys[start : start + 1000])
            response = client.delete_objects(
                Bucket=self.bucket,
                Delete={"Objects": [{"Key": key} for key in chunk], "Quiet": False},
            )
            deleted = response.get("Deleted") or []
            errors = response.get("Errors") or []
            if errors:
                logger.warning(
                    "S3 Bulk-Delete: %s von %s Objekten fehlgeschlagen",
                    len(errors),
                    len(chunk),
                )
            # Manche S3-kompatiblen Endpunkte liefern weder Deleted noch Errors.
            removed += len(deleted) if (deleted or errors) else len(chunk)
        return removed

    def delete(self, keys: Sequence[str]) -> int:
        # Die Wartung löscht viele Log-/Vacuum-Dateien: immer Bulk-Delete.
        return self.bulk_delete(keys)

    def server_side_copy(
        self, source_key: str, destination_key: str, *, source_bucket: str | None = None
    ) -> None:
        if not self.capabilities.server_side_copy:
            raise NotImplementedError("S3-Backend deklariert keine serverseitige Kopie")
        bucket = source_bucket or self.bucket
        self._count("server_side_copy")
        self._client().copy_object(
            Bucket=self.bucket,
            Key=destination_key,
            CopySource={"Bucket": bucket, "Key": source_key},
        )

    def presigned_url(self, key: str, expires_in: int = 3600) -> str:
        if not self.capabilities.presigned_urls:
            raise NotImplementedError(
                "S3 presigned URLs sind nicht konfiguriert "
                "(Backend-Config bzw. HOMELAB_S3_PRESIGNED_URLS)"
            )
        self._count("presigned_url")
        return self._client().generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=expires_in,
        )

    def versioning_enabled(self) -> bool:
        if not self.capabilities.object_versioning:
            return False
        try:
            self._count("versioning_check")
            response = self._client().get_bucket_versioning(Bucket=self.bucket)
        except Exception as e:  # noqa: BLE001  # Versionierungs-Check ist best effort
            logger.warning(
                "S3-Versionierung konnte nicht geprüft werden (%s)", type(e).__name__
            )
            return False
        return str(response.get("Status") or "").lower() == "enabled"


class SeafileDeltaOps(DeltaStorageOps):
    """Delta-Operationen über Seafile/WebDAV.

    Listing und DELETE laufen über :class:`homelab.storage_backends.seafile.SeafileObjectStorage`
    (level-weise, ``Depth: 1``), GET/PUT über dieselbe Object-Storage-API.
    Bulk-Operationen, serverseitige Kopie, presigned URLs und Objekt-Versionierung
    gibt es nicht.
    """

    provider = "seafile"
    capabilities = SEAFILE_CAPABILITIES

    def __init__(self, bucket: str, backend: Any | None = None) -> None:
        super().__init__(bucket, backend)
        self.library = str(bucket or "").strip("/")
        if not self.library:
            raise ValueError("Seafile-Bucket (Bibliotheks-Pfad) fehlt")
        self._object_storage: Any = None
        self._config: dict[str, str] | None = None

    def _credentials(self) -> dict[str, str]:
        if self._config is None:
            config = self._resolve_backend()
            if not config.has_seafile_credentials():
                raise RuntimeError(
                    "Seafile nicht konfiguriert (Backend/Vault-Secrets fehlen)"
                )
            self._config = {
                "host": str(config.host),
                "username": str(config.username),
                "token": str(config.token),
            }
        return self._config

    def _object(self) -> Any:
        if self._object_storage is None:
            from homelab.storage_backends.seafile import SeafileObjectStorage

            cfg = self._credentials()
            self._object_storage = SeafileObjectStorage(
                host=cfg["host"],
                username=cfg["username"],
                token=cfg["token"],
                root_path=self.library,
            )
        return self._object_storage

    def list(self, prefix: str) -> list[ObjectMeta]:
        client = self._object()
        frontier = [str(prefix or "").strip("/")]
        visited: set[str] = set()
        files: list[ObjectMeta] = []
        self._count("list")
        while frontier:
            pending = [path for path in frontier if path not in visited]
            visited.update(pending)
            if not pending:
                break
            self._count("list_requests", len(pending))
            workers = max(1, min(4, len(pending)))
            results: dict[str, list[dict[str, Any]]] = {}
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {pool.submit(client.list_dir, path): path for path in pending}
                for future, path in futures.items():
                    results[path] = future.result()
            next_frontier: list[str] = []
            for path in pending:
                for entry in results.get(path, []):
                    if entry.get("is_dir"):
                        child = str(entry.get("path") or "").strip("/")
                        if child and child not in visited:
                            next_frontier.append(child)
                        continue
                    key = str(entry.get("path") or "").strip("/")
                    if not key:
                        continue
                    files.append(
                        ObjectMeta(
                            key=key,
                            last_modified=_parse_http_date(entry.get("modified")),
                            size=entry.get("size"),
                        )
                    )
            frontier = next_frontier
        self._count("objects_listed", len(files))
        return files

    def download(self, key: str, destination: Path) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        self._count("download")
        self._object().download_object(key, str(destination))

    def upload(self, key: str, data: bytes, content_type: str) -> None:
        self._count("upload")
        self._object().upload_bytes(key, data, content_type)

    def delete(self, keys: Sequence[str]) -> int:
        if not keys:
            return 0
        client = self._object()
        self._count("delete", len(keys))
        workers = max(1, min(4, len(keys)))

        def _remove(key: str) -> bool:
            try:
                return bool(client.delete_path(key))
            except Exception as e:  # noqa: BLE001  # ein Fehler darf die übrigen Löschungen nicht stoppen
                logger.warning("Seafile DELETE %s fehlgeschlagen: %s", key, e)
                return False

        with ThreadPoolExecutor(max_workers=workers) as pool:
            removed = list(pool.map(_remove, keys))
        return sum(1 for ok in removed if ok)


_OPS_CLASSES: tuple[type[DeltaStorageOps], ...] = (
    MinioDeltaOps,
    SeaweedDeltaOps,
    S3DeltaOps,
    SeafileDeltaOps,
    PostgresDeltaOps,
)
_OPS_BY_PROVIDER: dict[str, type[DeltaStorageOps]] = {
    cls.provider: cls for cls in _OPS_CLASSES
}


def get_delta_storage_ops(
    provider: str, bucket: str, backend: Any | None = None
) -> DeltaStorageOps:
    """Liefert die Ops-Implementierung für einen Provider.

    ``backend`` ist ein optionales Dataset-/Backend-Objekt (oder Mapping) mit
    den Verbindungsdaten. Ohne ``backend`` gelten die globalen Env/Vault-
    Defaults. Unbekannte Provider erhalten ein Backend mit allen Capabilities
    ``False``; die Wartungslogik entscheidet danach über ``capabilities``,
    nicht über den Namen.
    """
    cls = _OPS_BY_PROVIDER.get(provider)
    if cls is None:
        return UnsupportedDeltaOps(provider, bucket, backend)
    if backend is None:
        return cls(bucket)
    return cls(bucket, backend=backend)


def get_delta_storage_ops_for_dataset(dataset: Any) -> DeltaStorageOps:
    """Baut die Ops direkt aus einem ``homelab.Dataset``-Objekt.

    Das Dataset liefert Backend-Name, Bucket und den bereits konstruierten
    Object-Storage - dieselbe Quelle, die auch MinIO/SeaweedFS/Seafile nutzen.
    """
    config = backend_config_from_dataset(dataset)
    return get_delta_storage_ops(config.provider, config.bucket, backend=config)


def capabilities_for(
    provider: str, backend: Any | None = None
) -> StorageCapabilities:
    cls = _OPS_BY_PROVIDER.get(provider)
    if backend is not None and cls is not None:
        # Capabilities können vom Backend abhängen (z. B. S3-Opt-ins).
        return get_delta_storage_ops(provider, "", backend=backend).capabilities
    return cls.capabilities if cls is not None else UNKNOWN_CAPABILITIES


def capability_matrix() -> dict[str, dict[str, Any]]:
    """Capability-Matrix aller bekannten Backends (für Doku und Tests)."""
    return {
        provider: cls.capabilities.as_dict()
        for provider, cls in _OPS_BY_PROVIDER.items()
    }
