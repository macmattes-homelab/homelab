# Backward-compatible re-export. Prefer homelab.storage_backends.local.

from homelab.storage_backends.local import LocalStorage

__all__ = ["LocalStorage"]
