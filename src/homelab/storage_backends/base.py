from abc import ABC, abstractmethod

import pandas as pd


class Storage(ABC):
    """
    Abstrakte Basis-Klasse für Storage-Backends.

    Definiert das Interface für Lesen, Schreiben, Löschen und Listen von Parquet-Daten
    bzw. beliebigen Objekten unter einem Schlüssel-Prefix.
    """

    @abstractmethod
    def read_parquet(self, path: str, branch: str) -> pd.DataFrame:
        """
        Liest eine Parquet-Tabelle für den gegebenen Dataset-Pfad und Branch.

        Args:
            path (str): Logischer Pfad des Datasets (z. B. "sales").
            branch (str): Branch-Name (z. B. "main" oder "dev").

        Returns:
            pd.DataFrame: Geladene Tabelle als Pandas DataFrame.

        Raises:
            FileNotFoundError: Wenn unter path/branch keine Daten gefunden werden.

        Example:
            >>> df = storage.read_parquet("sales", "main")
            >>> isinstance(df, pd.DataFrame)
            True
        """
        ...

    @abstractmethod
    def write_parquet(
        self,
        path: str,
        df: pd.DataFrame,
        branch: str,
        mode: str = "overwrite",
        **kwargs,
    ) -> None:
        """
        Schreibt ein Pandas DataFrame als Parquet-Dateien in den angegebenen Dataset-Pfad und Branch.

        Args:
            path (str): Logischer Pfad des Datasets (z. B. "sales").
            df (pd.DataFrame): Zu schreibendes DataFrame.
            branch (str): Branch-Name (z. B. "main" oder "dev").
            mode (str): Schreibmodus. Übliche Werte:
                - "overwrite": Bestehende Daten im Ziel überschreiben.
                - "append": Neue Daten anhängen.
                - "ignore": Nichts tun, wenn Daten existieren.
                - "errorIfExists": Fehler werfen, wenn Daten existieren.

        Raises:
            ValueError: Wenn mode einen unbekannten Wert enthält.

        Example:
            >>> storage.write_parquet("sales", df, "main", mode="append")
        """
        ...

    @abstractmethod
    def delete(self, path: str, branch: str) -> None:
        """
        Löscht alle Parquet-Dateien bzw. Objekte unter dem angegebenen Dataset-Pfad und Branch.
        """

    # --- Generic Blob Interface (für Binary Datasets) ---

    def read_blob(self, path: str, branch: str, filename: str) -> bytes:
        """
        Liest eine beliebige Datei aus einem Dataset.

        Args:
            path: Dataset-Pfad.
            branch: Branch-Name.
            filename: Dateiname (relativ zum Dataset/Branch-Ordner).
        """
        if hasattr(self, "read_file"):
            full_path = f"{path}/{branch}/{filename}"
            return self.read_file(full_path)
        raise NotImplementedError(f"read_blob not implemented for {self.__class__.__name__}")

    def write_blob(self, path: str, branch: str, filename: str, data: bytes | str) -> None:
        """
        Schreibt eine beliebige Datei in ein Dataset.
        """
        if hasattr(self, "write_file"):
            full_path = f"{path}/{branch}/{filename}"
            return self.write_file(full_path, data)
        raise NotImplementedError(f"write_blob not implemented for {self.__class__.__name__}")

    def list_blobs(self, path: str, branch: str) -> list[str]:
        """
        Listet alle Dateien in einem Dataset/Branch auf.

        Returns:
            Liste der Dateinamen (relativ zum Branch-Ordner).
        """
        if hasattr(self, "list_objects"):
            prefix = f"{path}/{branch}"
            # list_objects returns full keys/paths usually
            all_objects = self.list_objects(prefix)
            blobs = []
            for obj in all_objects:
                # Filter objects that match the prefix
                if obj.startswith(prefix):
                    # Strip prefix to get relative filename
                    rel = obj[len(prefix):].lstrip("/")
                    if rel:
                        blobs.append(rel)
            return blobs
        raise NotImplementedError(f"list_blobs not implemented for {self.__class__.__name__}")
