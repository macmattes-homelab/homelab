import io
import logging
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlparse
from xml.etree import ElementTree as ET

import pandas as pd
import requests

from homelab.env import get_env
from homelab.storage_backends.base import Storage
from homelab.storage_backends.object_base import ObjectStorage

logger = logging.getLogger(__name__)


class SeafileWebDAVError(RuntimeError):
    """WebDAV nicht erreichbar, nicht autorisiert oder Antwort unbrauchbar."""


def _find(el: ET.Element, name: str, ns: dict[str, str]) -> ET.Element | None:
    """Namespace-tolerantes ``find`` (Element-Wahrheitswert ist unzuverlässig)."""
    found = el.find(f"d:{name}", ns)
    return found if found is not None else el.find(name)


def _parse_multistatus(
    content: bytes, host: str, root_path: str
) -> list[dict[str, Any]]:
    """Parst eine PROPFIND-Antwort in Einträge relativ zu ``root_path``."""
    try:
        tree = ET.fromstring(content)
    except ET.ParseError as e:
        raise SeafileWebDAVError(f"PROPFIND-Antwort nicht parsebar: {e}") from e

    ns = {"d": "DAV:"}
    host_path = urlparse(host).path.rstrip("/")
    root = str(root_path or "").strip("/")
    entries: list[dict[str, Any]] = []

    responses = tree.findall(".//d:response", ns) or tree.findall(".//response")
    for resp in responses:
        href_el = _find(resp, "href", ns)
        if href_el is None or not href_el.text:
            continue
        href = unquote(href_el.text)
        is_dir = href.endswith("/")
        decoded = href
        if host_path and (decoded == host_path or decoded.startswith(host_path + "/")):
            decoded = decoded[len(host_path):]
        decoded = decoded.strip("/")
        if root and (decoded == root or decoded.startswith(root + "/")):
            decoded = decoded[len(root):].strip("/")

        size: int | None = None
        modified: str | None = None
        for propstat in resp.findall("d:propstat", ns) or resp.findall("propstat"):
            status = _find(propstat, "status", ns)
            if status is not None and "200" not in (status.text or ""):
                continue
            prop = _find(propstat, "prop", ns)
            if prop is None:
                continue
            resource_type = _find(prop, "resourcetype", ns)
            if resource_type is not None and _find(resource_type, "collection", ns) is not None:
                is_dir = True
            length = _find(prop, "getcontentlength", ns)
            if length is not None:
                length_text = length.text or ""
                if length_text.isdigit():
                    size = int(length_text)
            last_modified = _find(prop, "getlastmodified", ns)
            if last_modified is not None:
                modified = last_modified.text
            break

        entries.append(
            {"path": decoded, "is_dir": is_dir, "size": size, "modified": modified}
        )
    return entries


