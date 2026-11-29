# File: tests/integration/test_storage_modes.py

import os
import shutil
from uuid import uuid4

import pandas as pd
import pytest

from homelab.dataset import Dataset
from homelab.env import get_dataset_cache_path
from homelab.storage_backends.blob import BlobStorage


def _to_pandas(df):
    return df.to_pandas() if hasattr(df, "to_pandas") else df


@pytest.mark.integration
def test_storage_modes_roundtrip(monkeypatch):
    # MinIO must be available for this test
    if not os.environ.get("HOMELAB_MINIO_ENDPOINT"):
        pytest.skip("HOMELAB_MINIO_ENDPOINT not set")

    dataset = f"tests/storage_modes/{uuid4()}"
    branch = f"test-{uuid4()}"
    cache_path = get_dataset_cache_path(dataset, branch)
    local_only_cache = None

    # Set MinIO config BEFORE creating BlobStorage
    monkeypatch.setenv("HOMELAB_STORAGE_BACKEND", "minio")
    monkeypatch.setenv("HOMELAB_STORAGE_MODE", "external-only")

    blob = BlobStorage()
    prefix = None
    remote_dataset_id = None

    df_external = pd.DataFrame({"a": [1, 2], "b": ["x", "y"]})
    df_hybrid = pd.DataFrame({"a": [3, 4], "b": ["m", "n"]})
    df_local = pd.DataFrame({"a": [5, 6], "b": ["u", "v"]})

    try:
        print(
            f"[TEST storage-modes] dataset={dataset} branch={branch} "
            f"bucket={blob.client.default_bucket}"
        )
        # 1) external-only: write -> read (keine lokalen Delta-Dateien)
        ds_ext = Dataset(dataset, branch=branch, fmt="delta")
        prefix = f"{ds_ext.storage_prefix}/"
        remote_dataset_id = ds_ext.storage_dataset_id
        ds_ext.write(df_external)

        objects = blob.list_objects(prefix)
        assert objects, f"no objects found in MinIO for prefix '{prefix}'"
        assert not (cache_path / "_delta_log").exists()
        meta_key = f"{ds_ext.storage_prefix}/_metadata.json"
        assert blob.object_exists(meta_key)
        meta_path = cache_path / "_metadata.json"
        if meta_path.exists():
            meta_path.unlink()
        meta = ds_ext.get_metadata()
        assert meta_path.exists()
        assert meta.get("dataset", {}).get("name") == dataset

        df_read = _to_pandas(ds_ext.read())
        assert set(df_read["a"]) == {1, 2}
        assert set(df_read["b"]) == {"x", "y"}
        assert not (cache_path / "_delta_log").exists()

        # 2) local-hybrid: download aus MinIO -> lokaler Cache vorhanden
        shutil.rmtree(cache_path, ignore_errors=True)
        monkeypatch.setenv("HOMELAB_STORAGE_BACKEND", "minio")
        monkeypatch.setenv("HOMELAB_STORAGE_MODE", "local-hybrid")
        ds_hybrid = Dataset(dataset, branch=branch, fmt="delta")

        assert not (cache_path / "_delta_log").exists()

        df_read_hybrid = _to_pandas(ds_hybrid.read())
        assert set(df_read_hybrid["a"]) == {1, 2}
        assert set(df_read_hybrid["b"]) == {"x", "y"}
        assert (cache_path / "_delta_log").exists()

        # 3) local-hybrid: lokal schreiben + lesen
        ds_hybrid.write(df_hybrid)
        df_read_local = _to_pandas(ds_hybrid.read())
        assert set(df_read_local["a"]) == {3, 4}
        assert set(df_read_local["b"]) == {"m", "n"}

        # 4) local-only: lokal schreiben + lesen
        shutil.rmtree(cache_path, ignore_errors=True)
        monkeypatch.setenv("HOMELAB_STORAGE_MODE", "local-only")
        monkeypatch.setenv("HOMELAB_STORAGE_BACKEND", "local")

        local_dataset = f"{dataset}/local-only"
        local_only_cache = get_dataset_cache_path(local_dataset, branch)
        ds_local = Dataset(local_dataset, branch=branch, fmt="delta")
        ds_local.write(df_local)
        df_read_local_only = _to_pandas(ds_local.read())
        assert set(df_read_local_only["a"]) == {5, 6}
        assert set(df_read_local_only["b"]) == {"u", "v"}
    finally:
        shutil.rmtree(cache_path, ignore_errors=True)
        if local_only_cache:
            shutil.rmtree(local_only_cache, ignore_errors=True)
        if os.getenv("HOMELAB_TEST_KEEP_EXTERNAL", "").lower() in ("1", "true", "yes"):
            print(f"[TEST storage-modes] keeping remote objects under {prefix}")
        else:
            try:
                if remote_dataset_id:
                    blob.delete(remote_dataset_id, branch)
            except Exception:  # noqa: BLE001, S110  # Best-Effort-Aufraeumen am Testende, darf nie werfen
                pass
