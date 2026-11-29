from __future__ import annotations

from homelab.auth.user import AutheliaUser, extract_user_from_headers


class MockHeaders:
    def __init__(self, headers: dict[str, str]):
        self._headers = headers

    def get(self, key: str, default: str = "") -> str:
        return self._headers.get(key, default)


def test_authelia_user_defaults():
    user = AutheliaUser()
    assert user.name == ""
    assert user.email == ""
    assert user.groups == []
    assert user.authenticated is False


def test_authelia_user_authenticated():
    user = AutheliaUser(name="testuser", email="test@example.com", groups=["admin", "users"])
    assert user.name == "testuser"
    assert user.email == "test@example.com"
    assert user.groups == ["admin", "users"]
    assert user.authenticated is True


def test_extract_user_from_headers_full():
    headers = MockHeaders({
        "Remote-User": "maxmustermann",
        "Remote-Email": "max@example.com",
        "Remote-Groups": "admin,users,devops",
    })
    user = extract_user_from_headers(headers)
    assert user.name == "maxmustermann"
    assert user.email == "max@example.com"
    assert user.groups == ["admin", "users", "devops"]
    assert user.authenticated is True


def test_extract_user_from_headers_no_auth():
    headers = MockHeaders({})
    user = extract_user_from_headers(headers)
    assert user.name == ""
    assert user.email == ""
    assert user.groups == []
    assert user.authenticated is False


def test_extract_user_from_headers_empty_groups():
    headers = MockHeaders({
        "Remote-User": "testuser",
        "Remote-Email": "test@example.com",
        "Remote-Groups": "",
    })
    user = extract_user_from_headers(headers)
    assert user.name == "testuser"
    assert user.groups == []


def test_extract_user_from_headers_single_group():
    headers = MockHeaders({
        "Remote-User": "testuser",
        "Remote-Groups": "admin",
    })
    user = extract_user_from_headers(headers)
    assert user.groups == ["admin"]