class SeafileStorage(Storage):
    """
    Seafile Storage Backend via WebDAV.

    Ermöglicht die Nutzung von Seafile als Backend für Datasets (Parquet)
    sowie den direkten Zugriff auf Dateien (Lesen/Schreiben) ohne Dataset-Layer.
    """

    def __init__(
        self,
        host: str | None = None,
        username: str | None = None,
        token: str | None = None,
        root_path: str | None = None,
        verify_ssl: bool = True,
        bucket: str | None = None,
        timeout: float = 30,
    ):
        """
        Initialisiert den SeafileStorage.

        Args:
            host: WebDAV URL (z.B. https://cloud.example.com/seafdav).
                  Fallback: ENV `HOMELAB_SEAFILE_HOST`.
            username: Seafile Username (E-Mail).
                      Fallback: ENV `HOMELAB_SEAFILE_USERNAME`.
            token: Seafile Passwort oder Token.
                   Fallback: ENV `HOMELAB_SEAFILE_TOKEN`.
            root_path: Optionaler Basis-Pfad (Bucket Root) für Datasets.
            verify_ssl: Ob SSL-Zertifikate geprüft werden sollen.
            bucket: Optionaler Per-Dataset-Override für die Bibliothek
                (root_path). Seafile hat keinen S3-Bucket; der Wert wird als
                Bibliotheks-/Root-Pfad interpretiert.
        """
        self.host = host or get_env("HOMELAB_SEAFILE_HOST")
        self.username = username or get_env("HOMELAB_SEAFILE_USERNAME")
        self.token = token or get_env("HOMELAB_SEAFILE_TOKEN")
        self.root_path = (
            root_path or bucket or get_env("HOMELAB_SEAFILE_ROOT_PATH") or ""
        ).strip("/")
        self.verify_ssl = verify_ssl
        self.timeout = timeout

        if not self.host or not self.username or not self.token:
            raise ValueError(
                "Seafile Credentials fehlen. Bitte HOMELAB_SEAFILE_HOST, "
                "HOMELAB_SEAFILE_USERNAME und HOMELAB_SEAFILE_TOKEN setzen."
            )

        # Host URL Normalisierung (kein Trailing Slash)
        self.host = self.host.rstrip("/")

        # Session konfigurieren
        self.session = requests.Session()
        self.session.auth = (self.username, self.token)
        self.session.verify = self.verify_ssl

    def _get_url(self, path: str) -> str:
        """Erstellt die volle WebDAV-URL für einen Pfad."""
        clean_path = path.strip("/")
        # Pfad-Komponenten URL-encoden, aber Slashes behalten
        encoded_path = "/".join(quote(part) for part in clean_path.split("/"))
        return f"{self.host}/{encoded_path}"

    # --- Storage Interface Implementierung ---

    def read_parquet(self, path: str, branch: str) -> pd.DataFrame:
        """
        Liest eine Parquet-Tabelle aus Seafile.
        Erwartet Struktur: <path>/<branch>/data.parquet
        """
        dataset_path = f"{self.root_path}/{path}" if self.root_path else path
        file_path = f"{dataset_path}/{branch}/data.parquet"
        try:
            data = self.read_file(file_path)
            return pd.read_parquet(io.BytesIO(data))
        except FileNotFoundError:
            raise FileNotFoundError(f"Dataset not found: {path} (Branch: {branch})") from None

    def write_parquet(self, path: str, df: pd.DataFrame, branch: str, mode: str = "overwrite", **kwargs) -> None:
        """
        Schreibt ein DataFrame als Parquet nach Seafile.
        """
        dataset_path = f"{self.root_path}/{path}" if self.root_path else path
        file_path = f"{dataset_path}/{branch}/data.parquet"

        # Append-Logik simulieren (da Seafile nur Files speichert)
        if mode == "append":
            try:
                existing_df = self.read_parquet(path, branch)
                df = pd.concat([existing_df, df], ignore_index=True)
            except FileNotFoundError:
                pass  # Datei existiert noch nicht, wir schreiben einfach neu

        buffer = io.BytesIO()
        df.to_parquet(buffer)
        self.write_file(file_path, buffer.getvalue())

    def read_blob(self, path: str, branch: str, filename: str) -> bytes:
        """Liest eine Datei aus dem Dataset-Ordner."""
        dataset_path = f"{self.root_path}/{path}" if self.root_path else path
        file_path = f"{dataset_path}/{branch}/{filename}"
        return self.read_file(file_path)

    def write_blob(self, path: str, branch: str, filename: str, data: bytes | str) -> None:
        """Schreibt eine Datei in den Dataset-Ordner."""
        dataset_path = f"{self.root_path}/{path}" if self.root_path else path
        file_path = f"{dataset_path}/{branch}/{filename}"
        self.write_file(file_path, data)

    def list_blobs(self, path: str, branch: str) -> list[str]:
        """Listet Dateien im Dataset-Ordner."""
        # Prefix relativ zum Root bauen
        prefix = f"{path}/{branch}"
        # list_objects liefert Pfade relativ zum Root (z.B. "path/branch/file.txt")
        full_paths = self.list_objects(prefix)

        blobs = []
        prefix_len = len(prefix.strip("/"))
        for p in full_paths:
            # Prefix entfernen, um nur Dateinamen/Unterpfade zu erhalten
            clean_p = p.strip("/")
            if clean_p.startswith(prefix.strip("/")):
                blobs.append(clean_p[prefix_len:].lstrip("/"))
        return [b for b in blobs if b]

    # --- Direkte Datei-Operationen (Public API) ---

    def read_file(self, remote_path: str) -> bytes:
        """
        Liest eine Datei direkt aus Seafile und gibt den Inhalt als Bytes zurück.
        """
        url = self._get_url(remote_path)
        resp = self.session.get(url)

        if resp.status_code == 404:
            raise FileNotFoundError(f"File not found in Seafile: {remote_path}")

        resp.raise_for_status()
        return resp.content

    def write_file(self, remote_path: str, data: bytes | str) -> None:
        """
        Schreibt Daten in eine Datei auf Seafile.
        Erstellt automatisch fehlende Elternverzeichnisse.
        """
        if isinstance(data, str):
            data = data.encode("utf-8")

        url = self._get_url(remote_path)
        resp = self.session.put(url, data=data)

        # Falls Ordner fehlen (409 Conflict bei WebDAV), Ordner erstellen und retry
        if resp.status_code == 409:
            self._create_parent_dirs(remote_path)
            resp = self.session.put(url, data=data)

        resp.raise_for_status()

    def _create_parent_dirs(self, remote_path: str):
        """Erstellt rekursiv die Elternverzeichnisse via WebDAV MKCOL."""
        parts = remote_path.strip("/").split("/")[:-1]
        current = ""
        for part in parts:
            current = f"{current}/{part}" if current else part
            self.session.request("MKCOL", self._get_url(current))

    def delete(self, path: str, branch: str) -> None:
        """
        Löscht ein Dataset (Branch) aus Seafile.
        """
        dataset_path = f"{self.root_path}/{path}" if self.root_path else path
        folder_path = f"{dataset_path}/{branch}"

        url = self._get_url(folder_path)
        resp = self.session.delete(url)

        if resp.status_code == 404:
            return

        resp.raise_for_status()

    def list_objects(self, prefix: str) -> list[str]:
        """
        Listet Objekte unter einem Prefix auf.
        """
        full_prefix = f"{self.root_path}/{prefix}" if self.root_path else prefix
        url = self._get_url(full_prefix)

        headers = {"Depth": "1"}
        try:
            resp = self.session.request("PROPFIND", url, headers=headers)
        except requests.RequestException as e:
            logger.warning("Seafile PROPFIND fehlgeschlagen (%s): %s", url, e)
            return []

        if resp.status_code == 404:
            return []

        if resp.status_code in (401, 403):
            resp.raise_for_status()

        if resp.status_code >= 400:
            logger.warning("Seafile PROPFIND lieferte HTTP %s für %s", resp.status_code, url)
            return []

        paths = []
        try:
            tree = ET.fromstring(resp.content)  # eigener Seafile-Server; defusedxml ist keine Projekt-Dependency
            # Namespace handling (WebDAV usually uses DAV:)
            ns = {'d': 'DAV:'}

            # Suche alle href Elemente (mit oder ohne Namespace Fallback)
            hrefs = [e.text for e in tree.findall(".//d:href", ns)]
            if not hrefs:
                hrefs = [e.text for e in tree.findall(".//href")]

            host_url = self.host or ""
            host_path = urlparse(host_url).path.rstrip("/")

            for href in hrefs:
                if not href:
                    continue
                if isinstance(href, bytes):
                    href = href.decode("utf-8")
                decoded = unquote(href).rstrip("/")

                # Host-Pfad entfernen (z.B. /seafdav)
                if host_path and decoded.startswith(host_path):
                    decoded = decoded[len(host_path):]

                decoded = decoded.strip("/")

                # Root-Path entfernen (damit Pfade relativ zum "Bucket" sind)
                if self.root_path and decoded.startswith(self.root_path):
                    decoded = decoded[len(self.root_path):].strip("/")

                # Prefix selbst und leere Pfade ignorieren
                if decoded and decoded != prefix.strip("/"):
                    paths.append(decoded)

        except ET.ParseError as e:
            logger.warning("Seafile PROPFIND-Antwort nicht parsebar (%s): %s", url, e)

        return paths


    # --- Delta-Wartung: level-weises Listing und Datei-Delete ---

    def list_dir(self, path: str = "") -> list[dict[str, Any]]:
        """Listet genau eine Ebene (``Depth: 1``) inkl. Größe und mtime.

        Anders als :meth:`list_objects` (das ``Depth: infinity`` verwendet)
        belastet dieses Listing große Bibliotheken nicht und liefert die
        Metadaten, die die Delta-Wartung für Vacuum benötigt.
        """
        clean = str(path or "").strip("/")
        full_path = f"{self.root_path}/{clean}" if self.root_path else clean
        url = self._get_url(full_path)
        try:
            resp = self.session.request(
                "PROPFIND", url, headers={"Depth": "1"}, timeout=self.timeout
            )
        except requests.RequestException as e:
            raise SeafileWebDAVError(f"PROPFIND fehlgeschlagen für {url}: {e}") from e
        if resp.status_code == 404:
            return []
        if resp.status_code >= 400:
            raise SeafileWebDAVError(f"PROPFIND HTTP {resp.status_code} für {url}")
        return [
            entry
            for entry in _parse_multistatus(resp.content, self.host, self.root_path)
            if entry["path"] and entry["path"] != clean
        ]

    def delete_path(self, path: str) -> bool:
        """Löscht eine Datei/ein Verzeichnis per WebDAV ``DELETE``.

        Rückgabe ``True`` bei erfolgreicher Löschung, ``False`` bei 404
        (idempotent). Andere Fehler werden als :class:`SeafileWebDAVError`
        gemeldet, damit die Wartung sie sichtbar macht.
        """
        clean = str(path or "").strip("/")
        full_path = f"{self.root_path}/{clean}" if self.root_path else clean
        url = self._get_url(full_path)
        last_error: str | None = None
        for attempt in range(2):
            try:
                resp = self.session.delete(url, timeout=self.timeout)
            except requests.RequestException as e:
                last_error = str(e)
                continue
            if resp.status_code in (200, 204):
                return True
            if resp.status_code == 404:
                return False
            if resp.status_code in (423, 429, 500, 502, 503, 504) and attempt == 0:
                time.sleep(0.2)
                continue
            raise SeafileWebDAVError(f"DELETE HTTP {resp.status_code} für {url}")
        raise SeafileWebDAVError(f"DELETE fehlgeschlagen für {url}: {last_error}")


