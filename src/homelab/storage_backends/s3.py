from __future__ import annotations

import json
from typing import Any

import pandas as pd

from homelab.connect.s3.client import S3Client

from .base import Storage
from .object_base import ObjectStorage


class S3Storage(Storage, ObjectStorage):
    """
    Generic S3 storage backend using boto3.

    Implements both Storage (parquet read/write) and ObjectStorage
    (generic blob) interfaces for AWS S3 and S3-compatible services.

    Attributes:
        client (S3Client): boto3-based S3 client.
    """

    def __init__(self, bucket: str | None = None) -> None:
        """Initialisiert den S3Storage.

        Args:
            bucket: Optionaler Per-Dataset-Bucket-Override. Ohne Angabe gilt
                der ENV-Bucket (``HOMELAB_S3_BUCKET``).
        """
        self.client: S3Client = S3Client(bucket=bucket)
        self.bucket: str | None = self.client.default_bucket

    def read_parquet(self, path: str, branch: str) -> pd.DataFrame:
        return self.client.read_parquet(path, branch)

    def write_parquet(
        self,
        path: str,
        df: pd.DataFrame,
        branch: str,
        mode: str = "overwrite",
    ) -> None:
        write_mode = "snapshot" if mode == "overwrite" else mode
        self.client.write_parquet(path, df, branch=branch, mode=write_mode)

    def delete(self, path: str, branch: str) -> None:
        self.client.delete(dataset_path=path, branch=branch)

    def list_objects(self, prefix: str) -> list[str]:
        return self.client.list_objects(prefix=prefix)

    def upload_bytes(
        self,
        key: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> None:
        self.client.upload_bytes(key=key, data=data, content_type=content_type)

    def download_object(self, key: str, destination: str) -> None:
        self.client.download_object(key=key, destination=destination)

    def object_exists(self, key: str, bucket: str | None = None) -> bool:
        return self.client.object_exists(key=key, bucket=bucket)

    def read_blob(self, path: str, branch: str, filename: str) -> bytes:
        key = f"{path}/{branch}/{filename}"
        bucket = self.client.default_bucket
        try:
            response = self.client.client.get_object(Bucket=bucket, Key=key)
            data = response["Body"].read()
            return data
        except Exception as e:
            raise FileNotFoundError(f"Blob {key} not found: {e}") from e

    def write_blob(self, path: str, branch: str, filename: str, data: bytes | str) -> None:
        key = f"{path}/{branch}/{filename}"
        if isinstance(data, str):
            data = data.encode("utf-8")

        content_type = "application/octet-stream"
        if filename.endswith(".json"):
            content_type = "application/json"
        elif filename.endswith((".txt", ".csv")):
            content_type = "text/plain"

        self.upload_bytes(key, data, content_type)

    def list_blobs(self, path: str, branch: str) -> list[str]:
        prefix = f"{path}/{branch}/"
        all_keys = self.list_objects(prefix)
        blobs = []
        for key in all_keys:
            if key.startswith(prefix):
                rel = key[len(prefix):]
                if rel and not rel.startswith("_"):
                    blobs.append(rel)
        return blobs

    def download_metadata_file(
        self,
        path: str,
        branch: str,
        filename: str,
    ) -> dict[str, Any]:
        if filename == "_dataset.json":
            object_key = f"{path}/{filename}"
        else:
            object_key = f"{path}/{branch}/{filename}"
        bucket = self.client.default_bucket
        try:
            response = self.client.client.get_object(Bucket=bucket, Key=object_key)
            body = response["Body"].read()
            return json.loads(body.decode("utf-8"))
        except Exception as e:  # noqa: BLE001  # boto kann beliebige Fehler werfen, wird als FileNotFoundError weitergereicht
            raise FileNotFoundError(
                f"Metadaten-Datei {object_key} nicht gefunden: {e}"
            ) from None

    def upload_metadata_file(
        self,
        path: str,
        branch: str,
        filename: str,
        metadata: dict[str, Any],
    ) -> None:
        if filename == "_dataset.json":
            object_key = f"{path}/{filename}"
        else:
            object_key = f"{path}/{branch}/{filename}"
        data = json.dumps(metadata, indent=2).encode("utf-8")
        self.client.upload_bytes(
            key=object_key,
            data=data,
            content_type="application/json",
        )
