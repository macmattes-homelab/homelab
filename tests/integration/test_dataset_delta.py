# File: tests/integration/test_dataset_delta.py

import json
import shutil

import pandas as pd
import pytest

from homelab.dataset import Dataset


@pytest.mark.integration
def test_delta_roundtrip(tmp_path):
    """Schreibt + liest ein Delta-Dataset lokal."""
    root = tmp_path / "delta_test"
    root.mkdir(parents=True, exist_ok=True)

    ds = Dataset("tests/test_dataset_delta", fmt="delta")
    ds._data_base = root  # override für tmp-dir
    ds._meta_path = root / "_metadata.json"
    ds._sync_meta()

    # Write
    df_in = pd.DataFrame({"a": [1, 2], "b": ["x", "y"]})
    ds.write(df_in)

    # Read
    df_out = ds.read().to_pandas() if hasattr(ds.read(), "to_pandas") else ds.read()

    assert len(df_out) == 2
    assert set(df_out["a"]) == {1, 2}
    assert set(df_out["b"]) == {"x", "y"}

    shutil.rmtree(root, ignore_errors=True)


@pytest.mark.integration
def test_write_mode_persisted_in_dataset_json(tmp_path, monkeypatch):
    """Der effektive Write-Modus landet in _dataset.json (UI-Anzeige)."""
    monkeypatch.delenv("HOMELAB_DATASET_MODE", raising=False)

    root = tmp_path / "delta_mode_test"
    data_base = root / "main"
    data_base.mkdir(parents=True, exist_ok=True)
    dataset_meta_path = root / "_dataset.json"

    ds = Dataset("tests/test_dataset_delta_mode", fmt="delta")
    ds._data_base = data_base
    ds._meta_path = data_base / "_metadata.json"
    ds._dataset_meta_path = dataset_meta_path
    ds._sync_meta()

    # Ohne Write bleibt der ENV-Default.
    assert ds._read_meta()["dataset"]["mode"] == "overwrite"

    # Nach einem Append-Write muss der effektive Modus persistiert werden.
    ds.write(pd.DataFrame({"a": [1]}), mode="append")
    assert ds._read_meta()["dataset"]["mode"] == "append"
    on_disk = json.loads(dataset_meta_path.read_text(encoding="utf-8"))
    assert on_disk["mode"] == "append"

    # Ein rein lesender Konstruktor darf den Modus nicht zurücksetzen.
    ds_read = Dataset("tests/test_dataset_delta_mode", fmt="delta")
    ds_read._data_base = data_base
    ds_read._meta_path = data_base / "_metadata.json"
    ds_read._dataset_meta_path = dataset_meta_path
    ds_read._sync_meta()
    assert json.loads(dataset_meta_path.read_text(encoding="utf-8"))["mode"] == "append"

    shutil.rmtree(root, ignore_errors=True)
