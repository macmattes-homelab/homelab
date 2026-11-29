"""Einheitliches Berechtigungsmodell (ACL) für Datasets und Projekte.

Dieses Modul ist die einzige Quelle der Rechte-Logik. Das Frontend ist nur
noch eine dünne HTTP-/UI-Schicht darüber.

Dataset-Metadatenformat (abwärtskompatibel)::

    {"users": {"alice": "admin"}, "groups": {"data-team": "write"}}

Alte flache Maps (``{"alice": "write"}``) werden beim Lesen als ``users``
interpretiert. Geschrieben wird immer das neue Format.

Projekt-ACLs (Gitea-Org/Repo) liegen im selben Format in
``acl_projects.json`` (siehe :class:`ProjectACLStore`). Sie ergänzen die
Projektrolle aus Gitea/Overrides additiv; die Wahrheit für Projekt-Gruppen
liegt bewusst in der App, nicht in Gitea.

Rangfolge: ``none < read < write < admin < owner``.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from homelab.env import get_env

ROLE_RANK = {"none": 0, "read": 1, "write": 2, "admin": 3, "owner": 4}
ACL_ROLES = ("read", "write", "admin")

# Tie-Break bei gleicher Rolle: spezifischere Quelle gewinnt.
_SOURCE_PRIORITY = {
    "admin": 6,
    "direct": 5,
    "project-direct": 4,
    "group": 3,
    "project-group": 2,
    "project": 1,
    "none": 0,
}

DATASET_META_KEY = "_dataset.json"
META_TABLE = "dataset_meta"
GROUP_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
PROJECT_NAME_RE = re.compile(
    r"^[A-Za-z0-9._-]{1,100}/[A-Za-z0-9._-]{1,100}$"
)


# ---------------------------------------------------------------------------
# Rollen / Normalisierung
# ---------------------------------------------------------------------------


def normalize_role(value: Any) -> str | None:
    """Kanonische Rolle oder None bei unbekanntem Wert."""
    role = str(value or "").strip().lower()
    return role if role in ROLE_RANK else None


def normalize_permissions(raw: Any) -> dict[str, dict[str, str]]:
    """Normalisiert flache Alt-Maps und das neue users/groups-Format."""
    users: dict[str, str] = {}
    groups: dict[str, str] = {}
    if not isinstance(raw, dict):
        return {"users": users, "groups": groups}

    if "users" in raw or "groups" in raw:
        raw_users = raw.get("users")
        raw_groups = raw.get("groups")
    else:
        # Altformat: flache Nutzer-Map.
        raw_users = raw
        raw_groups = {}

    if isinstance(raw_users, dict):
        for username, role in raw_users.items():
            clean_role = normalize_role(role)
            name = str(username or "").strip()
            if name and clean_role:
                users[name] = clean_role
    if isinstance(raw_groups, dict):
        for group, role in raw_groups.items():
            clean_role = normalize_role(role)
            name = str(group or "").strip()
            if name and clean_role:
                groups[name] = clean_role
    return {"users": users, "groups": groups}


def role_at_least(role: str | None, minimum: str) -> bool:
    """True, wenn ``role`` mindestens der Stufe ``minimum`` entspricht."""
    return ROLE_RANK.get(str(role or "none"), 0) >= ROLE_RANK.get(minimum, 0)


def max_role(a: str | None, b: str | None) -> str:
    """Höhere der beiden Rollen; None/leer zählt als ``none``."""
    ra, rb = str(a or "none"), str(b or "none")
    return ra if ROLE_RANK.get(ra, 0) >= ROLE_RANK.get(rb, 0) else rb


def normalize_project_name(project: Any) -> str | None:
    """Kanonischer Projektname ``org/repo`` oder None bei ungültigem Wert."""
    name = str(project or "").strip().strip("/")
    if not PROJECT_NAME_RE.match(name):
        return None
    if any(part in (".", "..") for part in name.split("/")):
        return None
    return name


def resolve_effective(
    *,
    username: str,
    user_groups: Iterable[str] | None = None,
    permissions: Any = None,
    project_permissions: Any = None,
    project_role: str | None = None,
    is_admin: bool = False,
) -> tuple[str, str]:
    """Effektive Rolle + Quelle.

    Quellen: ``admin``, ``project`` (geerbte Projektrolle), ``direct``,
    ``group:<name>``, ``project-direct`` und ``project-group:<name>``.
    Bei Gleichstand gewinnt die spezifischere Quelle (Admin > Dataset direkt >
    Projekt direkt > Dataset-Gruppe > Projekt-Gruppe > Projekt); bei mehreren
    Gruppen die alphabetisch erste.
    """
    acl = normalize_permissions(permissions)
    project_acl = normalize_permissions(project_permissions)
    candidates: list[tuple[str, str]] = []

    def _add(role: Any, source: str) -> None:
        clean = normalize_role(role)
        if clean and clean != "none":
            candidates.append((clean, source))

    if is_admin:
        _add("admin", "admin")
    _add(project_role, "project")
    if username:
        _add(acl["users"].get(username), "direct")
        _add(project_acl["users"].get(username), "project-direct")
        for group in sorted(set(user_groups or [])):
            _add(acl["groups"].get(group), f"group:{group}")
            _add(project_acl["groups"].get(group), f"project-group:{group}")

    if not candidates:
        return "none", "none"

    role, source = max(
        candidates,
        key=lambda item: (
            ROLE_RANK[item[0]],
            _SOURCE_PRIORITY[item[1].split(":", 1)[0]],
        ),
    )
    return role, source


def has_role(
    *,
    username: str,
    required: str,
    user_groups: Iterable[str] | None = None,
    permissions: Any = None,
    project_permissions: Any = None,
    project_role: str | None = None,
    is_admin: bool = False,
) -> bool:
    """Berechtigungsprüfung: hat der Nutzer mindestens ``required``?"""
    role, _source = resolve_effective(
        username=username,
        user_groups=user_groups,
        permissions=permissions,
        project_permissions=project_permissions,
        project_role=project_role,
        is_admin=is_admin,
    )
    return role_at_least(role, required)


# ---------------------------------------------------------------------------
# Gruppen (Nutzer <-> Gruppe)
# ---------------------------------------------------------------------------


def _group_path(path: str | Path | None = None) -> Path:
    if path:
        return Path(path)
    configured = get_env("HOMELAB_ACL_GROUPS_PATH")
    if configured:
        return Path(configured)
    data_dir = get_env("HOMELAB_DATA_DIR") or "data"
    return Path(data_dir) / "acl_groups.json"


class GroupStore:
    """Persistente Nutzer<->Gruppen-Zuordnung als atomar geschriebene JSON-Datei.

    Bewusst storage-agnostisch und ohne DB-Schema-Migration. Das Frontend ruft
    nur noch diese API auf.
    """

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = _group_path(path)
        self._lock = threading.RLock()

    # -- low level ---------------------------------------------------------

    def _read(self) -> dict[str, Any]:
        with self._lock:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {"version": 1, "groups": {}}
        if not isinstance(data, dict) or not isinstance(data.get("groups"), dict):
            return {"version": 1, "groups": {}}
        return data

    def _write(self, data: dict[str, Any]) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=".acl_groups.", suffix=".json", dir=str(self.path.parent)
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(data, handle, indent=2, ensure_ascii=False)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_name, self.path)
            finally:
                Path(tmp_name).unlink(missing_ok=True)

    # -- public API --------------------------------------------------------

    def list_groups(self) -> list[dict[str, Any]]:
        groups = self._read()["groups"]
        return [
            {
                "name": str(name),
                "description": str((entry or {}).get("description") or ""),
                "members": sorted(str(m) for m in (entry or {}).get("members", [])),
            }
            for name, entry in sorted(groups.items())
            if isinstance(entry, dict)
        ]

    def get_group(self, name: str) -> dict[str, Any] | None:
        entry = self._read()["groups"].get(name)
        if not isinstance(entry, dict):
            return None
        return {
            "name": name,
            "description": str(entry.get("description") or ""),
            "members": sorted(str(m) for m in entry.get("members", [])),
        }

    def create_group(self, name: str, description: str = "") -> bool:
        if not GROUP_NAME_RE.match(str(name or "")):
            return False
        data = self._read()
        entry = data["groups"].get(name)
        if not isinstance(entry, dict):
            entry = {"members": []}
        entry["description"] = description or ""
        entry.setdefault("members", [])
        data["groups"][name] = entry
        self._write(data)
        return True

    def delete_group(self, name: str) -> bool:
        data = self._read()
        if name not in data["groups"]:
            return False
        del data["groups"][name]
        self._write(data)
        return True

    def add_member(self, group: str, username: str) -> bool:
        if not username or not GROUP_NAME_RE.match(str(group or "")):
            return False
        data = self._read()
        entry = data["groups"].get(group)
        if not isinstance(entry, dict):
            return False
        members = [str(m) for m in entry.get("members", [])]
        if username not in members:
            members.append(username)
        entry["members"] = sorted(members)
        data["groups"][group] = entry
        self._write(data)
        return True

    def remove_member(self, group: str, username: str) -> bool:
        data = self._read()
        entry = data["groups"].get(group)
        if not isinstance(entry, dict):
            return False
        members = [str(m) for m in entry.get("members", [])]
        if username not in members:
            return False
        entry["members"] = [m for m in members if m != username]
        data["groups"][group] = entry
        self._write(data)
        return True

    def groups_for_user(
        self, username: str, extra_groups: Iterable[str] | None = None
    ) -> list[str]:
        """Gruppen des Nutzers = verwaltete Gruppen plus Zusatzgruppen (Authelia)."""
        if not username:
            return []
        names = {str(g) for g in (extra_groups or []) if str(g).strip()}
        for group in self.list_groups():
            if username in group["members"]:
                names.add(str(group["name"]))
        return sorted(names)


# ---------------------------------------------------------------------------
# Projekt-ACLs (org/repo)
# ---------------------------------------------------------------------------


def _project_acl_path(path: str | Path | None = None) -> Path:
    if path:
        return Path(path)
    configured = get_env("HOMELAB_ACL_PROJECTS_PATH")
    if configured:
        return Path(configured)
    data_dir = get_env("HOMELAB_DATA_DIR") or "data"
    return Path(data_dir) / "acl_projects.json"


class ProjectACLStore:
    """Projekt-Rechte als ``{users, groups}`` je ``org/repo``.

    Ablage ist eine atomar geschriebene JSON-Datei (Default
    ``data/acl_projects.json``). Projekt-Gruppen sind ein App-Konzept: Gitea
    kennt nur Collaborators/Teams, daher bleiben Gitea-Rechte unverändert und
    diese Datei ist die Wahrheit für die zusätzlichen Gruppen-ACLs.
    """

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = _project_acl_path(path)
        self._lock = threading.RLock()

    # -- low level ---------------------------------------------------------

    def _read(self) -> dict[str, Any]:
        with self._lock:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {"version": 1, "projects": {}}
        if not isinstance(data, dict) or not isinstance(data.get("projects"), dict):
            return {"version": 1, "projects": {}}
        return data

    def _write(self, data: dict[str, Any]) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=".acl_projects.", suffix=".json", dir=str(self.path.parent)
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(data, handle, indent=2, ensure_ascii=False)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_name, self.path)
            finally:
                Path(tmp_name).unlink(missing_ok=True)

    # -- public API --------------------------------------------------------

    def list_projects(self) -> list[str]:
        return sorted(str(name) for name in self._read()["projects"])

    def get_project(self, project: str) -> dict[str, Any] | None:
        name = normalize_project_name(project)
        if name is None:
            return None
        entry = self._read()["projects"].get(name)
        if not isinstance(entry, dict):
            return None
        return {
            "project": name,
            "permissions": normalize_permissions(entry),
        }

    def read_permissions(self, project: str) -> dict[str, dict[str, str]]:
        entry = self.get_project(project)
        if entry is None:
            return normalize_permissions(None)
        return entry["permissions"]

    def mutate_permissions(
        self,
        project: str,
        mutate: Callable[[dict[str, dict[str, str]]], None],
    ) -> dict[str, dict[str, str]]:
        name = normalize_project_name(project)
        if name is None:
            raise ValueError(f"Ungültiges Projekt: {project!r}")
        data = self._read()
        permissions = normalize_permissions(data["projects"].get(name) or {})
        mutate(permissions)
        if permissions["users"] or permissions["groups"]:
            data["projects"][name] = permissions
        else:
            data["projects"].pop(name, None)
        self._write(data)
        return permissions

    def set_user_role(
        self, project: str, username: str, role: str
    ) -> dict[str, dict[str, str]]:
        if normalize_role(role) not in ACL_ROLES:
            raise ValueError(f"Ungültige Rolle: {role!r}")
        if not username:
            raise ValueError("username fehlt")
        return self.mutate_permissions(
            project,
            lambda permissions: permissions["users"].__setitem__(username, role),
        )

    def remove_user_role(
        self, project: str, username: str
    ) -> dict[str, dict[str, str]]:
        if not username:
            raise ValueError("username fehlt")
        return self.mutate_permissions(
            project,
            lambda permissions: permissions["users"].pop(username, None),
        )

    def set_group_role(
        self, project: str, group: str, role: str
    ) -> dict[str, dict[str, str]]:
        if normalize_role(role) not in ACL_ROLES:
            raise ValueError(f"Ungültige Rolle: {role!r}")
        if not group or not GROUP_NAME_RE.match(str(group)):
            raise ValueError(f"Ungültige Gruppe: {group!r}")
        return self.mutate_permissions(
            project,
            lambda permissions: permissions["groups"].__setitem__(group, role),
        )

    def remove_group_role(self, project: str, group: str) -> dict[str, dict[str, str]]:
        if not group:
            raise ValueError("group fehlt")
        return self.mutate_permissions(
            project,
            lambda permissions: permissions["groups"].pop(group, None),
        )

    def delete_project(self, project: str) -> bool:
        name = normalize_project_name(project)
        if name is None:
            return False
        data = self._read()
        if name not in data["projects"]:
            return False
        del data["projects"][name]
        self._write(data)
        return True


# ---------------------------------------------------------------------------
# Dataset-Metadaten (Objekt-Storage + PostgreSQL)
# ---------------------------------------------------------------------------


class DatasetMetaStore:
    """Liest/schreibt Dataset-Metadaten einheitlich für alle Provider.

    * Objekt-Storages: ``<dataset_id>/_dataset.json``
    * PostgreSQL: Tabelle ``dataset_meta`` (JSONB)
    """

    def __init__(
        self,
        provider: str,
        bucket: str,
        dataset_id: str,
        *,
        storage: Any | None = None,
        pg_client: Any | None = None,
    ) -> None:
        self.provider = (provider or "").lower().strip()
        self.bucket = bucket
        self.dataset_id = dataset_id
        self._storage = storage
        self._pg_client = pg_client

    # -- object storage ----------------------------------------------------

    def _object_storage(self) -> Any:
        if self._storage is not None:
            return self._storage
        from homelab.storage.factory import get_object_storage

        return get_object_storage(self.provider, bucket=self.bucket)

    def _read_object_meta(self) -> dict[str, Any]:
        storage = self._object_storage()
        key = f"{self.dataset_id}/{DATASET_META_KEY}"
        if not storage.object_exists(key):
            return {}
        tmpdir = Path(tempfile.mkdtemp())
        try:
            dest = tmpdir / DATASET_META_KEY
            storage.download_object(key, str(dest))
            loaded = json.loads(dest.read_text(encoding="utf-8"))
            return loaded if isinstance(loaded, dict) else {}
        finally:
            import shutil

            shutil.rmtree(tmpdir, ignore_errors=True)

    def _write_object_meta(self, meta: dict[str, Any]) -> None:
        storage = self._object_storage()
        key = f"{self.dataset_id}/{DATASET_META_KEY}"
        storage.upload_bytes(
            key=key,
            data=json.dumps(meta, indent=2, ensure_ascii=False).encode("utf-8"),
            content_type="application/json",
        )

    # -- postgres ----------------------------------------------------------

    def _client(self) -> Any:
        if self._pg_client is not None:
            return self._pg_client
        from homelab.connect.postgres.client import PostgresClient

        return PostgresClient()

    def _schema(self) -> str:
        return get_env("HOMELAB_ACL_SCHEMA") or "public"

    def _table(self) -> str:
        return f'"{self._schema()}".{META_TABLE}'

    def _ensure_table(self, client: Any) -> None:
        client.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {self._table()} (
                dataset_uuid TEXT PRIMARY KEY,
                bucket TEXT NOT NULL DEFAULT '',
                meta JSONB NOT NULL DEFAULT '{{}}'::jsonb,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )

    def _read_pg_meta(self) -> dict[str, Any]:
        client = self._client()
        self._ensure_table(client)
        row = client.fetchone(
            f"SELECT meta FROM {self._table()} WHERE dataset_uuid = %s",
            (self.dataset_id,),
        )
        if not row or row[0] is None:
            return {}
        raw = row[0]
        if isinstance(raw, dict):
            return raw
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def _write_pg_meta(self, meta: dict[str, Any]) -> None:
        client = self._client()
        self._ensure_table(client)
        client.execute(
            f"""
            INSERT INTO {self._table()} (dataset_uuid, bucket, meta, updated_at)
            VALUES (%s, %s, %s::jsonb, now())
            ON CONFLICT (dataset_uuid) DO UPDATE
            SET bucket = excluded.bucket, meta = excluded.meta, updated_at = now()
            """,
            (self.dataset_id, self.bucket or "", json.dumps(meta, ensure_ascii=False)),
        )

    # -- public API --------------------------------------------------------

    @property
    def is_postgres(self) -> bool:
        return self.provider in ("postgres", "sql")

    def read_meta(self) -> dict[str, Any]:
        if self.is_postgres:
            return self._read_pg_meta()
        return self._read_object_meta()

    def write_meta(self, meta: dict[str, Any]) -> None:
        if self.is_postgres:
            self._write_pg_meta(meta)
        else:
            self._write_object_meta(meta)

    def read_permissions(self) -> dict[str, dict[str, str]]:
        return normalize_permissions(self.read_meta().get("permissions"))

    def mutate_permissions(
        self, mutate: Callable[[dict[str, dict[str, str]]], None]
    ) -> dict[str, dict[str, str]]:
        meta = self.read_meta()
        permissions = normalize_permissions(meta.get("permissions"))
        mutate(permissions)
        meta["permissions"] = permissions
        self.write_meta(meta)
        return permissions

    def set_user_role(self, username: str, role: str) -> dict[str, dict[str, str]]:
        if not normalize_role(role) or normalize_role(role) not in ACL_ROLES:
            raise ValueError(f"Ungültige Rolle: {role!r}")
        if not username:
            raise ValueError("username fehlt")
        return self.mutate_permissions(
            lambda permissions: permissions["users"].__setitem__(username, role)
        )

    def remove_user_role(self, username: str) -> dict[str, dict[str, str]]:
        return self.mutate_permissions(
            lambda permissions: permissions["users"].pop(username, None)
        )

    def set_group_role(self, group: str, role: str) -> dict[str, dict[str, str]]:
        if not normalize_role(role) or normalize_role(role) not in ACL_ROLES:
            raise ValueError(f"Ungültige Rolle: {role!r}")
        if not group:
            raise ValueError("group fehlt")
        return self.mutate_permissions(
            lambda permissions: permissions["groups"].__setitem__(group, role)
        )

    def remove_group_role(self, group: str) -> dict[str, dict[str, str]]:
        return self.mutate_permissions(
            lambda permissions: permissions["groups"].pop(group, None)
        )
