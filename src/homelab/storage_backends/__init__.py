from __future__ import annotations

from .base import Storage
from .blob import BlobStorage
from .local import LocalStorage
from .object_base import ObjectStorage
from .postgres import PostgresStorage
from .s3 import S3Storage
from .seafile import SeafileObjectStorage
from .seaweedfs import SeaweedFSObjectStorage

__all__ = [
    "BlobStorage",
    "LocalStorage",
    "ObjectStorage",
    "PostgresStorage",
    "S3Storage",
    "SeafileObjectStorage",
    "SeaweedFSObjectStorage",
    "Storage",
]
