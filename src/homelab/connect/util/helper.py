import os

from homelab.connect.config.constants import DEFAULT_VAULT_ENDPOINT
from homelab.connect.config.manager import debug, get_env
from homelab.connect.vault.auth import ensure_login
from homelab.connect.vault.client import VaultClient

__all__ = ["get_branch", "get_bucket", "get_env", "load_minio_credentials"]


def get_branch() -> str:
    """Bestimmt den aktuellen Branch (delegiert an homelab.util.get_branch)."""
    # Lazy-Import: homelab.util hängt über storage.factory → minio.client
    # wieder von diesem Modul ab (Zirkelimport vermeiden).
    from homelab.util import get_branch as _get_branch

    return _get_branch()


def get_bucket() -> str | None:
    """Liest den MinIO-Bucket (delegiert an homelab.util.get_bucket)."""
    from homelab.util import get_bucket as _get_bucket

    return _get_bucket()

# ===============================================================
# Shared Credential Loader for MinIO via ENV or Vault
# ===============================================================


def load_minio_credentials(get_env) -> dict[str, str]:
    """
    Lädt MinIO-Zugangsdaten aus ENV oder Vault.
    Priorität:
      1. ENV-Variablen (höchste)
      2. Vault-Secret (Pfad z. B. secret/data/homelab/dev)
    Erwartete Felder im Vault-Secret:
      access_key, secret_key, endpoint, bucket
    Rückgabe:
      {
        "access_key": ...,
        "secret_key": ...,
        "endpoint":   ...,
        "bucket":     ...
      }
    """
    creds = {
        "access_key": get_env("HOMELAB_MINIO_ACCESS_KEY"),
        "secret_key": get_env("HOMELAB_MINIO_SECRET_KEY"),
        "endpoint":   get_env("HOMELAB_MINIO_ENDPOINT"),
        "bucket":     get_env("HOMELAB_MINIO_BUCKET"),
    }

    # Wenn alles aus ENV vorhanden → fertig
    if all(creds.values()):
        return creds

    # Vault-Pfad (Standard: dev-Pfad)
    secret_path = get_env("HOMELAB_MINIO_SECRET_PATH", "secret/data/homelab/dev")

    try:
        addr = get_env("HOMELAB_VAULT_ENDPOINT", DEFAULT_VAULT_ENDPOINT)
        token = os.getenv("HOMELAB_VAULT_TOKEN")
        if not token:
            token = ensure_login()
            if token:
                os.environ["HOMELAB_VAULT_TOKEN"] = token

        vault = VaultClient(addr, token)
        data = vault.get_secret(secret_path) or {}

        # Fehlende Felder ergänzen
        for key, value in creds.items():
            if not value:
                creds[key] = data.get(key, "")

    except Exception as e:  # noqa: BLE001  # Best-Effort-Vault-Fallback, Fehler wird geloggt
        debug(f"[minio-loader] ⚠️ Vault-Fallback fehlgeschlagen: {e}")

    return creds
