from __future__ import annotations

import json
from pathlib import Path
from typing import ClassVar

import pytest

from homelab.permissions import (
    ACL_ROLES,
    DatasetMetaStore,
    GroupStore,
    has_role,
    normalize_permissions,
    resolve_effective,
    role_at_least,
)


class TestNormalize:
    def test_legacy_flat_map_is_users(self):
        assert normalize_permissions({"alice": "write", "bob": "read"}) == {
            "users": {"alice": "write", "bob": "read"},
            "groups": {},
        }

    def test_new_shape(self):
        raw = {"users": {"alice": "admin"}, "groups": {"team": "write"}}
        assert normalize_permissions(raw) == raw

    def test_unknown_roles_dropped(self):
        assert normalize_permissions({"alice": "root"}) == {"users": {}, "groups": {}}

    @pytest.mark.parametrize("raw", [None, [], "x", 42])
    def test_garbage(self, raw):
        assert normalize_permissions(raw) == {"users": {}, "groups": {}}


class TestEffective:
    ACL: ClassVar = {
        "users": {"alice": "read"},
        "groups": {"team": "write", "audit": "read"},
    }

    def test_none(self):
        assert resolve_effective(username="bob", permissions=self.ACL) == (
            "none",
            "none",
        )

    def test_group_beats_direct(self):
        assert resolve_effective(
            username="alice", user_groups=["team"], permissions=self.ACL
        ) == ("write", "group:team")

    def test_direct_wins_tie(self):
        assert resolve_effective(
            username="alice", user_groups=["audit"], permissions=self.ACL
        ) == ("read", "direct")

    def test_multiple_groups(self):
        acl = {"users": {}, "groups": {"g1": "read", "g2": "admin", "g3": "write"}}
        assert resolve_effective(
            username="alice", user_groups=["g1", "g2", "g3"], permissions=acl
        ) == ("admin", "group:g2")

    def test_project(self):
        assert resolve_effective(
            username="alice",
            permissions={"users": {"alice": "read"}},
            project_role="admin",
        ) == ("admin", "project")

    def test_admin(self):
        assert resolve_effective(
            username="alice",
            permissions={"users": {"alice": "admin"}},
            project_role="admin",
            is_admin=True,
        ) == ("admin", "admin")

    def test_legacy_map(self):
        assert resolve_effective(
            username="bob", permissions={"bob": "write"}
        ) == ("write", "direct")

    def test_role_at_least(self):
        assert role_at_least("admin", "write")
        assert role_at_least("owner", "admin")
        assert not role_at_least("read", "write")
        assert not role_at_least("unknown", "read")

    def test_has_role(self):
        assert has_role(
            username="alice",
            required="write",
            user_groups=["team"],
            permissions=self.ACL,
        )
        assert not has_role(
            username="alice",
            required="admin",
            user_groups=["team"],
            permissions=self.ACL,
        )

    def test_acl_roles(self):
        assert ACL_ROLES == ("read", "write", "admin")


class TestGroupStore:
    def test_crud(self, tmp_path):
        store = GroupStore(tmp_path / "groups.json")
        assert store.create_group("data-team", "Daten")
        assert store.create_group("audit")
        assert [g["name"] for g in store.list_groups()] == ["audit", "data-team"]

        assert store.add_member("data-team", "alice")
        assert store.add_member("data-team", "bob")
        assert store.get_group("data-team")["members"] == ["alice", "bob"]
        assert store.groups_for_user("alice") == ["data-team"]

        assert store.remove_member("data-team", "alice")
        assert store.groups_for_user("alice") == []
        assert store.delete_group("data-team")
        assert [g["name"] for g in store.list_groups()] == ["audit"]

    def test_invalid_names(self, tmp_path):
        store = GroupStore(tmp_path / "groups.json")
        assert not store.create_group("bad name")
        assert not store.create_group("../etc")
        assert not store.add_member("missing", "alice")

    def test_authelia_groups_are_unioned(self, tmp_path):
        store = GroupStore(tmp_path / "groups.json")
        store.create_group("acl-team")
        store.add_member("acl-team", "alice")
        assert store.groups_for_user("alice", ["homelab_admins"]) == [
            "acl-team",
            "homelab_admins",
        ]

    def test_persistence_is_atomic_and_reloadable(self, tmp_path):
        path = tmp_path / "groups.json"
        store = GroupStore(path)
        store.create_group("team")
        store.add_member("team", "bob")
        reloaded = GroupStore(path)
        assert reloaded.get_group("team")["members"] == ["bob"]
        # Keine temp-Dateien zurücklassen
        assert [p.name for p in Path(tmp_path).glob(".acl_groups.*")] == []


