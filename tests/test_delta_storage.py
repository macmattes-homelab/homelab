"""Tests für Capability-Matrix, Backend-Auflösung und Seafile-Delta-Ops."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from homelab.delta import storage as ds
from homelab.storage_backends import seafile as seafile_backend


@pytest.fixture(autouse=True)
def _no_vault(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOMELAB_VAULT_ENABLED", "false")


class FakeWebDAV:
    """Ersetzt ``SeafileObjectStorage`` für reine Unit-Tests."""

    def __init__(
        self,
        entries: dict[str, list[dict[str, Any]]],
        *,
        missing: set[str] | None = None,
    ) -> None:
        self.entries = entries
        self.missing = missing or set()
        self.calls: list[str] = []
        self.deleted: list[str] = []
        self.uploaded: list[str] = []
        self.downloads: list[str] = []

    def list_dir(self, path: str) -> list[dict[str, Any]]:
        self.calls.append(path)
        if path in self.missing:
            raise seafile_backend.SeafileWebDAVError("PROPFIND HTTP 401")
        return self.entries.get(path, [])

    def delete_path(self, path: str) -> bool:
        self.deleted.append(path)
        return path not in self.missing

    def upload_bytes(self, key: str, data: bytes, content_type: str) -> None:
        self.uploaded.append(key)

    def download_object(self, key: str, destination: str) -> None:
        self.downloads.append(key)
        Path(destination).parent.mkdir(parents=True, exist_ok=True)
        Path(destination).write_bytes(b"payload")


CONFIG = {
    "HOMELAB_SEAFILE_HOST": "https://seafile.example.com/seafdav",
    "HOMELAB_SEAFILE_USERNAME": "user@example.com",
    "HOMELAB_SEAFILE_TOKEN": "secret",
    "HOMELAB_SEAFILE_ROOT_PATH": "homelab",
}


@pytest.fixture()
def seafile_ops(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[ds.SeafileDeltaOps, FakeWebDAV]:
    entries = {
        "dataset/main": [
            {
                "path": "dataset/main/00000000000000000000.json",
                "is_dir": False,
                "size": 10,
                "modified": "Fri, 09 Oct 2026 20:16:42 GMT",
            },
            {
                "path": "dataset/main/_delta_log",
                "is_dir": True,
                "size": None,
                "modified": "Fri, 09 Oct 2026 20:16:42 GMT",
            },
        ],
        "dataset/main/_delta_log": [
            {
                "path": "dataset/main/_delta_log/00000000000000000001.json",
                "is_dir": False,
                "size": 20,
                "modified": "Fri, 09 Oct 2026 20:17:42 GMT",
            },
        ],
    }
    fake = FakeWebDAV(entries)
    for key, value in CONFIG.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(
        seafile_backend, "SeafileObjectStorage", lambda **kwargs: fake
    )
    return ds.SeafileDeltaOps("homelab"), fake


class TestCapabilityMatrix:
    def test_minio_supports_all_delta_features(self) -> None:
        caps = ds.capabilities_for("minio")
        assert caps.delta_read and caps.delta_write and caps.delta_maintenance
        assert caps.bulk_delete and caps.server_side_copy and caps.presigned_urls
        assert caps.object_versioning

    def test_seafile_supports_maintenance_but_no_bulk(self) -> None:
        caps = ds.capabilities_for("seafile")
        assert caps.delta_read and caps.delta_write and caps.delta_maintenance
        assert caps.list_with_mtime and caps.delete_object
        assert not caps.bulk_delete
        assert not caps.server_side_copy
        assert not caps.presigned_urls
        assert not caps.object_versioning
        assert caps.cons

    def test_postgres_declares_no_delta_capabilities(self) -> None:
        caps = ds.capabilities_for("postgres")
        assert not caps.delta_read
        assert not caps.delta_write
        assert not caps.delta_maintenance
        assert not caps.delete_object

    def test_unknown_provider_is_all_false(self) -> None:
        caps = ds.capabilities_for("does-not-exist")
        assert not any(
            [
                caps.delta_read,
                caps.delta_write,
                caps.delta_maintenance,
                caps.list_with_mtime,
                caps.delete_object,
            ]
        )

    def test_matrix_contains_all_known_backends(self) -> None:
        matrix = ds.capability_matrix()
        assert set(matrix) == {"minio", "seaweedfs", "s3", "seafile", "postgres"}
        assert matrix["seafile"]["delta_maintenance"] is True
        assert matrix["s3"]["delta_maintenance"] is True
        assert matrix["postgres"]["delta_maintenance"] is False

    def test_seaweedfs_has_no_admin_warning(self) -> None:
        caps = ds.capabilities_for("seaweedfs")
        assert caps.delta_maintenance is True
        assert caps.cons == ()

    def test_unknown_ops_is_unsupported(self) -> None:
        ops = ds.get_delta_storage_ops("nope", "bucket")
        assert ops.capabilities.delta_maintenance is False
        with pytest.raises(NotImplementedError):
            ops.list("")


class TestSeafileDeltaOps:
    def test_list_is_level_wise_and_reads_mtime(
        self, seafile_ops: tuple[ds.SeafileDeltaOps, FakeWebDAV]
    ) -> None:
        ops, fake = seafile_ops
        metas = ops.list("dataset/main")

        assert [m.key for m in metas] == [
            "dataset/main/00000000000000000000.json",
            "dataset/main/_delta_log/00000000000000000001.json",
        ]
        assert metas[0].last_modified == datetime(2026, 10, 9, 20, 16, 42, tzinfo=UTC)
        assert fake.calls == ["dataset/main", "dataset/main/_delta_log"]
        assert ops.stats()["list_requests"] == 2

    def test_list_propagates_auth_errors(
        self, seafile_ops: tuple[ds.SeafileDeltaOps, FakeWebDAV]
    ) -> None:
        ops, fake = seafile_ops
        fake.missing.add("dataset/main")
        with pytest.raises(seafile_backend.SeafileWebDAVError):
            ops.list("dataset/main")

    def test_download_and_upload_use_object_storage(
        self, tmp_path: Path, seafile_ops: tuple[ds.SeafileDeltaOps, FakeWebDAV]
    ) -> None:
        ops, fake = seafile_ops
        dest = tmp_path / "out" / "file.json"
        ops.download("dataset/main/00000000000000000000.json", dest)
        assert dest.read_bytes() == b"payload"
        assert fake.downloads == ["dataset/main/00000000000000000000.json"]

        ops.upload("dataset/main/_delta_log/_last_checkpoint", b"{}", "application/json")
        assert fake.uploaded == ["dataset/main/_delta_log/_last_checkpoint"]

    def test_delete_is_parallel_and_idempotent(
        self, seafile_ops: tuple[ds.SeafileDeltaOps, FakeWebDAV]
    ) -> None:
        ops, fake = seafile_ops
        fake.missing.add("dataset/main/missing.parquet")

        removed = ops.delete(["dataset/main/a.parquet", "dataset/main/missing.parquet"])

        assert removed == 1
        assert set(fake.deleted) == {
            "dataset/main/a.parquet",
            "dataset/main/missing.parquet",
        }
        assert ops.stats()["delete"] == 2

    def test_parse_http_date(self) -> None:
        parsed = ds._parse_http_date("Fri, 09 Oct 2026 20:16:42 GMT")
        assert parsed == datetime(2026, 10, 9, 20, 16, 42, tzinfo=UTC)
        assert ds._parse_http_date(None) is None
        assert ds._parse_http_date("not-a-date") is None


class FakeS3Inner:
    def __init__(self) -> None:
        self.endpoint = "https://s3.dataset.example"
        self.access_key = "dataset-access"
        self.secret_key = "dataset-secret"
        self.default_bucket = "dataset-bucket"
        self.region = "eu-central-1"


class FakeS3Storage:
    def __init__(self) -> None:
        self.client = FakeS3Inner()
        self.bucket = "dataset-bucket"


class FakeDataset:
    def __init__(self) -> None:
        self.storage_backend = "s3"
        self.bucket = "dataset-bucket"
        self.object_storage = FakeS3Storage()


def _clear_s3_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "HOMELAB_S3_ENDPOINT",
        "HOMELAB_S3_ACCESS_KEY",
        "HOMELAB_S3_SECRET_KEY",
        "HOMELAB_S3_BUCKET",
        "HOMELAB_S3_REGION",
        "HOMELAB_S3_ADDRESSING_STYLE",
        "HOMELAB_S3_PRESIGNED_URLS",
        "HOMELAB_S3_OBJECT_VERSIONING",
    ):
        monkeypatch.delenv(name, raising=False)


class TestResolution:
    def test_dataset_object_is_the_connection_source(self) -> None:
        config = ds.backend_config_from_dataset(FakeDataset())

        assert config.provider == "s3"
        assert config.bucket == "dataset-bucket"
        assert config.endpoint == "https://s3.dataset.example"
        assert config.access_key == "dataset-access"
        assert config.secret_key == "dataset-secret"
        assert config.region == "eu-central-1"
        assert config.source == "backend"

    def test_explicit_mapping_wins_over_env(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            ds,
            "get_s3_config",
            lambda: {
                "endpoint": "https://env.example",
                "access_key": "env-access",
                "secret_key": "env-secret",
                "bucket": "env-bucket",
            },
        )
        config = ds.resolve_backend_config(
            "s3",
            "route-bucket",
            {
                "endpoint": "https://backend.example",
                "access_key": "backend-access",
                "secret_key": "backend-secret",
            },
        )

        assert config.endpoint == "https://backend.example"
        assert config.access_key == "backend-access"
        assert config.bucket == "route-bucket"
        assert config.source == "backend"

    def test_missing_fields_use_env_fallback(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            ds,
            "get_s3_config",
            lambda: {
                "endpoint": "https://env.example",
                "access_key": "env-access",
                "secret_key": "env-secret",
                "bucket": "env-bucket",
                "region": "us-east-1",
            },
        )
        config = ds.resolve_backend_config(
            "s3", "route-bucket", {"endpoint": "https://backend.example"}
        )

        assert config.endpoint == "https://backend.example"
        assert config.access_key == "env-access"
        assert config.secret_key == "env-secret"
        assert config.bucket == "route-bucket"
        assert config.source == "backend+env"

    def test_secrets_are_redacted_in_repr_and_str(self) -> None:
        config = ds.StorageBackendConfig(
            provider="s3",
            endpoint="https://example",
            access_key="visible-access",
            secret_key="super-secret",
            token="seafile-token",
        )

        assert "super-secret" not in repr(config)
        assert "seafile-token" not in str(config)
        assert "<redacted>" in repr(config)


class TestS3WithoutGlobalEnv:
    def test_s3_ops_uses_backend_config_without_homelab_s3_env(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _clear_s3_env(monkeypatch)

        def _env_must_not_be_used() -> dict[str, Any]:
            raise AssertionError(
                "HOMELAB_S3_* darf bei vollständiger Backend-Config nicht gelesen werden"
            )

        monkeypatch.setattr(ds, "get_s3_config", _env_must_not_be_used)
        captured: dict[str, Any] = {}

        def fake_client(bucket: str | None = None, config: Any = None) -> Any:
            captured["bucket"] = bucket
            captured["config"] = config
            return object()

        monkeypatch.setattr(ds, "s3_client", fake_client)
        backend = ds.StorageBackendConfig(
            provider="s3",
            endpoint="https://s3.dataset.example",
            access_key="dataset-access",
            secret_key="dataset-secret",
            region="eu-central-1",
            presigned_urls=True,
        )

        ops = ds.get_delta_storage_ops("s3", "dataset-bucket", backend=backend)

        assert isinstance(ops, ds.S3DeltaOps)
        assert ops.capabilities.delta_maintenance
        assert ops.capabilities.presigned_urls
        assert ops._client() is not None
        assert captured["bucket"] == "dataset-bucket"
        assert captured["config"]["endpoint"] == "https://s3.dataset.example"
        assert captured["config"]["access_key"] == "dataset-access"

    def test_s3_ops_for_dataset_object(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _clear_s3_env(monkeypatch)
        monkeypatch.setattr(ds, "get_s3_config", dict)
        monkeypatch.setattr(ds, "s3_client", lambda bucket=None, config=None: object())

        ops = ds.get_delta_storage_ops_for_dataset(FakeDataset())

        assert isinstance(ops, ds.S3DeltaOps)
        assert ops.bucket == "dataset-bucket"
        assert ops.capabilities.delta_read and ops.capabilities.delta_write


class TestOtherProvidersShareTheSource:
    def test_minio_ops_uses_backend_object(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from homelab.connect.minio import client as minio_client

        class FakeMinioClient:
            def __init__(self, **kwargs: Any) -> None:
                self.kwargs = kwargs
                self.client = object()

        monkeypatch.setattr(minio_client, "MinioClient", FakeMinioClient)
        backend = {
            "endpoint": "https://minio.dataset.example",
            "access_key": "minio-access",
            "secret_key": "minio-secret",
        }

        ops = ds.get_delta_storage_ops("minio", "dataset-bucket", backend=backend)
        client = ops._client()

        assert isinstance(client, FakeMinioClient)
        assert client.kwargs["endpoint"] == "https://minio.dataset.example"
        assert client.kwargs["access_key"] == "minio-access"
        assert client.kwargs["bucket"] == "dataset-bucket"

    def test_seaweedfs_ops_uses_backend_object(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from homelab.connect.seaweedfs import client as seaweed_client

        class FakeSeaweedClient:
            def __init__(self, **kwargs: Any) -> None:
                self.kwargs = kwargs
                self.client = object()

        monkeypatch.setattr(seaweed_client, "SeaweedFSClient", FakeSeaweedClient)
        backend = {
            "endpoint": "https://seaweed.dataset.example",
            "access_key": "seaweed-access",
            "secret_key": "seaweed-secret",
        }

        ops = ds.get_delta_storage_ops("seaweedfs", "dataset-bucket", backend=backend)
        client = ops._client()

        assert isinstance(client, FakeSeaweedClient)
        assert client.kwargs["endpoint"] == "https://seaweed.dataset.example"
        assert client.kwargs["region"] == "us-east-1"
