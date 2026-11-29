# Backward-compatible re-export. Prefer homelab.storage_backends.blob.

from homelab.storage_backends.blob import BlobStorage

__all__ = ["BlobStorage"]
