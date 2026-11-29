from __future__ import annotations

from homelab.auth.middleware import remote_user_middleware
from homelab.auth.user import AutheliaUser


def require_wiki_access(headers) -> AutheliaUser:
    result = remote_user_middleware(headers, upsert=True)
    return result.user


def can_edit_page(user: AutheliaUser) -> bool:
    if not user.authenticated:
        return False
    if "wiki_admin" in user.groups or "admin" in user.groups:
        return True
    return True


def can_delete_page(user: AutheliaUser) -> bool:
    if not user.authenticated:
        return False
    return "wiki_admin" in user.groups or "admin" in user.groups


def can_publish_page(user: AutheliaUser) -> bool:
    if not user.authenticated:
        return False
    return "wiki_admin" in user.groups or "admin" in user.groups or "wiki_editor" in user.groups