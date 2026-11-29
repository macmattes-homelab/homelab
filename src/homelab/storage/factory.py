# File: homelab/storage/factory.py

from homelab.env import get_env
from homelab.storage_backends import (
    BlobStorage,
    LocalStorage,
    ObjectStorage,
    PostgresStorage,
    S3Storage,
    SeafileObjectStorage,
    SeaweedFSObjectStorage,
    Storage,
)

# Backend-Namen, die auf dasselbe Ziel zeigen
_BLOB_BACKENDS = ("minio", "s3", "blob")
_SQL_BACKENDS = ("postgres", "sql")


def resolve_backend(backend: str | None = None) -> str:
    """Ermittelt das Storage-Backend.

    Mit ``backend`` wird der übergebene Wert normalisiert zurückgegeben
    (Per-Dataset-Override). Ohne Angabe wird wie bisher aus ENV aufgelöst,
    mit Default ``'minio'``.
    """
    if backend:
        return backend.lower().strip()
    return (
        get_env("HOMELAB_STORAGE_BACKEND")
        or get_env("HOMELAB_OBJECT_STORAGE_BACKEND")
        or "minio"
    ).lower().strip()


def _resolve_backend() -> str:
    """Rückwärtskompatibler Alias für resolve_backend() ohne Override."""
    return resolve_backend(None)


def is_sql_backend(backend: str | None = None) -> bool:
    """True, wenn das Backend den direkten SQL-/Postgres-Storage meint."""
    return resolve_backend(backend) in _SQL_BACKENDS


def use_blob_storage(backend: str | None = None, bucket: str | None = None) -> bool:
    """
    Entscheidet, ob das Blob-Storage-Backend (z.B. MinIO/S3) verwendet werden soll.

    Blob-Storage ist aktiviert, wenn das (aufgelöste) Backend auf
    "minio"/"s3"/"blob" steht und die benötigten Credentials verfügbar sind.

    Args:
        backend (str | None): Optionaler Backend-Override (sonst ENV).
        bucket (str | None): Optionaler Per-Dataset-Bucket-Override.

    Returns:
        bool: True, wenn Blob-Storage erlaubt ist, False sonst.
    """

    resolved = resolve_backend(backend)
    if resolved not in _BLOB_BACKENDS:
        return False
    return object_storage_available(resolved, bucket=bucket)


def object_storage_available(backend: str, bucket: str | None = None) -> bool:
    """True, wenn die für ``backend`` nötige Konfiguration verfügbar ist.

    Ist ``bucket`` gesetzt, wird dieser für die Bucket-Prüfung verwendet
    (Per-Dataset-Override) statt des ENV-Buckets. Seafile hat keinen Bucket
    im S3-Sinne und verwendet weiter die ENV-Konfiguration.
    """
    backend = backend.lower().strip()
    if backend in ("minio", "blob"):
        endpoint = get_env("HOMELAB_MINIO_ENDPOINT")
        access_key = get_env("HOMELAB_MINIO_ACCESS_KEY")
        secret_key = get_env("HOMELAB_MINIO_SECRET_KEY")
        resolved_bucket = bucket or get_env("HOMELAB_MINIO_BUCKET")
        return all([endpoint, access_key, secret_key, resolved_bucket])
    if backend == "s3":
        access_key = get_env("HOMELAB_S3_ACCESS_KEY")
        secret_key = get_env("HOMELAB_S3_SECRET_KEY")
        resolved_bucket = bucket or get_env("HOMELAB_S3_BUCKET")
        return all([access_key, secret_key, resolved_bucket])
    if backend in ("seaweedfs",):
        endpoint = get_env("HOMELAB_SEAWEEDFS_ENDPOINT")
        access_key = get_env("HOMELAB_SEAWEEDFS_ACCESS_KEY")
        secret_key = get_env("HOMELAB_SEAWEEDFS_SECRET_KEY")
        resolved_bucket = bucket or get_env("HOMELAB_SEAWEEDFS_BUCKET")
        return all([endpoint, access_key, secret_key, resolved_bucket])

    if backend in ("seafile", "webdav"):
        host = get_env("HOMELAB_SEAFILE_HOST")
        username = get_env("HOMELAB_SEAFILE_USERNAME")
        token = get_env("HOMELAB_SEAFILE_TOKEN")
        return all([host, username, token])

    if backend in ("postgres", "sql"):
        from homelab.connect.postgres.client import postgres_available

        return postgres_available()

    return False


def get_storage(backend: str | None = None, bucket: str | None = None) -> Storage:
    """
    Factory-Methode: Gibt das richtige Storage-Backend zurück.

    Entscheidet anhand des (optional überschriebenen) Backends und der ENV-Flags,
    ob:
      - S3Storage() (AWS S3 / S3-kompatibel via boto3)
      - PostgresStorage() (direkter SQL-Storage-Marker)
      - BlobStorage() (MinIO via minio SDK)
      - LocalStorage() (lokaler Cache)

    Args:
        backend (str | None): Optionaler Backend-Override (sonst ENV).
        bucket (str | None): Optionaler Per-Dataset-Bucket-Override.

    Returns:
        Storage: Instanz von S3Storage, PostgresStorage, BlobStorage oder LocalStorage.
    """
    resolved = resolve_backend(backend)
    if resolved == "s3" and object_storage_available(resolved, bucket=bucket):
        return S3Storage(bucket=bucket)
    if resolved in _SQL_BACKENDS and object_storage_available(resolved, bucket=bucket):
        return PostgresStorage(bucket=bucket)
    StorageCls: type[Storage] = (
        BlobStorage if use_blob_storage(resolved, bucket=bucket) else LocalStorage
    )
    if StorageCls is BlobStorage:
        return BlobStorage(bucket=bucket)
    return StorageCls()


def get_object_storage(
    backend: str | None = None, bucket: str | None = None
) -> ObjectStorage:
    resolved = resolve_backend(backend)
    if not object_storage_available(resolved, bucket=bucket):
        raise ValueError(
            f"Object-Storage Backend '{resolved}' ist nicht konfiguriert."
        )
    if resolved in _SQL_BACKENDS:
        raise ValueError(
            "Direkter SQL-Storage ('postgres') hat keinen Object-Storage. "
            "Nutze Dataset(..., fmt='sql')."
        )
    if resolved in ("seafile", "webdav"):
        return SeafileObjectStorage(bucket=bucket)
    if resolved == "seaweedfs":
        return SeaweedFSObjectStorage(bucket=bucket)
    if resolved == "s3":
        return S3Storage(bucket=bucket)
    return BlobStorage(bucket=bucket)
