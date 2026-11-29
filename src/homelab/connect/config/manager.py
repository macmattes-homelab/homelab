# homelab/connect/config/manager.py
"""
Homelab Config Manager:
- Lädt .env automatisch aus dem Projekt-Root (neben pyproject.toml)
- Funktioniert auch bei installiertem Package (site-packages)
- Gibt Debug-Ausgaben zur Nachvollziehbarkeit
- Unterstützt optional Vault-Fallback über HOMELAB_VAULT_ENABLED
"""

import os
import sys
from pathlib import Path

from homelab.connect.config.constants import (
    DEFAULT_VAULT_ENDPOINT,
    DEFAULT_VAULT_SECRET_PATH,
)

# ================================================================
# Debug-Helper
# ================================================================
_DEBUG_ENABLED = os.getenv("HOMELAB_DEBUG", "").lower() in ("1", "true", "yes", "on")


def debug(msg: str) -> None:
    """Konsistente Debug-Ausgabe auf stderr (optional)."""
    if not _DEBUG_ENABLED:
        return
    print(f"[manager-debug] {msg}", file=sys.stderr)


# ================================================================
# Projekt-Root finden
# ================================================================
def find_project_root() -> Path:
    """Finde das Projekt-Root, bevorzugt vom aktuellen Projekt aus."""
    override = os.getenv("HOMELAB_PROJECT_ROOT")
    if override:
        return Path(override).expanduser().resolve()

    cwd = Path.cwd().resolve()
    for parent in [cwd, *cwd.parents]:
        if (parent / "pyproject.toml").exists():
            debug(f"✅ pyproject.toml gefunden unter: {parent}")
            return parent

    here = Path(__file__).resolve()
    debug(f"__file__ = {here}")
    for parent in here.parents:
        debug(f"prüfe {parent}")
        if (parent / "pyproject.toml").exists():
            debug(f"✅ pyproject.toml gefunden unter: {parent}")
            return parent

    debug("❌ keine pyproject.toml gefunden → fallback cwd()")
    return cwd


# ================================================================
# .env automatisch laden
# ================================================================
try:
    from dotenv import load_dotenv
except ImportError:
    debug("⚠️ python-dotenv nicht installiert – .env wird ignoriert")
    load_dotenv = None

if load_dotenv:
    project_root = find_project_root()
    env_path = project_root / ".env"
    debug(f"erwarte .env unter: {env_path}")

    if env_path.exists():
        load_dotenv(env_path, override=True)
        debug(f"✅ .env geladen aus {env_path}")
    else:
        debug(f"❌ .env nicht gefunden unter {env_path}")
        for p in project_root.iterdir():
            debug(f"inhalt: {p}")
else:
    debug("❌ dotenv konnte nicht importiert werden")


# ================================================================
# Environment-Zugriff mit generischem Vault-Fallback
# ================================================================
def get_env(key: str, default=None, required=False, vault_secret: dict | None = None) -> str | None:
    """
    Liest eine Umgebungsvariable, optional mit Vault-Fallback.
    - Standard: nutzt HOMELAB_VAULT_SECRET_PATH (z. B. secret/data/homelab/dev)
      und sucht dort nach dem Keynamen selbst (z. B. HOMELAB_MINIO_ENDPOINT).
    - Optional: vault_secret={"path": "...", "key": "..."} erlaubt explizites Überschreiben.
    """

    value = os.getenv(key)
    debug(f"get_env({key}) → {value}")

    vault_enabled = os.getenv("HOMELAB_VAULT_ENABLED", "true").lower() in ("1", "true", "yes")
    default_path = os.getenv("HOMELAB_VAULT_SECRET_PATH", DEFAULT_VAULT_SECRET_PATH)

    if (not value) and vault_enabled:
        try:
            from homelab.connect.vault.auth import ensure_login
            from homelab.connect.vault.client import VaultClient
            debug("Vault-Module importiert.")
        except ImportError as e:
            debug(f"⚠️ Vault-Fallback nicht möglich für {key}: {e}")
        else:
            addr = os.getenv("HOMELAB_VAULT_ENDPOINT", DEFAULT_VAULT_ENDPOINT)
            token = os.getenv("HOMELAB_VAULT_TOKEN")
            if not token:
                token = ensure_login()
                if token:
                    os.environ["HOMELAB_VAULT_TOKEN"] = token
                    debug("Vault-Token erhalten.")
                else:
                    debug("⚠️ Vault-Login fehlgeschlagen oder nicht verfuegbar.")

            if addr and token:
                try:
                    vault = VaultClient(addr, token)

                    # → Wenn vault_secret angegeben: Vorrang
                    secret_path = vault_secret.get("path") if vault_secret else default_path
                    secret_key = vault_secret.get("key") if vault_secret else key
                    debug(f"Vault secret path={secret_path}, key={secret_key}")

                    # Wenn explizit Key angegeben → gezielt abrufen
                    value = vault.get_secret(secret_path, secret_key)
                    # debug(f"Vault direct {secret_path}:{secret_key} → {repr(value)}")

                    def _safe_val_preview(val: str | None) -> str:
                        if not val:
                            return "None"
                        if len(val) <= 6:
                            return "***"
                        # Zeigt nur Anfang + Ende für Debugzwecke
                        return f"{val[:4]}…{val[-3:]}"

                    debug(f"Vault direct {secret_path}:{secret_key} → '{_safe_val_preview(value)}'")

                    # Falls Rückgabe ein Dict (KVv2 full response), Daten extrahieren
                    if isinstance(value, dict):
                        # eventuell doppelt verschachtelt
                        data = value.get("data", value)
                        if isinstance(data, dict) and "data" in data:
                            data = data["data"]
                        for k, v in data.items():
                            if k.lower() == secret_key.lower():
                                value = v
                                debug(f"Vault entpackt: {k} → {bool(value)}")
                                break

                    # Wenn kein Treffer → gesamten Datensatz prüfen (generisch)
                    if not isinstance(value, (str, bytes)) or not value:
                        raw = vault.get_secret(secret_path)
                        if isinstance(raw, dict):
                            data = raw.get("data", raw)
                            data = data.get("data", data)
                            for k, v in data.items():
                                if k.lower() == key.lower():
                                    value = v
                                    debug(f"Vault generisch gefunden: {k} → {bool(value)}")
                                    break


                except Exception as e:  # noqa: BLE001  # Best-Effort-Vault-Fallback, Fehler wird geloggt
                    debug(f"⚠️ Vault-Fallback fehlgeschlagen für {key}: {e}")

    if not value:
        value = default

    if required and not value:
        raise OSError(f"⚠️ Umgebungsvariable '{key}' fehlt!")

    return value


