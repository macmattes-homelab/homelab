# File: homelab/storage_backends/blob.py

import json
from typing import Any

import pandas as pd

from homelab.connect.minio.client import MinioClient

from .base import Storage
from .object_base import ObjectStorage


class BlobStorage(Storage, ObjectStorage):
    """
    Blob-Storage Adapter für MinIO:
      - Parquet-Lesen/Schreiben
      - JSON-Metadaten lesen/schreiben (Dataset vs. Branch)
      - Objekte auflisten, Existenz prüfen, Löschen

    Attributes:
        client (MinioClient): MinIO-Client zum Zugriff auf S3-kompatible Objekte.
    """

    def __init__(self, bucket: str | None = None) -> None:
        """
        Initialisiert den BlobStorage mit einem MinioClient.

        Args:
            bucket: Optionaler Per-Dataset-Bucket-Override. Ohne Angabe gilt
                der ENV-Bucket (``HOMELAB_MINIO_BUCKET``).

        Example:
            >>> blob = BlobStorage()
            >>> isinstance(blob.client, MinioClient)
            True
        """
        self.client: MinioClient = MinioClient()
        if bucket:
            self.client.default_bucket = bucket
        self.bucket: str | None = self.client.default_bucket

    def read_parquet(self, path: str, branch: str) -> pd.DataFrame:
        """
        Liest eine Parquet-Tabelle aus MinIO und gibt sie als Pandas DataFrame zurück.

        Args:
            path (str): Logischer Dataset-Pfad (z.B. "sales").
            branch (str): Branch-Name (z.B. "main" oder "dev").

        Returns:
            pd.DataFrame: Geladene Tabelle.

        Raises:
            Exception: Weitergeleitete Fehler aus MinioClient.read_parquet().

        Example:
            >>> blob = BlobStorage()
            >>> df = blob.read_parquet("sales", "main")
            >>> isinstance(df, pd.DataFrame)
            True
        """
        return self.client.read_parquet(path, branch)

    def write_parquet(
        self,
        path: str,
        df: pd.DataFrame,
        branch: str,
        mode: str = "overwrite"
    ) -> None:
        """
        Schreibt ein Pandas DataFrame als Parquet-Dateien nach MinIO.

        Args:
            path (str): Logischer Dataset-Pfad (z.B. "sales").
            df (pd.DataFrame): Zu schreibendes DataFrame.
            branch (str): Branch-Name (z.B. "main" oder "dev").
            mode (str): Schreibmodus:
                - "overwrite": bestehende Dateien ersetzen
                - "append": Dateien anhängen
                - "ignore": nichts tun, wenn Daten existieren
                - "errorIfExists": Fehler werfen, wenn schon Daten existieren

        Raises:
            Exception: Weitergeleitete Fehler aus MinioClient.write_parquet().

        Example:
            >>> blob = BlobStorage()
            >>> blob.write_parquet("sales", df, "main", mode="append")
        """
        write_mode = mode
        if mode == "overwrite":
            write_mode = "snapshot"
        self.client.write_parquet(path, df, branch=branch, mode=write_mode)

    def delete(self, path: str, branch: str) -> None:
        """
        Löscht alle Objekte unter <path>/<branch>/ im Bucket.

        Args:
            path (str): Dataset-Pfad (z.B. "sales").
            branch (str): Branch-Name (z.B. "main").

        Raises:
            Exception: Weitergeleitete Fehler aus MinioClient.delete().

        Example:
            >>> blob = BlobStorage()
            >>> blob.delete("sales", "old-branch")
        """
        self.client.delete(dataset_path=path, branch=branch)

    def list_objects(self, prefix: str) -> list[str]:
        """
        Listet alle Objekt-Schlüssel in MinIO auf, die mit dem gegebenen Prefix beginnen.

        Args:
            prefix (str): Schlüssel-Prefix (z.B. "sales/main/").

        Returns:
            List[str]: Liste der vollständigen Objekt-Schlüssel.

        Raises:
            Exception: Weitergeleitete Fehler aus MinioClient.list_objects().

        Example:
            >>> blob = BlobStorage()
            >>> keys = blob.list_objects("sales/main/")
            >>> "sales/main/part-000.parquet" in keys
            True
        """
        return self.client.list_objects(prefix=prefix)

    def upload_bytes(
        self,
        key: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> None:
        self.client.upload_bytes(key=key, data=data, content_type=content_type)

    def download_object(self, key: str, destination: str) -> None:
        self.client.download_object(key, destination)

    # --- Blob Interface Implementation ---

    def read_blob(self, path: str, branch: str, filename: str) -> bytes:
        """Liest eine Datei aus dem Dataset (Blob)."""
        key = f"{path}/{branch}/{filename}"
        bucket = self.client.default_bucket
        try:
            resp = self.client.client.get_object(bucket, key)
            data = resp.read()
            resp.close()
            resp.release_conn()
            return data
        except Exception as e:
            raise FileNotFoundError(f"Blob {key} not found: {e}") from e

    def write_blob(self, path: str, branch: str, filename: str, data: bytes | str) -> None:
        """Schreibt eine Datei in das Dataset (Blob)."""
        key = f"{path}/{branch}/{filename}"
        if isinstance(data, str):
            data = data.encode("utf-8")

        # Content-Type raten oder default
        content_type = "application/octet-stream"
        if filename.endswith(".json"):
            content_type = "application/json"
        elif filename.endswith((".txt", ".csv")):
            content_type = "text/plain"

        self.upload_bytes(key, data, content_type)

    def list_blobs(self, path: str, branch: str) -> list[str]:
        """Listet Dateien im Dataset auf."""
        prefix = f"{path}/{branch}/"
        all_keys = self.list_objects(prefix)
        blobs = []
        for key in all_keys:
            if key.startswith(prefix):
                # Relativen Pfad extrahieren
                rel = key[len(prefix):]
                # Metadaten und Delta-Log ignorieren, falls gewünscht?
                # Binary Datasets haben diese meist nicht, aber sicherheitshalber:
                if rel and not rel.startswith("_"):
                    blobs.append(rel)
        return blobs

    def object_exists(self, key: str, bucket: str | None = None) -> bool:
        """
        Prüft, ob ein Objekt in MinIO existiert.

        Args:
            key (str): Vollständiger Objekt-Schlüssel (z.B. "sales/main/data.parquet").
            bucket (Optional[str]): Bucket-Name, falls abweichend vom Default-Bucket.

        Returns:
            bool: True, wenn das Objekt existiert, sonst False.

        Example:
            >>> blob = BlobStorage()
            >>> blob.object_exists("sales/main/data.parquet")
            True
        """
        return self.client.object_exists(key, bucket=bucket)

    def download_metadata_file(
        self,
        path: str,
        branch: str,
        filename: str
    ) -> dict[str, Any]:
        """
        Liest eine JSON-Metadatei aus MinIO.

        Dateikonvention:
          - Dataset-Metadaten: <path>/_dataset.json
          - Branch-Metadaten:  <path>/<branch>/<filename>

        Args:
            path (str): Dataset-Pfad (z.B. "sales").
            branch (str): Branch-Name (z.B. "main").
            filename (str): Name der JSON-Datei ("_dataset.json" oder "_branch.json").

        Returns:
            Dict[str, Any]: Deserialisiertes JSON-Objekt.

        Raises:
            FileNotFoundError: Wenn das Objekt nicht gefunden wurde.

        Example:
            >>> blob = BlobStorage()
            >>> meta = blob.download_metadata_file("sales", "main", "_branch.json")
        """
        if filename == "_dataset.json":
            object_key = f"{path}/{filename}"
        else:
            object_key = f"{path}/{branch}/{filename}"
        bucket = self.client.default_bucket
        try:
            resp = self.client.client.get_object(bucket, object_key)
            body = resp.read()
            resp.close()
            resp.release_conn()
            return json.loads(body.decode("utf-8"))
        except Exception as e:  # boto/HTTP kann beliebige Fehler werfen, wird als FileNotFoundError weitergereicht
            raise FileNotFoundError(f"Metadaten-Datei {object_key} nicht gefunden: {e}") from e

    def upload_metadata_file(
        self,
        path: str,
        branch: str,
        filename: str,
        metadata: dict[str, Any]
    ) -> None:
        """
        Schreibt ein JSON-Objekt als Metadaten-Datei nach MinIO.

        Dateikonvention:
          - Dataset-Metadaten: <path>/_dataset.json
          - Branch-Metadaten:  <path>/<branch>/<filename>

        Args:
            path (str): Dataset-Pfad (z.B. "sales").
            branch (str): Branch-Name (z.B. "main").
            filename (str): Name der JSON-Datei ("_dataset.json" oder "_branch.json").
            metadata (Dict[str, Any]): Zu speicherndes JSON-Objekt.

        Raises:
            Exception: Weitergeleitete Fehler aus MinioClient.upload_bytes().

        Example:
            >>> blob = BlobStorage()
            >>> blob.upload_metadata_file("sales", "main", "_branch.json", {"last_changed": "2025-04-20"})
        """
        if filename == "_dataset.json":
            object_key = f"{path}/{filename}"
        else:
            object_key = f"{path}/{branch}/{filename}"
        data = json.dumps(metadata, indent=2).encode("utf-8")
        self.client.upload_bytes(
            key=object_key,
            data=data,
            content_type="application/json"
        )
