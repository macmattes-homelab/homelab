# File: homelab/util.py

import subprocess
from pathlib import Path
from typing import Any

from homelab.env import find_project_root, get_env
from homelab.storage.factory import get_object_storage


def get_branch() -> str:
    """
    Bestimmt den aktuellen Branch-Namen.

    Die Reihenfolge der Ermittlung:
      1. ENV: HOMELAB_GIT_BRANCH, HOMELAB_CI_SOURCE_BRANCH, HOMELAB_CI_BRANCH
      2. Git: `git rev-parse --abbrev-ref HEAD`
      3. Fallback: "main"

    Returns:
        str: Name des Branches.

    Examples:
        >>> import os
        >>> os.environ['HOMELAB_GIT_BRANCH'] = 'feature-xyz'
        >>> get_branch()
        'feature-xyz'

        >>> os.environ.pop('HOMELAB_GIT_BRANCH', None)
        >>> # im Git-Repo auf Branch 'dev' gewechselt
        >>> get_branch()
        'dev'
    """
    # 1) ENV-Variablen prüfen
    env_branch = (
        get_env("HOMELAB_GIT_BRANCH")
        or get_env("HOMELAB_CI_SOURCE_BRANCH")
        or get_env("HOMELAB_CI_BRANCH")
    )
    if env_branch:
        return env_branch

    # 2) Git-Command ausführen
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],  # git bewusst aus PATH
            capture_output=True,
            text=True,
            check=True,
        )
        return result.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        # 3) Fallback
        return "main"


def find_git_root(start_path: Path) -> Path:
    """
    Sucht rekursiv ab `start_path` nach dem obersten Verzeichnis, das ein `.git`-Unterverzeichnis enthält.

    Args:
        start_path (Path): Startpunkt für die Suche.

    Returns:
        Path: Pfad zum Git-Root-Verzeichnis.

    Raises:
        FileNotFoundError: Wenn kein `.git`-Ordner gefunden wird.

    Examples:
        >>> find_git_root(Path('/home/user/project/subfolder'))
        Path('/home/user/project')
    """
    current = start_path.resolve()
    for parent in [current, *list(current.parents)]:
        if (parent / ".git").is_dir():
            return parent
    raise FileNotFoundError(f"Kein .git-Verzeichnis im Pfadbaum von {start_path} gefunden.")


def get_bucket() -> str | None:
    """
    Liest den MinIO-Bucket-Namen aus der ENV oder per Vault-Fallback.

    Env-Variable: HOMELAB_MINIO_BUCKET
    Vault-Pfad: 'secret/data/minio/dev', Key: 'bucket'

    Returns:
        Optional[str]: Name des Buckets oder None, wenn nicht gesetzt.

    Examples:
        >>> import os
        >>> os.environ['HOMELAB_MINIO_BUCKET'] = 'my-bucket'
        >>> get_bucket()
        'my-bucket'
    """
    return get_env("HOMELAB_MINIO_BUCKET")


def get_endpoint() -> str | None:
    """
    Liest den MinIO-Endpoint aus der ENV oder per Vault-Fallback.

    Env-Variable: HOMELAB_MINIO_ENDPOINT
    Vault-Pfad: 'secret/data/minio/dev', Key: 'endpoint'

    Returns:
        Optional[str]: Endpoint-URL oder None, wenn nicht gesetzt.

    Examples:
        >>> os.environ['HOMELAB_MINIO_ENDPOINT'] = 'https://minio.example.com'
        >>> get_endpoint()
        'https://minio.example.com'
    """
    return get_env(
        "HOMELAB_MINIO_ENDPOINT"
    )


def get_mode() -> str:
    """
    Liest den Standard-Dataset-Schreibmodus ('overwrite' oder 'append') aus der ENV.

    Env-Variable: HOMELAB_DATASET_MODE

    Returns:
        str: Schreibmodus, Default 'overwrite'.

    Examples:
        >>> os.environ['HOMELAB_DATASET_MODE'] = 'append'
        >>> get_mode()
        'append'
    """
    return get_env("HOMELAB_DATASET_MODE", default="overwrite")  # type: ignore[return-value]


