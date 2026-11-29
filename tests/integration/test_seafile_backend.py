import os
import time
from uuid import uuid4

import pandas as pd
import pytest

from homelab.dataset import Dataset
from homelab.env import get_env
from homelab.storage_backends.seafile import SeafileStorage


@pytest.mark.integration
def test_seafile_real_roundtrip():
    """
    Schreibt eine echte Datei auf den Seafile-Server und liest sie zurück.
    Wird übersprungen, wenn keine Credentials vorhanden sind.
    """
    required_vars = ["HOMELAB_SEAFILE_HOST", "HOMELAB_SEAFILE_USERNAME", "HOMELAB_SEAFILE_TOKEN"]
    missing = [v for v in required_vars if not get_env(v)]

    if missing:
        pytest.skip(f"Seafile Credentials fehlen: {', '.join(missing)}")

    storage = SeafileStorage(
        host=get_env("HOMELAB_SEAFILE_HOST"),
        username=get_env("HOMELAB_SEAFILE_USERNAME"),
        token=get_env("HOMELAB_SEAFILE_TOKEN"),
        root_path=get_env("HOMELAB_SEAFILE_ROOT_PATH"),
    )

    # Eindeutiger Dateiname
    filename = f"integration_test_{int(time.time())}_{uuid4()}.txt"
    content = b"Dies ist ein echter Integrationstest via Pytest."

    base_dir = storage.root_path or "homelab-integration"
    remote_dir = f"{base_dir}/integration_tests"
    remote_path = f"{remote_dir}/{filename}"

    raw_keep_external = get_env("HOMELAB_TEST_KEEP_EXTERNAL")
    keep_external = str(raw_keep_external).strip().lower() in ("1", "true", "yes", "on")
    print(
        f"[TEST seafile] host={storage.host} root_path={storage.root_path or '-'} "
        f"keep_external={keep_external} raw={raw_keep_external} "
        f"vault_enabled={os.getenv('HOMELAB_VAULT_ENABLED','true')} "
        f"vault_secret_path={os.getenv('HOMELAB_VAULT_SECRET_PATH','') or '-'} "
        f"vault_token_set={bool(os.getenv('HOMELAB_VAULT_TOKEN'))}"
    )
    try:
        # 1. Schreiben
        storage.write_file(remote_path, content)
        print(f"[TEST seafile] wrote {remote_path} on {storage.host}")

        # 2. Lesen
        loaded = storage.read_file(remote_path)
        assert loaded == content

        # 3. Listing (Prefix relativ zu root_path)
        list_prefix = "integration_tests"
        if storage.root_path:
            objects = storage.list_objects(list_prefix)
        else:
            objects = storage.list_objects(remote_dir)
        print(f"[TEST seafile] list_objects({list_prefix if storage.root_path else remote_dir}) -> {objects}")
        assert any(filename in obj for obj in objects), f"file not found in list_objects: {objects}"
    finally:
        if keep_external:
            print(f"[TEST seafile] keeping remote object at {remote_path}")
        else:
            storage.session.delete(storage._get_url(remote_path))


@pytest.mark.integration
def test_seafile_delta_roundtrip(monkeypatch):
    """
    Schreibt ein Delta-Dataset nach Seafile (external-only) und liest es zurück.
    """
    required_vars = ["HOMELAB_SEAFILE_HOST", "HOMELAB_SEAFILE_USERNAME", "HOMELAB_SEAFILE_TOKEN"]
    missing = [v for v in required_vars if not get_env(v)]
    if missing:
        pytest.skip(f"Seafile Credentials fehlen: {', '.join(missing)}")

    monkeypatch.setenv("HOMELAB_STORAGE_BACKEND", "seafile")
    monkeypatch.setenv("HOMELAB_STORAGE_MODE", "external-only")

    dataset = f"tests/seafile_delta/{uuid4()}"
    branch = f"test-{uuid4()}"
    ds = Dataset(dataset, branch=branch, fmt="delta")
    df = pd.DataFrame({"a": [1, 2, 3], "b": ["x", "y", "z"]})

    raw_keep_external = get_env("HOMELAB_TEST_KEEP_EXTERNAL")
    keep_external = str(raw_keep_external).strip().lower() in ("1", "true", "yes", "on")
    try:
        ds.write(df)
        read_back = ds.read()
        if hasattr(read_back, "to_pandas"):
            read_back = read_back.to_pandas()
        pd.testing.assert_frame_equal(df, read_back)

        prefix = ds.storage_prefix
        objects = ds.object_storage.list_objects(prefix)
        assert any(obj.endswith(".parquet") for obj in objects)
        assert any("_delta_log" in obj for obj in objects)
    finally:
        if keep_external:
            print(f"[TEST seafile] keeping remote dataset at {dataset}/{branch}")
        else:
            ds.delete()