def load_vault_env(overwrite: bool = False) -> dict:
    """
    Lädt alle Keys aus HOMELAB_VAULT_SECRET_PATH in die Umgebung,
    damit nachgelagerter Code direkt auf os.environ zugreifen kann.
    """
    vault_enabled = os.getenv("HOMELAB_VAULT_ENABLED", "true").lower() in ("1", "true", "yes")
    if not vault_enabled:
        return {}

    secret_path = os.getenv("HOMELAB_VAULT_SECRET_PATH", DEFAULT_VAULT_SECRET_PATH)
    addr = os.getenv("HOMELAB_VAULT_ENDPOINT", DEFAULT_VAULT_ENDPOINT)
    token = os.getenv("HOMELAB_VAULT_TOKEN")
    if not token:
        try:
            from homelab.connect.vault.auth import ensure_login
            token = ensure_login()
            if token:
                os.environ["HOMELAB_VAULT_TOKEN"] = token
        except Exception as exc:  # noqa: BLE001  # Vault-Login ist optionaler Fallback, Fehler wird geloggt
            debug(f"⚠️ Vault-Login fehlgeschlagen: {exc}")
            return {}

    if not token:
        debug("⚠️ Kein Vault-Token verfügbar, preload übersprungen.")
        return {}

    try:
        from homelab.connect.vault.client import VaultClient

        vault = VaultClient(addr, token)
        data = vault.get_secret(secret_path)
        if not isinstance(data, dict):
            return {}

        for key, value in data.items():
            if value is None:
                continue
            if overwrite or os.getenv(key) is None:
                os.environ[key] = str(value)
        debug(f"✅ Vault preload: {len(data)} keys geladen")
        return data
    except Exception as exc:  # noqa: BLE001  # Vault-Preload ist optionaler Fallback, Fehler wird geloggt
        debug(f"⚠️ Vault preload fehlgeschlagen: {exc}")
        return {}


def load_env(overwrite: bool = False, vault: bool = True) -> dict:
    """
    Lädt Umgebungsvariablen konsistent: .env ist beim Import bereits geladen.
    Optional werden zusätzlich Vault-Secrets in die ENV geschrieben.
    """
    if not vault:
        return {}
    return load_vault_env(overwrite=overwrite)



# ================================================================
# Convenience Helper
# ================================================================
def get_vault_addr() -> str:
    """Liefert Vault-Endpunkt, mit Default auf example.com."""
    return get_env("HOMELAB_VAULT_ENDPOINT", default=DEFAULT_VAULT_ENDPOINT, required=True) or ""


def get_minio_endpoint() -> str:
    """Liefert MinIO-Endpunkt (ENV oder Vault)."""
    return get_env(
        "HOMELAB_MINIO_ENDPOINT"
    ) or ""


def get_minio_bucket() -> str:
    """Liefert MinIO-Bucket (ENV oder Vault)."""
    return get_env(
        "HOMELAB_MINIO_BUCKET"
    ) or ""


# ================================================================
# Debug-Zusammenfassung beim Laden
# ================================================================
debug("--------- ENV NACH LADEN ---------")
for key in ["HOMELAB_MINIO_ENDPOINT", "HOMELAB_VAULT_ENDPOINT", "HOMELAB_DATASET_BACKEND"]:
    os_val = os.getenv(key)
    debug(f"{key}={os_val}")
debug("----------------------------------")
