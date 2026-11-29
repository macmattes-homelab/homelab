# File: src/homelab/env.py

from __future__ import annotations

from pathlib import Path

from homelab.connect.config.manager import (
    debug as _debug,
)
from homelab.connect.config.manager import (
    find_project_root as _manager_find_project_root,
)

# Wir nutzen die zentrale Config-Logik aus homelab.connect.config.manager
from homelab.connect.config.manager import (
    get_env as _manager_get_env,
)

# ============================================================================
# 🔹 Öffentliche ENV-API (Wrapper um manager.get_env)
# ============================================================================

def get_env(
    key: str,
    default: str | None = None,
    required: bool = False,
    vault_secret: dict[str, str] | None = None,
) -> str | None:
    """
    Öffentlicher Helper für ENV-Zugriff in homelab.

    Delegiert an homelab.connect.config.manager.get_env, damit:
    - .env automatisch aus dem Projekt-Root geladen wird
    - Vault-Fallback zentral funktioniert
    - Debug-Ausgaben konsistent sind
    """
    return _manager_get_env(key, default=default, required=required, vault_secret=vault_secret)


def get_env_bool(key: str, default: bool = False, required: bool = False) -> bool:
    """
    Liest eine boolesche Umgebungsvariable und wertet sie aus.

    Akzeptierte True-Werte:  'true', '1', 'yes', 'on'
    Akzeptierte False-Werte: 'false', '0', 'no', 'off'
    """
    raw = get_env(key, default=None, required=required)
    if raw is None:
        return default

    val = str(raw).strip().lower()
    if val in ("true", "1", "yes", "on"):
        return True
    if val in ("false", "0", "no", "off"):
        return False

    raise ValueError(f"[get_env_bool] ⚠️ Ungültiger bool-Wert für '{key}': '{raw}'")


# ============================================================================
# 🔹 Projekt-Root & Cache-Basis (.cache im aktuellen Repo)
# ============================================================================

def find_project_root() -> Path:
    """
    Liefert das Projekt-Root (Verzeichnis mit pyproject.toml).

    Delegiert an homelab.connect.config.manager.find_project_root,
    damit überall dieselbe Logik verwendet wird.
    """
    return _manager_find_project_root()


def get_project_cache_dir(subpath: str | None = None) -> Path:
    """
    Liefert das projektlokale Cache-Verzeichnis:

        <project_root>/.cache[/<subpath>]

    - Standard: <repo>/.cache
    - Override möglich über HOMELAB_DATASET_CACHE_PATH (z.B. absoluter Pfad)

    Beispiel:
        get_project_cache_dir()                → <repo>/.cache
        get_project_cache_dir("Lanxess")       → <repo>/.cache/Lanxess
        get_project_cache_dir("tmp/staging")   → <repo>/.cache/tmp/staging
    """
    try:
        project_root = find_project_root()
    except Exception as e:  # noqa: BLE001  # find_project_root kann beliebig fehlschlagen, Fallback wird geloggt
        _debug(f"⚠️ find_project_root() fehlgeschlagen, fallback cwd(): {e}")
        project_root = Path.cwd().resolve()

    # Default: <repo>/.cache
    base_default = project_root / ".cache"

    # Optional override via ENV (z.B. für spezielle Deployments)
    cache_base_str = get_env("HOMELAB_DATASET_CACHE_PATH", str(base_default))
    cache_base = Path(cache_base_str).expanduser()

    if subpath:
        cache_base = cache_base / subpath

    cache_base.mkdir(parents=True, exist_ok=True)
    return cache_base


# ============================================================================
# 🔹 Dataset Pfade
# ============================================================================

def get_dataset_cache_path(dataset_name: str, branch: str) -> Path:
    """
    Liefert den lokalen Cache-Pfad für ein bestimmtes Dataset im aktuellen Repo.

    Beispiel:
        homelab/.cache/Lanxess/Example/test_table/main/files

    Die Funktion sucht automatisch das aktuelle Projektverzeichnis,
    indem sie von dieser Datei ausgehend bis zur ersten Ebene mit `.git`
    oder `pyproject.toml` nach oben läuft.
    """
    # Projektwurzel finden
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / ".git").exists() or (parent / "pyproject.toml").exists():
            repo_root = parent
            break
    else:
        repo_root = Path.cwd()

    cache_root = repo_root / ".cache"
    dataset_path = cache_root / dataset_name.strip("/") / branch
    dataset_path.mkdir(parents=True, exist_ok=True)
    return dataset_path
