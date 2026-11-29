import posixpath
import re
from io import BytesIO
from uuid import uuid4

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from minio import Minio
from minio.error import S3Error

from homelab.connect.config.manager import get_env
from homelab.connect.util.helper import get_branch, get_bucket


def s3_path(*parts):
    """Hilfsfunktion für konsistente S3-Pfadbildung."""
    return posixpath.join(*(p.strip("/") for p in parts if p))


class MinioClient:
    def __init__(self, endpoint=None, access_key=None, secret_key=None, bucket=None):

        # 2️⃣ Endpoint (ENV > Vault)
        original_endpoint = (
            endpoint
            or get_env(
                "HOMELAB_MINIO_ENDPOINT"
            )
        )
        if not isinstance(original_endpoint, str) or not original_endpoint:
            raise ValueError("[MinioClient] ❌ Kein gültiger Endpoint angegeben.")

        self.secure = original_endpoint.startswith("https://")
        self.endpoint = re.sub(r"^https?://", "", original_endpoint)

        # 3️⃣ Credentials
        self.access_key = access_key or get_env(
            "HOMELAB_MINIO_ACCESS_KEY"
        )
        self.secret_key = secret_key or get_env(
            "HOMELAB_MINIO_SECRET_KEY"
        )

        # 4️⃣ Bucket
        self.default_bucket = bucket or get_env(
            "HOMELAB_MINIO_BUCKET"
        )

        # 5️⃣ MinIO-Client (kein boto3!)
        self.client = Minio(
            self.endpoint,
            access_key=self.access_key,
            secret_key=self.secret_key,
            secure=self.secure,
        )

    # ------------------------------------------------------------------

    def ensure_bucket(self, bucket: str | None = None):
        bucket = bucket or self.default_bucket or get_bucket()
        if not bucket:
            raise ValueError("[MinioClient] ❌ Kein Bucket angegeben oder konfiguriert.")
        if not self.client.bucket_exists(bucket):
            print(f"[INFO] Bucket '{bucket}' nicht gefunden – wird erstellt …")
            self.client.make_bucket(bucket)

    # ------------------------------------------------------------------

    def upload_file(self, bucket: str, key: str, file_path: str) -> None:
        """Lädt eine Datei von der Festplatte in den Bucket hoch."""
        bucket = self._get_bucket(bucket)
        self.ensure_bucket(bucket)
        self.client.fput_object(bucket, key, file_path)

    def upload_bytes(self, key: str, data: bytes, content_type="application/octet-stream", bucket=None):
        bucket = self._get_bucket(bucket)
        self.ensure_bucket(bucket)
        bio = BytesIO(data)
        self.client.put_object(bucket, key, bio, length=len(data), content_type=content_type)

    def download_object(self, key, destination, bucket=None):
        bucket = self._get_bucket(bucket)
        response = self.client.get_object(bucket, key)
        with open(destination, "wb") as f:
            f.write(response.read())
        response.close()
        response.release_conn()

    def list_objects(self, bucket=None, prefix=None):
        bucket = self._get_bucket(bucket)
        objs = self.client.list_objects(bucket, prefix=prefix or "", recursive=True)
        return [obj.object_name for obj in objs]

    def object_exists(self, key, bucket=None):
        bucket = self._get_bucket(bucket)
        try:
            self.client.stat_object(bucket, key)
            return True
        except S3Error:
            return False

    def get_object_size(self, key, bucket=None):
        bucket = self._get_bucket(bucket)
        stat = self.client.stat_object(bucket, key)
        return stat.size

    # ------------------------------------------------------------------
    # 📦 Parquet-Support
    # ------------------------------------------------------------------

    def write_parquet(self, dataset_path, df, branch=None, bucket=None, mode="snapshot"):
        if mode not in ("snapshot", "append"):
            raise ValueError("Invalid mode. Must be 'snapshot' or 'append'.")

        bucket = self._get_bucket(bucket)
        self.ensure_bucket(bucket)
        branch = branch or get_branch()
        prefix = s3_path(dataset_path, branch)

        if mode == "snapshot":
            for obj in self.list_objects(bucket=bucket, prefix=prefix):
                self.client.remove_object(bucket, obj)
                print(f"🗑️  [snapshot] Deleted: {obj}")

        table = pa.Table.from_pandas(df)
        buf = BytesIO()
        pq.write_table(table, buf)
        buf.seek(0)
        key = s3_path(prefix, f"part-{uuid4().hex}.parquet")
        self.client.put_object(bucket, key, buf, length=buf.getbuffer().nbytes)

    def read_parquet(self, dataset_path, branch=None, bucket=None):
        bucket = self._get_bucket(bucket)
        branch = branch or get_branch()
        prefix = s3_path(dataset_path, branch)
        dfs = []
        for key in self.list_objects(bucket=bucket, prefix=prefix):
            if not key.endswith(".parquet"):
                continue
            resp = self.client.get_object(bucket, key)
            buf = BytesIO(resp.read())
            dfs.append(pq.read_table(buf).to_pandas())
            resp.close()
            resp.release_conn()
        return pd.concat(dfs, ignore_index=True) if dfs else pd.DataFrame()

    # ------------------------------------------------------------------

    def delete(self, key=None, dataset_path=None, branch=None, bucket=None):
        bucket = self._get_bucket(bucket)
        if key:
            self.client.remove_object(bucket, key)
            print(f"🗑️  Deleted: {key}")
        elif dataset_path:
            branch = branch or get_branch()
            prefix = s3_path(dataset_path, branch)
            objs = [o.object_name for o in self.client.list_objects(bucket, prefix=prefix, recursive=True)]
            for obj in objs:
                self.client.remove_object(bucket, obj)
                print(f"🗑️  Deleted: {obj}")
        else:
            raise ValueError("Either key or dataset_path required")

    # ------------------------------------------------------------------

    def _get_bucket(self, bucket: str | None = None) -> str:
        bucket = bucket or self.default_bucket
        if not bucket:
            raise ValueError("Bucket not specified and no default bucket set.")
        return bucket
