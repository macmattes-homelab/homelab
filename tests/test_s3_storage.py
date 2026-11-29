from __future__ import annotations

import json
import os
import sys
import unittest
from io import BytesIO
from unittest.mock import MagicMock, patch

import pandas as pd

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../src")))

from botocore.exceptions import ClientError

from homelab.connect.s3.client import S3Client
from homelab.storage.factory import (
    get_object_storage,
    get_storage,
    object_storage_available,
)
from homelab.storage_backends.s3 import S3Storage


class TestS3Client(unittest.TestCase):
    def setUp(self):
        self.env_patcher = patch.dict(os.environ, {
            "HOMELAB_S3_ACCESS_KEY": "test-access",
            "HOMELAB_S3_SECRET_KEY": "test-secret",
            "HOMELAB_S3_BUCKET": "test-bucket",
            "HOMELAB_S3_REGION": "us-east-1",
        })
        self.env_patcher.start()

    def tearDown(self):
        self.env_patcher.stop()

    @patch("homelab.connect.s3.client.Config")
    @patch("homelab.connect.s3.client.boto3")
    def test_init_defaults(self, mock_boto3, mock_config_cls):
        mock_config = MagicMock()
        mock_config_cls.return_value = mock_config
        client = S3Client()
        self.assertEqual(client.default_bucket, "test-bucket")
        self.assertEqual(client.region, "us-east-1")
        self.assertIsNone(client.endpoint)
        mock_boto3.client.assert_called_once_with(
            service_name="s3",
            aws_access_key_id="test-access",
            aws_secret_access_key="test-secret",
            config=mock_config,
            region_name="us-east-1",
        )

    @patch("homelab.connect.s3.client.boto3")
    def test_missing_bucket_raises(self, mock_boto3):
        with (
            patch.dict(os.environ, {"HOMELAB_S3_BUCKET": ""}, clear=False),
            self.assertRaises(ValueError),
        ):
            S3Client()

    @patch("homelab.connect.s3.client.boto3")
    def test_ensure_bucket_creates_if_missing(self, mock_boto3):
        client = S3Client()
        mock_boto3.client.return_value.head_bucket.side_effect = ClientError(
            {"Error": {"Code": "404"}}, "head_bucket"
        )
        client.ensure_bucket()
        mock_boto3.client.return_value.create_bucket.assert_called_once_with(Bucket="test-bucket")

    @patch("homelab.connect.s3.client.boto3")
    def test_upload_bytes(self, mock_boto3):
        client = S3Client()
        client.upload_bytes(key="test/key.txt", data=b"hello world", content_type="text/plain")
        mock_boto3.client.return_value.put_object.assert_called_once()

    @patch("homelab.connect.s3.client.boto3")
    def test_download_object(self, mock_boto3):
        client = S3Client()
        mock_boto3.client.return_value.get_object.return_value = {"Body": BytesIO(b"data")}
        client.download_object("test/key.txt", "/tmp/test_dl.txt")
        mock_boto3.client.return_value.get_object.assert_called_once_with(
            Bucket="test-bucket", Key="test/key.txt"
        )

    @patch("homelab.connect.s3.client.boto3")
    def test_list_objects(self, mock_boto3):
        client = S3Client()
        paginator = MagicMock()
        paginator.paginate.return_value = [
            {"Contents": [{"Key": "a/1.txt"}, {"Key": "a/2.txt"}]}
        ]
        mock_boto3.client.return_value.get_paginator.return_value = paginator

        keys = client.list_objects("a/")
        self.assertEqual(keys, ["a/1.txt", "a/2.txt"])
        mock_boto3.client.return_value.get_paginator.assert_called_once_with("list_objects_v2")

    @patch("homelab.connect.s3.client.boto3")
    def test_object_exists_true(self, mock_boto3):
        client = S3Client()
        mock_boto3.client.return_value.head_object.return_value = {}
        self.assertTrue(client.object_exists("test/key.txt"))

    @patch("homelab.connect.s3.client.boto3")
    def test_object_exists_false_404(self, mock_boto3):
        client = S3Client()
        exc = ClientError({"Error": {"Code": "404"}}, "head_object")
        mock_boto3.client.return_value.head_object.side_effect = exc
        self.assertFalse(client.object_exists("test/missing.txt"))

    @patch("homelab.connect.s3.client.boto3")
    def test_write_parquet(self, mock_boto3):
        client = S3Client()
        paginator = MagicMock()
        paginator.paginate.return_value = [{"Contents": []}]
        mock_boto3.client.return_value.get_paginator.return_value = paginator

        df = pd.DataFrame({"x": [1, 2, 3]})
        client.write_parquet("ds", df, branch="main", mode="snapshot")
        mock_boto3.client.return_value.put_object.assert_called_once()

    @patch("homelab.connect.s3.client.boto3")
    def test_write_parquet_invalid_mode(self, mock_boto3):
        client = S3Client()
        df = pd.DataFrame({"x": [1]})
        with self.assertRaises(ValueError):
            client.write_parquet("ds", df, branch="main", mode="invalid")

    @patch("homelab.connect.s3.client.boto3")
    def test_read_parquet(self, mock_boto3):
        client = S3Client()
        df = pd.DataFrame({"x": [1, 2, 3]})
        buf = BytesIO()
        df.to_parquet(buf)
        buf.seek(0)

        paginator = MagicMock()
        paginator.paginate.return_value = [
            {"Contents": [{"Key": "ds/main/part-000.parquet"}]}
        ]
        mock_boto3.client.return_value.get_paginator.return_value = paginator
        mock_boto3.client.return_value.get_object.return_value = {"Body": buf}

        result = client.read_parquet("ds", "main")
        self.assertEqual(len(result), 3)
        self.assertListEqual(result["x"].tolist(), [1, 2, 3])

    @patch("homelab.connect.s3.client.boto3")
    def test_delete(self, mock_boto3):
        client = S3Client()
        paginator = MagicMock()
        paginator.paginate.return_value = [
            {"Contents": [{"Key": "ds/main/a.txt"}, {"Key": "ds/main/b.txt"}]}
        ]
        mock_boto3.client.return_value.get_paginator.return_value = paginator

        client.delete("ds", "main")
        self.assertEqual(mock_boto3.client.return_value.delete_object.call_count, 2)

    @patch("homelab.connect.s3.client.boto3")
    def test_object_exists_handles_generic_exception(self, mock_boto3):
        client = S3Client()
        mock_boto3.client.return_value.head_object.side_effect = Exception("network error")
        self.assertFalse(client.object_exists("test/key.txt"))


