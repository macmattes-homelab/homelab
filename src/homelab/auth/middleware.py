from __future__ import annotations

import logging
from dataclasses import dataclass

from homelab.auth.settings import init_db, upsert_user
from homelab.auth.user import AutheliaUser, extract_user_from_headers

logger = logging.getLogger(__name__)

INITIALIZED = False


def ensure_auth_db() -> None:
    global INITIALIZED
    if not INITIALIZED:
        init_db()
        INITIALIZED = True


@dataclass
class MiddlewareResult:
    user: AutheliaUser
    skipped: bool


def remote_user_middleware(headers, *, upsert: bool = True) -> MiddlewareResult:
    """
    Middleware that extracts user from Authelia reverse-proxy headers and
    optionally upserts the user into the SQLite auth database.

    Args:
        headers: Dict-like object with Remote-User, Remote-Email, Remote-Groups keys.
        upsert: If True (default), auto-create/update user in database.

    Returns:
        MiddlewareResult with extracted AutheliaUser and whether DB upsert was skipped.
    """
    ensure_auth_db()
    user = extract_user_from_headers(headers)

    if not user.authenticated:
        return MiddlewareResult(user=user, skipped=True)

    if upsert:
        upsert_user(
            username=user.name,
            email=user.email,
            groups=user.groups,
        )
        logger.debug("Upserted user: %s", user.name)

    return MiddlewareResult(user=user, skipped=False)
