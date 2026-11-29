# Backward-compatible re-export. Prefer homelab.storage_backends.object_base.

from homelab.storage_backends.object_base import ObjectStorage

__all__ = ["ObjectStorage"]
