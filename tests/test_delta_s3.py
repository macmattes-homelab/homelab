"""Tests für die S3-Delta-Operationen im Basispaket."""

from __future__ import annotations

import io
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from homelab.delta import s3 as s3_module
from homelab.delta import storage as ds

BASE_CONFIG: dict[str, str | None] = {
    "endpoint": "http://minio.example.com:9000",
    "access_key": "access",
    "secret_key": "secret",
    "bucket": "homelab-dev",
    "region": "us-east-1",
    "addressing_style": "path",
    "presigned_urls": "",
    "object_versioning": "",
}


@pytest.fixture(autouse=True)
def _no_vault(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOMELAB_VAULT_ENABLED", "false")


class FakeBody:
    def __init__(self, data: bytes) -> None:
        self._buffer = io.BytesIO(data)

    def read(self, size: int = -1) -> bytes:
        return self._buffer.read(size)


class FakePaginator:
    def __init__(self, pages: list[dict[str, Any]]) -> None:
        self.pages = pages
        self.calls: list[dict[str, Any]] = []

    def paginate(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        yield from self.pages


class FakeS3Client:
    def __init__(self, pages: list[dict[str, Any]] | None = None) -> None:
        self.pages = pages or []
        self.paginator = FakePaginator(self.pages)
        self.downloads: list[tuple[str, str]] = []
        self.uploads: list[tuple[str, str, bytes, str]] = []
        self.deleted_objects: list[str] = []
        self.bulk_calls: list[list[dict[str, str]]] = []
        self.copies: list[tuple[str, str, dict[str, str]]] = []
        self.presigned: list[tuple[str, dict[str, Any], int]] = []
        self.bulk_errors: set[str] = set()
        self.versioning_status = "Enabled"

    def get_paginator(self, name: str) -> FakePaginator:
        assert name == "list_objects_v2"
        return self.paginator

    def get_object(self, **kwargs: Any) -> dict[str, Any]:
        self.downloads.append((kwargs["Bucket"], kwargs["Key"]))
        return {"Body": FakeBody(b"payload")}

    def put_object(self, **kwargs: Any) -> None:
        self.uploads.append(
            (kwargs["Bucket"], kwargs["Key"], kwargs["Body"], kwargs["ContentType"])
        )

    def delete_object(self, **kwargs: Any) -> None:
        self.deleted_objects.append(kwargs["Key"])

    def delete_objects(self, **kwargs: Any) -> dict[str, Any]:
        objects = kwargs["Delete"]["Objects"]
        self.bulk_calls.append(objects)
        deleted = [obj for obj in objects if obj["Key"] not in self.bulk_errors]
        errors = [
            {"Key": obj["Key"], "Code": "AccessDenied"}
            for obj in objects
            if obj["Key"] in self.bulk_errors
        ]
        return {"Deleted": deleted, "Errors": errors}

    def copy_object(self, **kwargs: Any) -> None:
        self.copies.append((kwargs["Bucket"], kwargs["Key"], kwargs["CopySource"]))

    def generate_presigned_url(self, name: str, **kwargs: Any) -> str:
        self.presigned.append((name, kwargs["Params"], kwargs["ExpiresIn"]))
        return "http://signed.example.com/object"

    def get_bucket_versioning(self, **kwargs: Any) -> dict[str, str]:
        return {"Status": self.versioning_status}


@pytest.fixture()
def config(monkeypatch: pytest.MonkeyPatch) -> dict[str, str | None]:
    values = dict(BASE_CONFIG)
    monkeypatch.setattr(ds, "get_s3_config", lambda: values)
    return values


@pytest.fixture()
def fake_client(monkeypatch: pytest.MonkeyPatch) -> FakeS3Client:
    pages = [
        {
            "Contents": [
                {
                    "Key": "uuid/main/_delta_log/00000000000000000000.json",
                    "LastModified": datetime(2026, 10, 26, 12, 0, tzinfo=UTC),
                    "Size": 42,
                },
                {
                    "Key": "uuid/main/_delta_log/00000000000000000001.json",
                    "LastModified": datetime(2026, 10, 26, 12, 1, tzinfo=UTC).replace(tzinfo=None),
                    "Size": 43,
                },
            ]
        },
        {
            "Contents": [
                {
                    "Key": "uuid/main/_delta_log/_last_checkpoint",
                    "LastModified": datetime(2026, 10, 26, 12, 2, tzinfo=UTC),
                    "Size": 10,
                }
            ]
        },
    ]
    client = FakeS3Client(pages)
    monkeypatch.setattr(ds, "s3_client", lambda bucket=None, config=None: client)
    return client


class TestS3Capabilities:
    def test_s3_is_registered_with_delta_capabilities(
        self, config: dict[str, str | None]
    ) -> None:
        ops = ds.get_delta_storage_ops("s3", "homelab-dev")
        assert isinstance(ops, ds.S3DeltaOps)
        caps = ops.capabilities
        assert caps.delta_read and caps.delta_write and caps.delta_maintenance
        assert caps.list_with_mtime and caps.delete_object and caps.bulk_delete
        assert caps.server_side_copy
        assert not caps.presigned_urls
        assert not caps.object_versioning
        assert caps.pros and caps.cons

    def test_bucket_falls_back_to_config(self, config: dict[str, str | None]) -> None:
        ops = ds.S3DeltaOps("")
        assert ops.bucket == "homelab-dev"

    def test_optional_capabilities_require_explicit_config(
        self, config: dict[str, str | None]
    ) -> None:
        config["presigned_urls"] = "true"
        config["object_versioning"] = "1"
        caps = ds.S3DeltaOps("homelab-dev").capabilities
        assert caps.presigned_urls
        assert caps.object_versioning

    def test_capability_matrix_contains_s3(self) -> None:
        matrix = ds.capability_matrix()
        assert "s3" in matrix
        assert matrix["s3"]["delta_maintenance"] is True
        assert matrix["s3"]["bulk_delete"] is True


class TestS3DeltaOps:
    def test_list_with_mtime_paginates_and_normalises_utc(
        self, config: dict[str, str | None], fake_client: FakeS3Client
    ) -> None:
        ops = ds.S3DeltaOps("homelab-dev")
        metas = ops.list_with_mtime("uuid/main/_delta_log/")

        assert [meta.key for meta in metas] == [
            "uuid/main/_delta_log/00000000000000000000.json",
            "uuid/main/_delta_log/00000000000000000001.json",
            "uuid/main/_delta_log/_last_checkpoint",
        ]
        assert metas[0].last_modified == datetime(2026, 10, 26, 12, 0, tzinfo=UTC)
        assert metas[1].last_modified == datetime(2026, 10, 26, 12, 1, tzinfo=UTC)
        assert [meta.size for meta in metas] == [42, 43, 10]
        assert fake_client.paginator.calls == [
            {"Bucket": "homelab-dev", "Prefix": "uuid/main/_delta_log/"}
        ]
        assert ops.stats()["objects_listed"] == 3

    def test_list_is_alias_for_list_with_mtime(
        self, config: dict[str, str | None], fake_client: FakeS3Client
    ) -> None:
        ops = ds.S3DeltaOps("homelab-dev")
        assert [m.key for m in ops.list("uuid/")] == [
            "uuid/main/_delta_log/00000000000000000000.json",
            "uuid/main/_delta_log/00000000000000000001.json",
            "uuid/main/_delta_log/_last_checkpoint",
        ]

    def test_download_streams_object(
        self, config: dict[str, str | None], fake_client: FakeS3Client, tmp_path: Path
    ) -> None:
        ops = ds.S3DeltaOps("homelab-dev")
        dest = tmp_path / "nested" / "log.json"
        ops.download("uuid/main/_delta_log/00000000000000000000.json", dest)

        assert dest.read_bytes() == b"payload"
        assert fake_client.downloads == [
            ("homelab-dev", "uuid/main/_delta_log/00000000000000000000.json")
        ]

    def test_upload_uses_put_object(
        self, config: dict[str, str | None], fake_client: FakeS3Client
    ) -> None:
        ops = ds.S3DeltaOps("homelab-dev")
        ops.upload("uuid/main/_delta_log/x.json", b"{}", "application/json")

        assert fake_client.uploads == [
            ("homelab-dev", "uuid/main/_delta_log/x.json", b"{}", "application/json")
        ]

    def test_delete_object(
        self, config: dict[str, str | None], fake_client: FakeS3Client
    ) -> None:
        ops = ds.S3DeltaOps("homelab-dev")
        assert ops.delete_object("uuid/main/a.parquet") is True
        assert fake_client.deleted_objects == ["uuid/main/a.parquet"]
        assert ops.stats()["delete_object"] == 1

    def test_bulk_delete_batches_at_1000(
        self, config: dict[str, str | None], fake_client: FakeS3Client
    ) -> None:
        ops = ds.S3DeltaOps("homelab-dev")
        keys = [f"uuid/main/{i}.parquet" for i in range(1001)]

        assert ops.bulk_delete(keys) == 1001
        assert [len(call) for call in fake_client.bulk_calls] == [1000, 1]
        assert fake_client.bulk_calls[0][0] == {"Key": "uuid/main/0.parquet"}
        assert ops.stats()["bulk_delete"] == 1001

    def test_bulk_delete_counts_only_deleted_and_warns_on_errors(
        self,
        config: dict[str, str | None],
        fake_client: FakeS3Client,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        fake_client.bulk_errors = {"uuid/main/b.parquet"}
        ops = ds.S3DeltaOps("homelab-dev")

        assert ops.bulk_delete(["uuid/main/a.parquet", "uuid/main/b.parquet"]) == 1
        assert "1 von 2 Objekten fehlgeschlagen" in caplog.text

    def test_delete_uses_bulk_delete(
        self, config: dict[str, str | None], fake_client: FakeS3Client
    ) -> None:
        ops = ds.S3DeltaOps("homelab-dev")
        assert ops.delete(["a", "b"]) == 2
        assert fake_client.bulk_calls == [[{"Key": "a"}, {"Key": "b"}]]

    def test_server_side_copy(
        self, config: dict[str, str | None], fake_client: FakeS3Client
    ) -> None:
        ops = ds.S3DeltaOps("homelab-dev")
        ops.server_side_copy("uuid/main/a.parquet", "uuid/main/b.parquet")

        assert fake_client.copies == [
            (
                "homelab-dev",
                "uuid/main/b.parquet",
                {"Bucket": "homelab-dev", "Key": "uuid/main/a.parquet"},
            )
        ]

    def test_presigned_url_requires_opt_in(
        self, config: dict[str, str | None], fake_client: FakeS3Client
    ) -> None:
        ops = ds.S3DeltaOps("homelab-dev")
        with pytest.raises(NotImplementedError):
            ops.presigned_url("uuid/main/a.parquet")

        config["presigned_urls"] = "1"
        ops = ds.S3DeltaOps("homelab-dev")
        assert ops.presigned_url("uuid/main/a.parquet", expires_in=60) == (
            "http://signed.example.com/object"
        )
        assert fake_client.presigned == [
            ("get_object", {"Bucket": "homelab-dev", "Key": "uuid/main/a.parquet"}, 60)
        ]

    def test_versioning_requires_opt_in_and_reports_status(
        self, config: dict[str, str | None], fake_client: FakeS3Client
    ) -> None:
        ops = ds.S3DeltaOps("homelab-dev")
        assert ops.versioning_enabled() is False

        config["object_versioning"] = "true"
        ops = ds.S3DeltaOps("homelab-dev")
        assert ops.versioning_enabled() is True

        fake_client.versioning_status = "Suspended"
        assert ops.versioning_enabled() is False


class TestS3Config:
    def test_config_uses_existing_homelab_s3_keys(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: dict[str, str] = {}

        def fake_get_env(key: str, default: Any = None, **kwargs: Any) -> str | None:
            seen[key] = key
            return None

        monkeypatch.setattr(s3_module, "get_env", fake_get_env)
        s3_module.get_s3_config()

        assert seen == {
            "HOMELAB_S3_ENDPOINT": "HOMELAB_S3_ENDPOINT",
            "HOMELAB_S3_ACCESS_KEY": "HOMELAB_S3_ACCESS_KEY",
            "HOMELAB_S3_SECRET_KEY": "HOMELAB_S3_SECRET_KEY",
            "HOMELAB_S3_BUCKET": "HOMELAB_S3_BUCKET",
            "HOMELAB_S3_REGION": "HOMELAB_S3_REGION",
            "HOMELAB_S3_ADDRESSING_STYLE": "HOMELAB_S3_ADDRESSING_STYLE",
            "HOMELAB_S3_PRESIGNED_URLS": "HOMELAB_S3_PRESIGNED_URLS",
            "HOMELAB_S3_OBJECT_VERSIONING": "HOMELAB_S3_OBJECT_VERSIONING",
        }

    def test_missing_credentials_raise_without_leaking_values(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            s3_module,
            "get_s3_config",
            lambda: dict(BASE_CONFIG, access_key="", secret_key=""),
        )
        with pytest.raises(RuntimeError) as excinfo:
            s3_module.s3_client("homelab-dev")
        assert "HOMELAB_S3_ACCESS_KEY" in str(excinfo.value)
        assert "secret" not in str(excinfo.value)