class TestS3Storage(unittest.TestCase):
    def setUp(self):
        self.env_patcher = patch.dict(os.environ, {
            "HOMELAB_S3_ACCESS_KEY": "test-access",
            "HOMELAB_S3_SECRET_KEY": "test-secret",
            "HOMELAB_S3_BUCKET": "test-bucket",
        })
        self.env_patcher.start()

    def tearDown(self):
        self.env_patcher.stop()

    @patch("homelab.storage_backends.s3.S3Client")
    def test_init(self, mock_s3_client_cls):
        storage = S3Storage()
        mock_s3_client_cls.assert_called_once()
        self.assertIs(storage.client, mock_s3_client_cls.return_value)

    @patch("homelab.storage_backends.s3.S3Client")
    def test_read_parquet(self, mock_s3_client_cls):
        storage = S3Storage()
        mock_s3_client_cls.return_value.read_parquet.return_value = pd.DataFrame({"a": [1]})
        result = storage.read_parquet("ds", "main")
        mock_s3_client_cls.return_value.read_parquet.assert_called_once_with("ds", "main")
        self.assertIsInstance(result, pd.DataFrame)

    @patch("homelab.storage_backends.s3.S3Client")
    def test_write_parquet_overwrite(self, mock_s3_client_cls):
        storage = S3Storage()
        df = pd.DataFrame({"a": [1]})
        storage.write_parquet("ds", df, "main", mode="overwrite")
        mock_s3_client_cls.return_value.write_parquet.assert_called_once_with(
            "ds", df, branch="main", mode="snapshot"
        )

    @patch("homelab.storage_backends.s3.S3Client")
    def test_delete(self, mock_s3_client_cls):
        storage = S3Storage()
        storage.delete("ds", "main")
        mock_s3_client_cls.return_value.delete.assert_called_once_with(
            dataset_path="ds", branch="main"
        )

    @patch("homelab.storage_backends.s3.S3Client")
    def test_list_objects(self, mock_s3_client_cls):
        storage = S3Storage()
        mock_s3_client_cls.return_value.list_objects.return_value = ["a/1.txt", "a/2.txt"]
        keys = storage.list_objects("a/")
        self.assertEqual(keys, ["a/1.txt", "a/2.txt"])

    @patch("homelab.storage_backends.s3.S3Client")
    def test_upload_bytes(self, mock_s3_client_cls):
        storage = S3Storage()
        storage.upload_bytes("key", b"data", "text/plain")
        mock_s3_client_cls.return_value.upload_bytes.assert_called_once_with(
            key="key", data=b"data", content_type="text/plain"
        )

    @patch("homelab.storage_backends.s3.S3Client")
    def test_download_object(self, mock_s3_client_cls):
        storage = S3Storage()
        storage.download_object("key", "/tmp/dst")
        mock_s3_client_cls.return_value.download_object.assert_called_once_with(
            key="key", destination="/tmp/dst"
        )

    @patch("homelab.storage_backends.s3.S3Client")
    def test_object_exists(self, mock_s3_client_cls):
        storage = S3Storage()
        mock_s3_client_cls.return_value.object_exists.return_value = True
        self.assertTrue(storage.object_exists("key"))
        mock_s3_client_cls.return_value.object_exists.assert_called_once_with(key="key", bucket=None)

    @patch("homelab.storage_backends.s3.S3Client")
    def test_read_blob(self, mock_s3_client_cls):
        storage = S3Storage()
        mock_s3_client_cls.return_value.default_bucket = "test-bucket"
        mock_response = {"Body": BytesIO(b"blob-data")}
        mock_s3_client_cls.return_value.client.get_object.return_value = mock_response

        data = storage.read_blob("ds", "main", "file.txt")
        self.assertEqual(data, b"blob-data")
        mock_s3_client_cls.return_value.client.get_object.assert_called_once_with(
            Bucket="test-bucket", Key="ds/main/file.txt"
        )

    @patch("homelab.storage_backends.s3.S3Client")
    def test_read_blob_not_found(self, mock_s3_client_cls):
        storage = S3Storage()
        mock_s3_client_cls.return_value.default_bucket = "test-bucket"
        mock_s3_client_cls.return_value.client.get_object.side_effect = Exception("not found")

        with self.assertRaises(FileNotFoundError):
            storage.read_blob("ds", "main", "missing.txt")

    @patch("homelab.storage_backends.s3.S3Client")
    def test_write_blob_str(self, mock_s3_client_cls):
        storage = S3Storage()
        storage.write_blob("ds", "main", "hello.txt", "text-data")
        mock_s3_client_cls.return_value.upload_bytes.assert_called_once_with(
            key="ds/main/hello.txt", data=b"text-data", content_type="text/plain"
        )

    @patch("homelab.storage_backends.s3.S3Client")
    def test_write_blob_bytes(self, mock_s3_client_cls):
        storage = S3Storage()
        storage.write_blob("ds", "main", "data.bin", b"\x00\x01\x02")
        mock_s3_client_cls.return_value.upload_bytes.assert_called_once_with(
            key="ds/main/data.bin", data=b"\x00\x01\x02", content_type="application/octet-stream"
        )

    @patch("homelab.storage_backends.s3.S3Client")
    def test_write_blob_json(self, mock_s3_client_cls):
        storage = S3Storage()
        storage.write_blob("ds", "main", "meta.json", '{"a":1}')
        mock_s3_client_cls.return_value.upload_bytes.assert_called_once_with(
            key="ds/main/meta.json", data=b'{"a":1}', content_type="application/json"
        )

    @patch("homelab.storage_backends.s3.S3Client")
    def test_list_blobs(self, mock_s3_client_cls):
        storage = S3Storage()
        mock_s3_client_cls.return_value.list_objects.return_value = [
            "ds/main/file1.txt",
            "ds/main/file2.txt",
            "ds/main/_metadata.json",
        ]
        blobs = storage.list_blobs("ds", "main")
        self.assertEqual(blobs, ["file1.txt", "file2.txt"])

    @patch("homelab.storage_backends.s3.S3Client")
    def test_download_metadata_file(self, mock_s3_client_cls):
        storage = S3Storage()
        mock_s3_client_cls.return_value.default_bucket = "test-bucket"
        mock_s3_client_cls.return_value.client.get_object.return_value = {
            "Body": BytesIO(json.dumps({"key": "val"}).encode())
        }

        meta = storage.download_metadata_file("ds", "main", "_branch.json")
        self.assertEqual(meta, {"key": "val"})
        mock_s3_client_cls.return_value.client.get_object.assert_called_once_with(
            Bucket="test-bucket", Key="ds/main/_branch.json"
        )

    @patch("homelab.storage_backends.s3.S3Client")
    def test_download_metadata_file_dataset(self, mock_s3_client_cls):
        storage = S3Storage()
        mock_s3_client_cls.return_value.default_bucket = "test-bucket"
        response_mock = {"Body": BytesIO(json.dumps({"uuid": "abc"}).encode())}
        mock_s3_client_cls.return_value.client.get_object.return_value = response_mock

        meta = storage.download_metadata_file("ds", "main", "_dataset.json")
        self.assertEqual(meta, {"uuid": "abc"})
        mock_s3_client_cls.return_value.client.get_object.assert_called_once_with(
            Bucket="test-bucket", Key="ds/_dataset.json"
        )

    @patch("homelab.storage_backends.s3.S3Client")
    def test_upload_metadata_file_branch(self, mock_s3_client_cls):
        storage = S3Storage()
        storage.upload_metadata_file("ds", "main", "_branch.json", {"ts": "now"})
        expected_data = json.dumps({"ts": "now"}, indent=2).encode("utf-8")
        mock_s3_client_cls.return_value.upload_bytes.assert_called_once_with(
            key="ds/main/_branch.json",
            data=expected_data,
            content_type="application/json",
        )

    @patch("homelab.storage_backends.s3.S3Client")
    def test_upload_metadata_file_dataset(self, mock_s3_client_cls):
        storage = S3Storage()
        storage.upload_metadata_file("ds", "main", "_dataset.json", {"uuid": "xyz"})
        expected_data = json.dumps({"uuid": "xyz"}, indent=2).encode("utf-8")
        mock_s3_client_cls.return_value.upload_bytes.assert_called_once_with(
            key="ds/_dataset.json",
            data=expected_data,
            content_type="application/json",
        )

    @patch("homelab.storage_backends.s3.S3Client")
    def test_download_metadata_not_found(self, mock_s3_client_cls):
        storage = S3Storage()
        mock_s3_client_cls.return_value.default_bucket = "test-bucket"
        mock_s3_client_cls.return_value.client.get_object.side_effect = Exception("missing")

        with self.assertRaises(FileNotFoundError):
            storage.download_metadata_file("ds", "main", "_branch.json")


