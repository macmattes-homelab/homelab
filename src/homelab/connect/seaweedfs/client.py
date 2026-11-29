
import boto3
from botocore.client import Config
from botocore.exceptions import ClientError

from homelab.connect.config.manager import get_env


class SeaweedFSClient:
    """
    Client für SeaweedFS via S3-API.
    Verhält sich analog zum MinioClient, nutzt aber boto3 für maximale Kompatibilität.
    """
    def __init__(
        self,
        endpoint: str | None = None,
        access_key: str | None = None,
        secret_key: str | None = None,
        bucket: str | None = None,
        region: str = "us-east-1",
    ):
        self.endpoint = endpoint or get_env("HOMELAB_SEAWEEDFS_ENDPOINT", default="http://localhost:8333")
        self.access_key = access_key or get_env("HOMELAB_SEAWEEDFS_ACCESS_KEY", default="")
        self.secret_key = secret_key or get_env("HOMELAB_SEAWEEDFS_SECRET_KEY", default="")
        self.bucket = bucket or get_env("HOMELAB_SEAWEEDFS_BUCKET", default="homelab-dev")
        self.region = region

        # SeaweedFS S3 API ist kompatibel mit boto3
        self.client = boto3.client(
            "s3",
            endpoint_url=self.endpoint,
            aws_access_key_id=self.access_key,
            aws_secret_access_key=self.secret_key,
            config=Config(signature_version="s3v4"),
            region_name=self.region,
        )

    def list_buckets(self) -> list[str]:
        """Listet alle verfügbaren Buckets auf."""
        response = self.client.list_buckets()
        return [b["Name"] for b in response.get("Buckets", [])]

    def ensure_bucket(self, bucket_name: str) -> None:
        """Stellt sicher, dass der Bucket existiert (analog zu MinioClient)."""
        try:
            self.client.head_bucket(Bucket=bucket_name)
        except ClientError:
            # Versuchen zu erstellen, falls nicht existent (404)
            self.client.create_bucket(Bucket=bucket_name)

    def upload_file(self, bucket: str, object_name: str, file_path: str) -> None:
        """Lädt eine lokale Datei in den SeaweedFS Cluster hoch."""
        # Signatur angepasst an MinioClient: bucket, key, file_path
        self.client.upload_file(file_path, bucket, object_name)

    def download_file(self, bucket: str, object_name: str, file_path: str) -> None:
        """Lädt eine Datei aus dem SeaweedFS Cluster herunter."""
        self.client.download_file(bucket, object_name, file_path)
