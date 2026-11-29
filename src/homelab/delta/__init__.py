"""Delta-Storage und -Wartung als Teil des homelab-Basispakets.

Öffentliche API für Apps und Frontend:

* Capabilities/Ops: :class:`StorageCapabilities`, :class:`DeltaStorageOps`,
  :func:`get_delta_storage_ops`, :func:`get_delta_storage_ops_for_dataset`
* Backend-Konfiguration: :class:`StorageBackendConfig`,
  :func:`resolve_backend_config`, :func:`backend_config_from_dataset`
* Wartung: :func:`delta_maintenance_info`, :func:`create_delta_checkpoint`,
  :func:`delete_delta_versions`, :func:`vacuum_delta`
"""

from __future__ import annotations

from homelab.delta.maintenance import (
    DEFAULT_LOG_RETENTION_HOURS,
    DELTA_LOG_DIR,
    create_delta_checkpoint,
    delete_delta_versions,
    delta_maintenance_info,
    vacuum_delta,
)
from homelab.delta.s3 import (
    S3_ENV_KEYS,
    as_bool,
    get_s3_config,
    resolve_bucket,
    s3_client,
)
from homelab.delta.storage import (
    MINIO_CAPABILITIES,
    POSTGRES_CAPABILITIES,
    S3_CAPABILITIES,
    SEAFILE_CAPABILITIES,
    SEAWEEDFS_CAPABILITIES,
    UNKNOWN_CAPABILITIES,
    DeltaStorageOps,
    MinioDeltaOps,
    ObjectMeta,
    PostgresDeltaOps,
    S3DeltaOps,
    SeafileDeltaOps,
    SeaweedDeltaOps,
    StorageBackendConfig,
    StorageCapabilities,
    UnsupportedDeltaOps,
    backend_config_from_backend,
    backend_config_from_dataset,
    capabilities_for,
    capability_matrix,
    get_delta_storage_ops,
    get_delta_storage_ops_for_dataset,
    resolve_backend_config,
)

__all__ = [
    "DEFAULT_LOG_RETENTION_HOURS",
    "DELTA_LOG_DIR",
    "MINIO_CAPABILITIES",
    "POSTGRES_CAPABILITIES",
    "S3_CAPABILITIES",
    "S3_ENV_KEYS",
    "SEAFILE_CAPABILITIES",
    "SEAWEEDFS_CAPABILITIES",
    "UNKNOWN_CAPABILITIES",
    "DeltaStorageOps",
    "MinioDeltaOps",
    "ObjectMeta",
    "PostgresDeltaOps",
    "S3DeltaOps",
    "SeafileDeltaOps",
    "SeaweedDeltaOps",
    "StorageBackendConfig",
    "StorageCapabilities",
    "UnsupportedDeltaOps",
    "as_bool",
    "backend_config_from_backend",
    "backend_config_from_dataset",
    "capabilities_for",
    "capability_matrix",
    "create_delta_checkpoint",
    "delete_delta_versions",
    "delta_maintenance_info",
    "get_delta_storage_ops",
    "get_delta_storage_ops_for_dataset",
    "get_s3_config",
    "resolve_backend_config",
    "resolve_bucket",
    "s3_client",
    "vacuum_delta",
]
