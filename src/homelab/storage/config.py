# File: homelab/storage/config.py

from homelab.env import get_env


def is_local_dev() -> bool:
    """
    Prüft, ob die aktuelle Umgebung eine lokale Entwicklungsumgebung ist.

    Die Funktion wertet die Umgebungsvariable 'CI' aus:
      - Wenn CI="true", wird angenommen, dass es sich um eine CI/CD-Pipeline handelt.
      - Andernfalls (CI unset oder != "true") gilt es als lokale Entwicklung.

    Returns:
        bool: True, wenn nicht in CI, False sonst.

    Examples:
        >>> import os
        >>> os.environ.pop('CI', None)
        >>> is_local_dev()
        True

        >>> os.environ['CI'] = 'true'
        >>> is_local_dev()
        False
    """
    ci_val = get_env("CI", default="")
    return (ci_val or "").lower() != "true"


def use_blob_storage() -> bool:
    """
    Steuert, ob das Blob-Storage-Backend (z.B. MinIO) verwendet werden darf.

    Blob-Storage ist aktiviert, wenn das Backend auf "minio" steht
    und die benötigten Credentials verfügbar sind.

    Returns:
        bool: True, wenn Blob-Storage aktiviert ist, False wenn deaktiviert.

    """
    backend = (
        get_env("HOMELAB_STORAGE_BACKEND")
        or get_env("HOMELAB_OBJECT_STORAGE_BACKEND")
        or "minio"
    ).lower().strip()
    if backend not in ("minio", "s3", "blob"):
        return False

    endpoint = get_env("HOMELAB_MINIO_ENDPOINT")
    access_key = get_env("HOMELAB_MINIO_ACCESS_KEY")
    secret_key = get_env("HOMELAB_MINIO_SECRET_KEY")
    bucket = get_env("HOMELAB_MINIO_BUCKET")
    return all([endpoint, access_key, secret_key, bucket])