def configure_branch_defaults(
    path: str,
    branch: str | None = None,
    *,
    mode: str | None = None,
    vacuum_retention_hours: int | None = None,
    **extra_defaults: Any,
) -> None:
    """
    Speichert branch-spezifische Default-Einstellungen in der Metadaten-Datei.

    Args:
        path (str): Dataset-Pfad.
        branch (Optional[str]): Branch-Name, Default aktueller Git-Branch.
        mode (Optional[str]): Schreibmodus: 'overwrite' oder 'append'.
        vacuum_retention_hours (Optional[int]): Stunden für automatisches Vacuum.
        **extra_defaults: Beliebige weitere Default-Parameter.

    Examples:
        # Nur Modus setzen:
        >>> configure_branch_defaults("sales", mode="append")

        # Modus und Vacuum-Intervall setzen:
        >>> configure_branch_defaults("sales", vacuum_retention_hours=48)

        # Beliebige Zusatz-Defaults:
        >>> configure_branch_defaults("sales", extra_option=123)
    """
    # Lazy-Import gegen Zyklen
    from homelab.dataset import Dataset

    ds = Dataset(dataset=path, branch=branch)
    defaults: dict[str, Any] = {}
    if mode is not None:
        defaults["delta_write_mode"] = mode
    if vacuum_retention_hours is not None:
        defaults["vacuum_retention_hours"] = vacuum_retention_hours
    defaults.update(extra_defaults)
    # Bei Dataset.set_metadata_key heißt der Parameter 'section'
    ds.set_metadata_key("defaults", defaults, section="defaults")


def trigger_vacuum(
    path: str,
    branch: str | None = None,
    retention_hours: int | None = None,
) -> None:
    """
    Führt ein Delta-Vacuum auf dem Dataset-Branch durch.

    Liest `vacuum_retention_hours` aus Metadata, wenn `retention_hours` nicht übergeben wird.

    Args:
        path (str): Dataset-Pfad.
        branch (Optional[str]): Branch-Name, Default aktueller Git-Branch.
        retention_hours (Optional[int]): Stunden für Vacuum. Wenn None, Metadata-Wert verwendet.

    Raises:
        RuntimeError: Wenn Dataset-Format != 'delta'.

    Examples:
        >>> trigger_vacuum("sales", retention_hours=72)
    """
    from homelab.dataset import Dataset

    ds = Dataset(dataset=path, branch=branch)
    meta = ds.get_metadata().get("defaults", {})
    rh = retention_hours if retention_hours is not None else meta.get("vacuum_retention_hours")
    if rh is None:
        return
    if ds.format != "delta":
        raise RuntimeError(f"Vacuum nicht unterstützt für Format '{ds.format}'")
    ds.vacuum(retention_hours=rh)


def list_all_datasets() -> dict[str, list[str]]:
    """
    Listet alle Datasets und deren Branches auf, je nach Storage-Mode.

    Storage-Mode (ENV 'HOMELAB_STORAGE_MODE'):
      - local-only:   nur lokaler Cache
      - local-hybrid: Cache + Blob
      - external-only: nur Blob

    Returns:
        Dict[str, List[str]]: Mapping Dataset-Name → Liste von Branch-Namen.

    Examples:
        >>> list_all_datasets()
        {'sales': ['main', 'dev'], 'logs': ['main']}
    """
    mode = get_env("HOMELAB_STORAGE_MODE", default="local-hybrid").lower().strip()
    if mode == "hybrid":
        mode = "local-hybrid"
    elif mode in ("external", "extern-only"):
        mode = "external-only"

    result: dict[str, list[str]] = {}

    # lokal
    if mode in ("local-only", "local-hybrid"):
        try:
            cache_root = find_project_root() / ".cache"
        except Exception:  # noqa: BLE001  # Fallback auf cwd, wenn Projekt-Root nicht bestimmbar
            cache_root = Path.cwd() / ".cache"
        if cache_root.exists():
            for ds_dir in cache_root.iterdir():
                if not ds_dir.is_dir():
                    continue
                branches: list[str] = []
                for br_dir in ds_dir.iterdir():
                    if (br_dir / "_metadata.json").is_file():
                        branches.append(br_dir.name)
                if branches:
                    result[ds_dir.name] = branches

    # remote
    if mode in ("local-hybrid", "external-only"):
        object_storage = get_object_storage()
        for key in object_storage.list_objects(""):
            if key.endswith("/_metadata.json"):
                ds_name, br_name = key.split("/")[:2]
                result.setdefault(ds_name, [])
                if br_name not in result[ds_name]:
                    result[ds_name].append(br_name)

    return result


def list_binary_dataset(
    path: str,
    branch: str | None = None,
) -> list[str]:
    """
    Listet alle Dateien in einem Binary-Dataset-Branch auf.

    Args:
        path (str): Dataset-Pfad.
        branch (Optional[str]): Branch-Name, Default aktueller Git-Branch.

    Returns:
        List[str]: Relativer Dateilist.

    Examples:
        >>> list_binary_dataset("photos", branch="2025-04-01")
        ['img1.jpg', 'subdir/img2.png']
    """
    from homelab.dataset import Dataset

    ds = Dataset(dataset=path, branch=branch, fmt="binary")
    return ds.list_files()
