# Backward-compatible re-export. Prefer homelab.storage_backends.base.

from homelab.storage_backends.base import Storage

__all__ = ["Storage"]
