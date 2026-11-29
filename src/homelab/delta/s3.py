"""Generischer S3-Zugang für die Delta-Wartung.

Die Delta-Wartung nutzt dieselben Credentials wie der homelab-Kern. Primärquelle
ist das Backend-/Dataset-Objekt (siehe :mod:`homelab.delta.storage`). Die
``HOMELAB_S3_*``-Environment-/Vault-Keys sind nur der globale Default/Fallback
für Felder, die das Backend nicht selbst mitbringt.

Secrets werden weder geloggt noch in Fehlermeldungen ausgegeben.
"""

from __future__ import annotations

import logging
from typing import Any

from homelab.env import get_env

logger = logging.getLogger(__name__)

# Keys entsprechen dem homelab-Kern (homelab.connect.s3.client.S3Client).
S3_ENV_KEYS = {
    "endpoint": "HOMELAB_S3_ENDPOINT",
    "access_key": "HOMELAB_S3_ACCESS_KEY",
    "secret_key": "HOMELAB_S3_SECRET_KEY",
    "bucket": "HOMELAB_S3_BUCKET",
    "region": "HOMELAB_S3_REGION",
    "addressing_style": "HOMELAB_S3_ADDRESSING_STYLE",
    # Optionale Capabilities: nur aktiv, wenn explizit konfiguriert.
    "presigned_urls": "HOMELAB_S3_PRESIGNED_URLS",
    "object_versioning": "HOMELAB_S3_OBJECT_VERSIONING",
}

_DEFAULT_REGION = "us-east-1"
_DEFAULT_ADDRESSING_STYLE = "auto"


def get_s3_config() -> dict[str, str | None]:
    """Löst die S3-Konfiguration aus Environment/Vault auf."""
    return {name: get_env(key) for name, key in S3_ENV_KEYS.items()}


def as_bool(value: str | bool | None, default: bool = False) -> bool:
    """Interpretiert die in Env/Backend üblichen Bool-Schreibweisen."""
    if value is None or str(value).strip() == "":
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def resolve_bucket(bucket: str | None, config: dict[str, Any]) -> str:
    resolved = str(bucket or config.get("bucket") or "").strip()
    if not resolved:
        raise RuntimeError("S3 nicht konfiguriert (Bucket fehlt)")
    return resolved


def s3_client(
    bucket: str | None = None,
    config: dict[str, Any] | None = None,
) -> Any:
    """Erzeugt einen boto3-S3-Client für den konfigurierten Endpunkt.

    ``config`` ist ein bereits aufgelöstes Mapping (z. B. aus einem
    Dataset-Backend). Ohne ``config`` werden die globalen
    ``HOMELAB_S3_*``-Defaults verwendet - das ist nur noch der Fallback.

    Der Client wird bewusst pro Aufruf erzeugt: boto3-Clients sind günstig und
    nicht thread-safe; die Delta-Wartung läuft in Worker-Threads.
    """
    if config is None:
        config = get_s3_config()
    access_key = (config.get("access_key") or "").strip()
    secret_key = (config.get("secret_key") or "").strip()
    if not access_key or not secret_key:
        raise RuntimeError(
            "S3 nicht konfiguriert (Backend-Config bzw. "
            "HOMELAB_S3_ACCESS_KEY/HOMELAB_S3_SECRET_KEY fehlen)"
        )

    resolved_bucket = resolve_bucket(bucket, config)
    endpoint = (config.get("endpoint") or "").strip()
    region = (config.get("region") or "").strip() or _DEFAULT_REGION
    addressing_style = (
        (config.get("addressing_style") or "").strip() or _DEFAULT_ADDRESSING_STYLE
    )

    try:
        import boto3
        from botocore.client import Config
    except ImportError as e:  # pragma: no cover - boto3 kommt mit dem Paket
        raise RuntimeError("boto3 nicht installiert") from e

    kwargs: dict[str, Any] = {
        "service_name": "s3",
        "aws_access_key_id": access_key,
        "aws_secret_access_key": secret_key,
        "region_name": region,
        "config": Config(
            signature_version="s3v4",
            s3={"addressing_style": addressing_style},
        ),
    }
    if endpoint:
        kwargs["endpoint_url"] = endpoint

    client = boto3.client(**kwargs)
    # bucket bleibt am Client für Aufrufer, die ihn nicht erneut übergeben.
    client._homelab_bucket = resolved_bucket  # type: ignore[attr-defined]
    return client
