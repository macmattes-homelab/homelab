from __future__ import annotations

from pathlib import Path
from typing import ClassVar

import pytest

from homelab.permissions import (
    GroupStore,
    ProjectACLStore,
    has_role,
    normalize_project_name,
    resolve_effective,
)


class TestProjectName:
    @pytest.mark.parametrize("name", ["Org/repo", "HomeLab/homelab-frontend", "a.b/c_d-1"])
    def test_valid(self, name):
        assert normalize_project_name(name) == name
        assert normalize_project_name(f"/{name}/") == name

    @pytest.mark.parametrize("name", ["", "no-slash", "a/b/c", "../etc", "org/", "/repo"])
    def test_invalid(self, name):
        assert normalize_project_name(name) is None


class TestProjectACLStore:
    def test_user_and_group_crud(self, tmp_path):
        store = ProjectACLStore(tmp_path / "projects.json")
        project = "HomeLab/homelab-frontend"

        assert store.read_permissions(project) == {"users": {}, "groups": {}}
        assert store.set_user_role(project, "alice", "read") == {
            "users": {"alice": "read"},
            "groups": {},
        }
        assert store.set_group_role(project, "data-team", "write") == {
            "users": {"alice": "read"},
            "groups": {"data-team": "write"},
        }
        assert store.list_projects() == [project]
        assert store.get_project(project) == {
            "project": project,
            "permissions": {
                "users": {"alice": "read"},
                "groups": {"data-team": "write"},
            },
        }

        store.remove_user_role(project, "alice")
        assert store.read_permissions(project)["users"] == {}
        store.remove_group_role(project, "data-team")
        # Leere Projekte werden nicht als Karteileiche behalten.
        assert store.list_projects() == []
        assert store.get_project(project) is None

    def test_persistence_atomic_and_reloadable(self, tmp_path):
        path = tmp_path / "projects.json"
        store = ProjectACLStore(path)
        store.set_group_role("Org/repo", "team", "admin")

        reloaded = ProjectACLStore(path)
        assert reloaded.read_permissions("Org/repo")["groups"] == {"team": "admin"}
        assert [p.name for p in Path(tmp_path).glob(".acl_projects.*")] == []

    def test_invalid_input(self, tmp_path):
        store = ProjectACLStore(tmp_path / "projects.json")
        with pytest.raises(ValueError):
            store.set_group_role("Org/repo", "team", "owner")
        with pytest.raises(ValueError):
            store.set_user_role("Org/repo", "alice", "root")
        with pytest.raises(ValueError):
            store.set_group_role("Org/repo", "bad name", "read")
        with pytest.raises(ValueError):
            store.set_user_role("no-slash", "alice", "read")

    def test_independent_projects(self, tmp_path):
        store = ProjectACLStore(tmp_path / "projects.json")
        store.set_group_role("Org/a", "team", "read")
        store.set_group_role("Org/b", "team", "admin")
        assert store.read_permissions("Org/a")["groups"] == {"team": "read"}
        assert store.read_permissions("Org/b")["groups"] == {"team": "admin"}


class TestResolveWithProjectACL:
    PROJECT_ACL: ClassVar[dict[str, dict[str, str]]] = {
        "users": {"alice": "read", "carol": "admin"},
        "groups": {"data-team": "write", "audit": "read"},
    }

    def test_project_group(self):
        assert resolve_effective(
            username="bob",
            user_groups=["data-team"],
            project_permissions=self.PROJECT_ACL,
        ) == ("write", "project-group:data-team")

    def test_project_direct(self):
        assert resolve_effective(
            username="alice",
            user_groups=[],
            project_permissions=self.PROJECT_ACL,
        ) == ("read", "project-direct")

    def test_group_beats_inherited_project_role(self):
        assert resolve_effective(
            username="bob",
            user_groups=["data-team"],
            project_permissions=self.PROJECT_ACL,
            project_role="read",
        ) == ("write", "project-group:data-team")

    def test_project_role_beats_lower_project_group(self):
        assert resolve_effective(
            username="bob",
            user_groups=["audit"],
            project_permissions=self.PROJECT_ACL,
            project_role="admin",
        ) == ("admin", "project")

    def test_dataset_direct_wins_tie_over_project_group(self):
        assert resolve_effective(
            username="bob",
            user_groups=["data-team"],
            permissions={"users": {"bob": "write"}},
            project_permissions=self.PROJECT_ACL,
        ) == ("write", "direct")

    def test_dataset_group_wins_tie_over_project_group(self):
        assert resolve_effective(
            username="bob",
            user_groups=["data-team", "ds-team"],
            permissions={"groups": {"ds-team": "write"}},
            project_permissions=self.PROJECT_ACL,
        ) == ("write", "group:ds-team")

    def test_project_admin_group_beats_dataset_direct(self):
        project_acl = {"users": {}, "groups": {"ops": "admin"}}
        assert resolve_effective(
            username="bob",
            user_groups=["ops"],
            permissions={"users": {"bob": "read"}},
            project_permissions=project_acl,
        ) == ("admin", "project-group:ops")

    def test_admin_blanket(self):
        assert resolve_effective(
            username="bob",
            user_groups=["ops"],
            project_permissions={"groups": {"ops": "admin"}},
            is_admin=True,
        ) == ("admin", "admin")

    def test_has_role_with_project_group(self):
        assert has_role(
            username="bob",
            required="write",
            user_groups=["data-team"],
            project_permissions=self.PROJECT_ACL,
        )
        assert not has_role(
            username="bob",
            required="admin",
            user_groups=["data-team"],
            project_permissions=self.PROJECT_ACL,
        )

    def test_store_and_resolution_roundtrip(self, tmp_path):
        store = ProjectACLStore(tmp_path / "projects.json")
        store.set_group_role("Org/repo", "data-team", "write")
        permissions = store.read_permissions("Org/repo")
        assert resolve_effective(
            username="bob",
            user_groups=["data-team"],
            project_permissions=permissions,
        ) == ("write", "project-group:data-team")
        # Gruppen-Mitgliedschaft kommt weiterhin aus dem GroupStore.
        groups = GroupStore(tmp_path / "groups.json")
        groups.create_group("data-team")
        groups.add_member("data-team", "bob")
        assert resolve_effective(
            username="bob",
            user_groups=groups.groups_for_user("bob"),
            project_permissions=permissions,
        ) == ("write", "project-group:data-team")
