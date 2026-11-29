from __future__ import annotations

import uuid
from pathlib import Path

import pandas as pd
import pytest

import homelab.dataset as dataset_mod


@pytest.fixture
def local_delta(monkeypatch, tmp_path: Path) -> str:
    """Lokales Delta-Dataset; liefert einen eindeutigen Namenspräfix.

    ``get_dataset_cache_path`` nutzt immer ``<repo>/.cache/<name>`` und ignoriert
    einen Pfad-Override, daher bekommen die Tests eindeutige Dataset-Namen, damit
    kein Zustand zwischen Läufen leckt.
    """
    monkeypatch.setenv("HOMELAB_STORAGE_MODE", "local-only")
    monkeypatch.setenv("HOMELAB_STORAGE_BACKEND", "local")
    monkeypatch.setenv("HOMELAB_GIT_BRANCH", "test")
    monkeypatch.setenv("HOMELAB_DATASET_REGISTRY_BACKEND", "json")
    monkeypatch.setenv("HOMELAB_DATASET_REGISTRY_PATH", str(tmp_path / "registry.json"))
    monkeypatch.delenv("HOMELAB_DATASET_MODE", raising=False)
    # Gitea-Lookups deterministisch ersetzen (kein Netz im Test).
    monkeypatch.setattr(dataset_mod, "_project_permissions", lambda project: {})
    monkeypatch.setattr(dataset_mod, "_project_exists", lambda project: None)
    return f"t/{uuid.uuid4().hex}"


def _write(name: str, values: list[int], **kwargs) -> dataset_mod.Dataset:
    from homelab.dataset import Dataset

    ds = Dataset(name, fmt="delta")
    ds.write(pd.DataFrame({"v": values}), **kwargs)
    return ds


def test_first_write_binds_project_and_inherits_permissions(local_delta, monkeypatch):
    monkeypatch.setenv("HOMELAB_SOURCE_REPO", "Org/repoA")
    monkeypatch.setattr(
        dataset_mod, "_project_permissions",
        lambda project: {"alice": "write", "bob": "read"},
    )
    monkeypatch.setattr(dataset_mod, "_project_exists", lambda project: True)

    ds = _write(f"{local_delta}/first", [1, 2], mode="overwrite")
    meta = ds._read_dataset_metadata()
    assert meta["source_repo"] == "Org/repoA"
    assert meta["permissions"]["alice"] == "write"
    assert meta["permissions"]["bob"] == "read"
    assert meta["permissions"][meta["owner"]] == "admin"


def test_hard_binding_blocks_other_project(local_delta, monkeypatch):
    monkeypatch.setattr(dataset_mod, "_project_permissions", lambda project: {})
    monkeypatch.setattr(dataset_mod, "_project_exists", lambda project: True)

    monkeypatch.setenv("HOMELAB_SOURCE_REPO", "Org/repoA")
    ds = _write(f"{local_delta}/hard", [1], mode="overwrite")

    monkeypatch.setenv("HOMELAB_SOURCE_REPO", "Org/repoB")
    with pytest.raises(RuntimeError, match="gebunden"):
        ds.write(pd.DataFrame({"v": [2]}), mode="append")


def test_rebind_when_original_project_gone(local_delta, monkeypatch):
    monkeypatch.setattr(dataset_mod, "_project_permissions", lambda project: {})

    monkeypatch.setenv("HOMELAB_SOURCE_REPO", "Org/repoA")
    monkeypatch.setattr(dataset_mod, "_project_exists", lambda project: True)
    ds = _write(f"{local_delta}/rebind", [1], mode="overwrite")

    monkeypatch.setenv("HOMELAB_SOURCE_REPO", "Org/repoB")
    monkeypatch.setattr(dataset_mod, "_project_exists", lambda project: False)
    ds.write(pd.DataFrame({"v": [2]}), mode="append")

    assert ds._read_dataset_metadata()["source_repo"] == "Org/repoB"


def test_owner_never_changes(local_delta, monkeypatch):
    monkeypatch.setenv("HOMELAB_SOURCE_REPO", "Org/repoA")
    monkeypatch.setattr(dataset_mod, "_project_permissions", lambda project: {})
    monkeypatch.setattr(dataset_mod, "_project_exists", lambda project: True)

    ds = _write(f"{local_delta}/owner", [1], mode="overwrite")
    owner1 = ds._read_dataset_metadata()["owner"]
    ds.write(pd.DataFrame({"v": [2]}), mode="append")
    assert ds._read_dataset_metadata()["owner"] == owner1


def test_merge_project_permissions_higher_wins(monkeypatch):
    monkeypatch.setattr(
        dataset_mod, "_project_permissions",
        lambda project: {"alice": "write", "bob": "read"},
    )
    merged = dataset_mod._merge_project_permissions(
        {"alice": "read", "carol": "admin"}, "Org/repo", "owner1"
    )
    assert merged == {
        "alice": "write",   # höhere der beiden Rollen gewinnt
        "carol": "admin",   # bestehende Dataset-Rechte bleiben
        "bob": "read",
        "owner1": "admin",  # Owner immer admin
    }


def test_readonly_construction_does_not_touch_binding(local_delta, monkeypatch):
    monkeypatch.setenv("HOMELAB_SOURCE_REPO", "Org/repoA")
    monkeypatch.setattr(dataset_mod, "_project_permissions", lambda project: {})
    monkeypatch.setattr(dataset_mod, "_project_exists", lambda project: True)
    _write(f"{local_delta}/ro", [1], mode="overwrite")

    def _boom(project):
        raise AssertionError("Gitea-Lookup beim Lesen!")

    monkeypatch.setattr(dataset_mod, "_project_permissions", _boom)
    monkeypatch.setattr(dataset_mod, "_project_exists", _boom)

    from homelab.dataset import Dataset

    # Konstruktion + Lesen dürfen keinen Gitea-Lookup auslösen (_boom würde werfen).
    ds = Dataset(f"{local_delta}/ro", fmt="delta", mode="overwrite")
    assert ds.read().to_pandas()["v"].tolist() == [1]
