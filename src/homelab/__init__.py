# src/homelab/__init__.py
from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("homelab")
except PackageNotFoundError:
    __version__ = "0.0.0-dev"

from homelab.dataset import Dataset
from homelab.pipelines import Pipeline
from homelab.storage.factory import get_object_storage, get_storage
from homelab.storage_backends import (
    BlobStorage,
    LocalStorage,
    ObjectStorage,
    Storage,
)

__all__ = [
    "BlobStorage",
    "Dataset",
    "LocalStorage",
    "ObjectStorage",
    "Pipeline",
    "Storage",
    "__version__",
    "get_object_storage",
    "get_storage",
]
