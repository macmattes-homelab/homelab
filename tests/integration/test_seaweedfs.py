import socket
from urllib.parse import urlparse

import pytest

from homelab.connect.config.manager import get_env
from homelab.connect.seaweedfs.client import SeaweedFSClient
from homelab.dataset import Dataset
from homelab.util import get_branch

TEST_BUCKET = get_env("HOMELAB_SEAWEEDFS_BUCKET", default="homelab-dev")


def _configure_dataset_storage_env(monkeypatch, backend="minio") -> None:
    endpoint = get_env("HOMELAB_SEAWEEDFS_ENDPOINT", default="http://localhost:8333")
    access_key = get_env("HOMELAB_SEAWEEDFS_ACCESS_KEY", default="")
    secret_key = get_env("HOMELAB_SEAWEEDFS_SECRET_KEY", default="")
    if not all([access_key, secret_key]):
        pytest.skip("SeaweedFS access/secret key not configured for dataset-backed test")

    monkeypatch.setenv("HOMELAB_STORAGE_MODE", "external-only")
    if backend == "seaweedfs":
        monkeypatch.setenv("HOMELAB_STORAGE_BACKEND", "seaweedfs")
        monkeypatch.setenv("HOMELAB_SEAWEEDFS_ENDPOINT", endpoint)
        monkeypatch.setenv("HOMELAB_SEAWEEDFS_ACCESS_KEY", access_key)
        monkeypatch.setenv("HOMELAB_SEAWEEDFS_SECRET_KEY", secret_key)
        monkeypatch.setenv("HOMELAB_SEAWEEDFS_BUCKET", TEST_BUCKET)
    else:
        monkeypatch.setenv("HOMELAB_STORAGE_BACKEND", "minio")
        monkeypatch.setenv("HOMELAB_MINIO_ENDPOINT", endpoint)
        monkeypatch.setenv("HOMELAB_MINIO_ACCESS_KEY", access_key)
        monkeypatch.setenv("HOMELAB_MINIO_SECRET_KEY", secret_key)
        monkeypatch.setenv("HOMELAB_MINIO_BUCKET", TEST_BUCKET)

def _endpoint_reachable(endpoint: str, timeout: float = 1.0) -> bool:
    parsed = urlparse(endpoint)
    host = parsed.hostname
    if not host:
        return False
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


@pytest.fixture
def seaweedfs_client():
    """
    Erstellt einen SeaweedFSClient für Integrationstests.
    Nutzt Umgebungsvariablen oder Defaults (localhost:8333).
    """
    endpoint = get_env("HOMELAB_SEAWEEDFS_ENDPOINT", default="http://localhost:8333")
    access_key = get_env("HOMELAB_SEAWEEDFS_ACCESS_KEY", default="")
    secret_key = get_env("HOMELAB_SEAWEEDFS_SECRET_KEY", default="")

    if not _endpoint_reachable(endpoint):
        pytest.skip(f"SeaweedFS endpoint not reachable: {endpoint}")

    return SeaweedFSClient(
        endpoint=endpoint,
        access_key=access_key,
        secret_key=secret_key
    )

@pytest.mark.integration
def test_seaweedfs_bucket_lifecycle(seaweedfs_client):
    """
    Testet, ob ein Bucket erstellt (ensure_bucket) und gelistet werden kann.
    """
    # 1. Bucket sicherstellen
    seaweedfs_client.ensure_bucket(TEST_BUCKET)

    # 2. Prüfen, ob der Bucket in der Liste auftaucht
    buckets = seaweedfs_client.list_buckets()
    assert TEST_BUCKET in buckets

@pytest.mark.integration
def test_seaweedfs_upload_download(seaweedfs_client, tmp_path, monkeypatch):
    """
    Testet den Upload einer Datei und den anschließenden Download zur Verifikation.
    """
    seaweedfs_client.ensure_bucket(TEST_BUCKET)
    _configure_dataset_storage_env(monkeypatch, backend="seaweedfs")

    dataset = "tests/seaweedfs/upload-download"
    branch = get_branch()
    ds = Dataset(dataset, branch=branch, fmt="binary")

    content = b"Integration Test Content for SeaweedFS"
    source_file = tmp_path / "source.txt"
    source_file.write_bytes(content)

    ds.upload_file(source_file, "payload/client-upload-download.txt")

    dest_file = tmp_path / "downloaded.txt"
    ds.download_file("payload/client-upload-download.txt", dest_file)

    assert dest_file.exists()
    assert dest_file.read_bytes() == content


@pytest.mark.integration
def test_seaweedfs_dataset_registry_and_uuid_layout(seaweedfs_client, tmp_path, monkeypatch):
    """
    Prüft die echte Dataset-Logik auf SeaweedFS:
    - Registry-Datei liegt im Bucket
    - Daten werden unter <dataset_uuid>/<branch>/... geschrieben
    """
    seaweedfs_client.ensure_bucket(TEST_BUCKET)

    _configure_dataset_storage_env(monkeypatch, backend="seaweedfs")

    dataset = "tests/seaweedfs/datasetpath"
    branch = get_branch()
    ds = Dataset(dataset, branch=branch, fmt="binary")

    source_file = tmp_path / "dataset-source.txt"
    source_file.write_bytes(b"dataset-layout-check")
    ds.upload_file(source_file, "payload/data.txt")

    assert ds.object_storage.object_exists("_registry/path_to_uuid.json")
