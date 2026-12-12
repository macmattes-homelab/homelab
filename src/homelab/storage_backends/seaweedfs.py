from __future__ import annotations

from io import BytesIO

from botocore.exceptions import ClientError

from homelab.connect.config.manager import get_env
from homelab.connect.seaweedfs.client import SeaweedFSClient
from homelab.storage_backends.object_base import ObjectStorage


class SeaweedFSObjectStorage(ObjectStorage):
    def __init__(self, bucket: str | None = None) -> None:
        endpoint = get_env("HOMELAB_SEAWEEDFS_ENDPOINT", default="http://localhost:8333")
        access_key = get_env("HOMELAB_SEAWEEDFS_ACCESS_KEY", default="")
        secret_key = get_env("HOMELAB_SEAWEEDFS_SECRET_KEY", default="")
        bucket = bucket or get_env("HOMELAB_SEAWEEDFS_BUCKET")
        if not bucket:
            raise ValueError("[SeaweedFSObjectStorage] kein Bucket konfiguriert")

        self.bucket = bucket
        self.client = SeaweedFSClient(
            endpoint=endpoint,
            access_key=access_key,
            secret_key=secret_key,
        )
        self.client.ensure_bucket(bucket)

    def list_objects(self, prefix: str) -> list[str]:
        """Listet alle Objekt-Keys unter prefix.

        SeaweedFS liefert bei list_objects_v2 einen unbrauchbaren
        NextContinuationToken (Praefix + letzter Key), wodurch die
        Pagination nach 1000 Objekten endet. Deshalb explizit mit
        StartAfter blaettern - das funktioniert auch mit aelteren
        SeaweedFS-Versionen.
        """
        keys: list[str] = []
        start_after: str | None = None
        while True:
            kwargs: dict[str, object] = {
                "Bucket": self.bucket,
                "Prefix": prefix,
                "MaxKeys": 1000,
            }
            if start_after:
                kwargs["StartAfter"] = start_after
            page = self.client.client.list_objects_v2(**kwargs)
            contents = page.get("Contents", [])
            keys.extend(obj["Key"] for obj in contents)
            if not page.get("IsTruncated") or not contents:
                break
            start_after = contents[-1]["Key"]
        return keys

    def upload_bytes(
        self,
        key: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> None:
        self.client.client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=BytesIO(data),
            ContentType=content_type,
        )

    def download_object(self, key: str, destination: str) -> None:
        response = self.client.client.get_object(Bucket=self.bucket, Key=key)
        with open(destination, "wb") as fh:
            fh.write(response["Body"].read())

    def object_exists(self, key: str, bucket: str | None = None) -> bool:
        try:
            self.client.client.head_object(Bucket=bucket or self.bucket, Key=key)
            return True
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            return code in ("404", "NoSuchKey")
        except Exception:  # noqa: BLE001  # object_exists ist defensiv: jeder Fehler heißt "nicht vorhanden"
            return False

    def delete(self, path: str, branch: str) -> None:
        prefix = f"{path}/{branch}/"
        keys = self.list_objects(prefix)
        for key in keys:
            self.client.client.delete_object(Bucket=self.bucket, Key=key)