class _FakeStorage:
    def __init__(self, files: dict[str, bytes] | None = None):
        self.files = dict(files or {})
        self.uploads: list[str] = []

    def object_exists(self, key: str) -> bool:
        return key in self.files

    def download_object(self, key: str, destination: str) -> None:
        Path(destination).write_bytes(self.files[key])

    def upload_bytes(self, key: str, data: bytes, content_type: str = "") -> None:
        assert content_type == "application/json"
        self.files[key] = data
        self.uploads.append(key)


class TestDatasetMetaStoreObject:
    def test_legacy_map_read(self):
        storage = _FakeStorage(
            {"uuid-a/_dataset.json": json.dumps({"permissions": {"bob": "read"}}).encode()}
        )
        store = DatasetMetaStore("seafile", "lib", "uuid-a", storage=storage)
        assert store.read_permissions() == {"users": {"bob": "read"}, "groups": {}}

    def test_set_and_remove_roles_keep_meta(self):
        storage = _FakeStorage(
            {
                "uuid-a/_dataset.json": json.dumps(
                    {"description": "keep", "permissions": {"bob": "read"}}
                ).encode()
            }
        )
        store = DatasetMetaStore("seafile", "lib", "uuid-a", storage=storage)
        permissions = store.set_user_role("alice", "write")
        assert permissions == {
            "users": {"alice": "write", "bob": "read"},
            "groups": {},
        }
        meta = json.loads(storage.files["uuid-a/_dataset.json"])
        assert meta["description"] == "keep"

        store.set_group_role("team", "admin")
        store.remove_user_role("bob")
        store.remove_group_role("team")
        assert store.read_permissions() == {"users": {"alice": "write"}, "groups": {}}

    def test_invalid_role(self):
        store = DatasetMetaStore("seafile", "lib", "uuid-a", storage=_FakeStorage())
        with pytest.raises(ValueError):
            store.set_user_role("alice", "owner")
        with pytest.raises(ValueError):
            store.set_group_role("team", "root")


class _FakePGClient:
    def __init__(self, meta: dict | None = None):
        self.meta = meta or {}
        self.executed: list[tuple[str, tuple]] = []
        self._stored = self.meta

    def execute(self, query: str, params: tuple = ()) -> None:
        self.executed.append((query, params))
        if "INSERT INTO" in query:
            self._stored = json.loads(params[2])

    def fetchone(self, query: str, params: tuple = ()):
        if self._stored:
            return (self._stored,)
        return None


class TestDatasetMetaStorePostgres:
    def test_read_and_write(self):
        client = _FakePGClient({"permissions": {"bob": "read"}})
        store = DatasetMetaStore("postgres", "homelab", "uuid-a", pg_client=client)
        assert store.read_permissions() == {"users": {"bob": "read"}, "groups": {}}

        store.set_user_role("alice", "admin")
        assert store.read_permissions() == {
            "users": {"alice": "admin", "bob": "read"},
            "groups": {},
        }
        # Tabelle wird idempotent angelegt; der Schreibpfad nutzt JSONB.
        assert any("CREATE TABLE IF NOT EXISTS" in q for q, _ in client.executed)
        insert = [q for q, _ in client.executed if "INSERT INTO" in q]
        assert insert and "ON CONFLICT" in insert[0]

    def test_meta_preserved(self):
        client = _FakePGClient({"description": "keep", "permissions": {}})
        store = DatasetMetaStore("postgres", "homelab", "uuid-a", pg_client=client)
        store.set_group_role("team", "write")
        assert client._stored["description"] == "keep"
        assert client._stored["permissions"]["groups"] == {"team": "write"}

    def test_invalid_postgres_meta_is_empty(self):
        client = _FakePGClient({})
        client._stored = "not-json"
        store = DatasetMetaStore("postgres", "homelab", "uuid-a", pg_client=client)
        assert store.read_meta() == {}
