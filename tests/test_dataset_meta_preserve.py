"""Regression: dataset-weite Metadaten (origin/owner) bleiben beim Branch-Wechsel erhalten."""

from __future__ import annotations

import uuid

import pytest

from homelab.dataset import Dataset


@pytest.fixture(autouse=True)
def _local_storage(monkeypatch):
    monkeypatch.setenv("HOMELAB_STORAGE_BACKEND", "local")
    monkeypatch.setenv("HOMELAB_DATASET_BACKEND", "delta")
    yield


def test_dataset_meta_preserved_on_new_branch():
    # Eindeutiger Name: der Cache (repo/.cache) ist über Testläufe hinweg persistent.
    name = f"datasets/meta-{uuid.uuid4().hex[:10]}"
    ds = Dataset(name, branch="main")
    # Das Frontend setzt dataset-weite Felder (origin/owner/description).
    ds._persist_dataset_metadata({"name": name, "origin": "manual", "owner": "matthias"})

    # Neuer Branch: dessen Branch-Metadaten sind leer -> _sync_meta darf die
    # dataset-weite _dataset.json nicht "leeren".
    ds2 = Dataset(name, branch="testbranch")
    merged = ds2._read_dataset_metadata()

    assert merged.get("origin") == "manual"
    assert merged.get("owner") == "matthias"