class TestS3FactoryIntegration(unittest.TestCase):
    def setUp(self):
        self.env_patcher = patch.dict(os.environ, {
            "HOMELAB_STORAGE_BACKEND": "s3",
            "HOMELAB_S3_ACCESS_KEY": "test-access",
            "HOMELAB_S3_SECRET_KEY": "test-secret",
            "HOMELAB_S3_BUCKET": "test-bucket",
        })
        self.env_patcher.start()

    def tearDown(self):
        self.env_patcher.stop()

    def test_object_storage_available_s3(self):
        self.assertTrue(object_storage_available("s3"))

    def test_object_storage_available_s3_no_creds(self):
        with patch.dict(os.environ, {
            "HOMELAB_S3_ACCESS_KEY": "",
            "HOMELAB_S3_SECRET_KEY": "",
        }, clear=False):
            self.assertFalse(object_storage_available("s3"))

    @patch("homelab.storage_backends.s3.S3Client")
    def test_get_storage_returns_s3(self, mock_s3_client_cls):
        storage = get_storage()
        self.assertIsInstance(storage, S3Storage)

    @patch("homelab.storage_backends.s3.S3Client")
    def test_get_object_storage_returns_s3(self, mock_s3_client_cls):
        storage = get_object_storage()
        self.assertIsInstance(storage, S3Storage)

    def test_get_storage_fallback_to_local(self):
        with patch.dict(os.environ, {
            "HOMELAB_STORAGE_BACKEND": "s3",
            "HOMELAB_S3_ACCESS_KEY": "",
            "HOMELAB_S3_SECRET_KEY": "",
            "HOMELAB_S3_BUCKET": "",
        }, clear=False):
            storage = get_storage()
            from homelab.storage_backends.local import LocalStorage
            self.assertIsInstance(storage, LocalStorage)

    def test_use_blob_storage_with_s3_backend(self):
        from homelab.storage.factory import use_blob_storage
        self.assertTrue(use_blob_storage())

    def test_use_blob_storage_with_s3_missing_creds(self):
        from homelab.storage.factory import use_blob_storage
        with patch.dict(os.environ, {
            "HOMELAB_S3_ACCESS_KEY": "",
            "HOMELAB_S3_SECRET_KEY": "",
        }, clear=False):
            self.assertFalse(use_blob_storage())
