from __future__ import annotations

from io import BytesIO
from uuid import uuid4

import boto3
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from botocore.client import Config
from botocore.exceptions import ClientError

from homelab.connect.config.manager import get_env


class S3Client:
    """
    Generic S3 client using boto3.

    Supports both AWS S3 and any S3-compatible storage (MinIO, SeaweedFS, etc.)
    via the optional endpoint_url parameter.

    Environment variables:
      HOMELAB_S3_ENDPOINT   – optional, set for S3-compatible services
      HOMELAB_S3_ACCESS_KEY
      HOMELAB_S3_SECRET_KEY
      HOMELAB_S3_BUCKET
      HOMELAB_S3_REGION     – default "us-east-1"
    """

    def __init__(
        self,
        endpoint: str | None = None,
        access_key: str | None = None,
        secret_key: str | None = None,
        bucket: str | None = None,
        region: str | None = None,
    ):
        self.endpoint = endpoint or get_env("HOMELAB_S3_ENDPOINT", default=None)
        self.access_key = access_key or get_env("HOMELAB_S3_ACCESS_KEY", default="")
        self.secret_key = secret_key or get_env("HOMELAB_S3_SECRET_KEY", default="")
        self.default_bucket = bucket or get_env("HOMELAB_S3_BUCKET")
        self.region = region or get_env("HOMELAB_S3_REGION", default="us-east-1")

        if not self.default_bucket:
            raise ValueError("[S3Client] kein Bucket konfiguriert (HOMELAB_S3_BUCKET)")

        kwargs: dict = {
            "service_name": "s3",
            "aws_access_key_id": self.access_key,
            "aws_secret_access_key": self.secret_key,
            "config": Config(signature_version="s3v4"),
            "region_name": self.region,
        }
        if self.endpoint:
            kwargs["endpoint_url"] = self.endpoint

        self.client = boto3.client(**kwargs)

    def ensure_bucket(self, bucket: str | None = None) -> None:
        bucket = bucket or self.default_bucket
        if not bucket:
            raise ValueError("[S3Client] kein Bucket angegeben")
        try:
            self.client.head_bucket(Bucket=bucket)
        except ClientError:
            self.client.create_bucket(Bucket=bucket)

    def upload_bytes(
        self,
        key: str,
        data: bytes,
        content_type: str = "application/octet-stream",
        bucket: str | None = None,
    ) -> None:
        bucket = bucket or self.default_bucket
        self.ensure_bucket(bucket)
        self.client.put_object(
            Bucket=bucket,
            Key=key,
            Body=BytesIO(data),
            ContentType=content_type,
        )

    def download_object(
        self,
        key: str,
        destination: str,
        bucket: str | None = None,
    ) -> None:
        bucket = bucket or self.default_bucket
        response = self.client.get_object(Bucket=bucket, Key=key)
        with open(destination, "wb") as f:
            f.write(response["Body"].read())

    def list_objects(self, prefix: str, bucket: str | None = None) -> list[str]:
        bucket = bucket or self.default_bucket
        keys: list[str] = []
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
            for obj in page.get("Contents", []):
                keys.append(obj["Key"])
        return keys

    def object_exists(self, key: str, bucket: str | None = None) -> bool:
        bucket = bucket or self.default_bucket
        try:
            self.client.head_object(Bucket=bucket, Key=key)
            return True
        except ClientError:
            return False
        except Exception:  # noqa: BLE001  # object_exists ist defensiv: jeder Fehler heißt "nicht vorhanden"
            return False

    def write_parquet(
        self,
        dataset_path: str,
        df: pd.DataFrame,
        branch: str,
        bucket: str | None = None,
        mode: str = "snapshot",
    ) -> None:
        if mode not in ("snapshot", "append"):
            raise ValueError("mode must be 'snapshot' or 'append'")

        bucket = bucket or self.default_bucket
        self.ensure_bucket(bucket)
        prefix = f"{dataset_path}/{branch}"

        if mode == "snapshot":
            for key in self.list_objects(prefix=prefix, bucket=bucket):
                self.client.delete_object(Bucket=bucket, Key=key)

        table = pa.Table.from_pandas(df)
        buf = BytesIO()
        pq.write_table(table, buf)
        buf.seek(0)

        key = f"{prefix}/part-{uuid4().hex}.parquet"
        self.client.put_object(
            Bucket=bucket,
            Key=key,
            Body=buf,
            ContentType="application/octet-stream",
        )

    def read_parquet(
        self,
        dataset_path: str,
        branch: str,
        bucket: str | None = None,
    ) -> pd.DataFrame:
        bucket = bucket or self.default_bucket
        prefix = f"{dataset_path}/{branch}"
        dfs: list[pd.DataFrame] = []

        for key in self.list_objects(prefix=prefix, bucket=bucket):
            if not key.endswith(".parquet"):
                continue
            response = self.client.get_object(Bucket=bucket, Key=key)
            buf = BytesIO(response["Body"].read())
            dfs.append(pq.read_table(buf).to_pandas())

        return pd.concat(dfs, ignore_index=True) if dfs else pd.DataFrame()

    def delete(self, dataset_path: str, branch: str, bucket: str | None = None) -> None:
        bucket = bucket or self.default_bucket
        prefix = f"{dataset_path}/{branch}"
        for key in self.list_objects(prefix=prefix, bucket=bucket):
            self.client.delete_object(Bucket=bucket, Key=key)