class SeafileObjectStorage(SeafileStorage, ObjectStorage):
    """ObjectStorage-Adapter für Seafile (WebDAV)."""

    def _object_key(self, key: str) -> str:
        if self.root_path:
            return f"{self.root_path}/{key.lstrip('/')}"
        return key

    def list_objects(self, prefix: str) -> list[str]:
        full_prefix = self._object_key(prefix)
        url = self._get_url(full_prefix)
        headers = {"Depth": "infinity"}
        try:
            resp = self.session.request("PROPFIND", url, headers=headers)
        except requests.RequestException as e:
            logger.warning("Seafile PROPFIND fehlgeschlagen (%s): %s", url, e)
            return []

        if resp.status_code == 404:
            return []
        if resp.status_code in (401, 403):
            resp.raise_for_status()
        if resp.status_code >= 400:
            logger.warning("Seafile PROPFIND lieferte HTTP %s für %s", resp.status_code, url)
            return []

        paths = []
        try:
            tree = ET.fromstring(resp.content)  # eigener Seafile-Server; defusedxml ist keine Projekt-Dependency
            ns = {"d": "DAV:"}

            hrefs = [e.text for e in tree.findall(".//d:href", ns)]
            if not hrefs:
                hrefs = [e.text for e in tree.findall(".//href")]

            host_url = self.host or ""
            host_path = urlparse(host_url).path.rstrip("/")

            for href in hrefs:
                if not href:
                    continue
                if isinstance(href, bytes):
                    href = href.decode("utf-8")
                is_dir = href.endswith("/")
                decoded = unquote(href)

                if host_path and decoded.startswith(host_path):
                    decoded = decoded[len(host_path):]

                decoded = decoded.strip("/")

                if self.root_path and decoded.startswith(self.root_path):
                    decoded = decoded[len(self.root_path):].strip("/")

                if not decoded or decoded == prefix.strip("/"):
                    continue
                if is_dir:
                    continue
                paths.append(decoded)
        except ET.ParseError as e:
            logger.warning("Seafile PROPFIND-Antwort nicht parsebar (%s): %s", url, e)
            return []

        return paths

    def upload_bytes(
        self,
        key: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> None:
        self.write_file(self._object_key(key), data)

    def download_object(self, key: str, destination: str) -> None:
        data = self.read_file(self._object_key(key))
        dest_path = Path(destination)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(data)

    def object_exists(self, key: str, bucket: str | None = None) -> bool:
        url = self._get_url(self._object_key(key))
        # Try HEAD first (faster, and works if PROPFIND is flaky on new files)
        resp = self.session.head(url)
        if resp.status_code == 200:
            return True

        # Fallback to PROPFIND (Depth 0)
        resp = self.session.request("PROPFIND", url, headers={"Depth": "0"})
        if resp.status_code == 404:
            return False
        return resp.status_code < 400
