import io
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

import pandas as pd

# Add src directory to sys.path to allow importing homelab
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../src")))

from homelab.storage_backends.seafile import SeafileStorage


class TestSeafileStorage(unittest.TestCase):
    def setUp(self):
        # Standard Environment für Tests setzen
        self.env_patcher = patch.dict(os.environ, {
            "HOMELAB_SEAFILE_HOST": "https://seafile.example.com",
            "HOMELAB_SEAFILE_USERNAME": "user@example.com",
            "HOMELAB_SEAFILE_TOKEN": "secret_token",
            "HOMELAB_SEAFILE_ROOT_PATH": "homelab-data"
        })
        self.env_patcher.start()

    def tearDown(self):
        self.env_patcher.stop()

    @patch("requests.Session")
    def test_init_defaults(self, mock_session_cls):
        """Testet, ob Env-Vars korrekt übernommen werden."""
        storage = SeafileStorage()
        self.assertEqual(storage.host, "https://seafile.example.com")
        self.assertEqual(storage.root_path, "homelab-data")
        self.assertEqual(storage.username, "user@example.com")

    @patch("requests.Session")
    def test_read_file_success(self, mock_session_cls):
        """Testet das direkte Lesen einer Datei."""
        mock_session = mock_session_cls.return_value
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.content = b"Hello Seafile"
        mock_session.get.return_value = mock_response

        storage = SeafileStorage()
        content = storage.read_file("docs/readme.txt")

        self.assertEqual(content, b"Hello Seafile")
        # URL Check: Host + Pfad (ohne Root-Path Prefix bei direktem Zugriff, außer explizit angegeben)
        mock_session.get.assert_called_with("https://seafile.example.com/docs/readme.txt")

    @patch("requests.Session")
    def test_write_file_with_mkdir_retry(self, mock_session_cls):
        """Testet Schreiben mit automatischem Erstellen von Elternordnern (409 -> MKCOL -> Retry)."""
        mock_session = mock_session_cls.return_value

        # 1. Versuch: 409 Conflict (Ordner fehlt)
        # 2. Versuch: 201 Created (Erfolg)
        conflict_resp = MagicMock()
        conflict_resp.status_code = 409

        success_resp = MagicMock()
        success_resp.status_code = 201

        mock_session.put.side_effect = [conflict_resp, success_resp]
        mock_session.request.return_value.status_code = 201 # MKCOL Erfolg

        storage = SeafileStorage()
        storage.write_file("new/folder/file.txt", b"data")

        # Prüfen, ob MKCOL für die Elternordner aufgerufen wurde
        # "new" und "new/folder"
        # Hinweis: Die Implementierung iteriert rekursiv.
        # Hier prüfen wir nur, ob überhaupt MKCOL aufgerufen wurde.
        self.assertTrue(mock_session.request.called)
        self.assertEqual(mock_session.request.call_args[0][0], "MKCOL")

        # Prüfen, ob PUT zweimal aufgerufen wurde
        self.assertEqual(mock_session.put.call_count, 2)

    @patch("requests.Session")
    def test_read_parquet_dataset(self, mock_session_cls):
        """Testet das Lesen eines Datasets unter Berücksichtigung des Root-Paths."""
        mock_session = mock_session_cls.return_value

        # Dummy Parquet erstellen
        df = pd.DataFrame({"col1": [1, 2], "col2": ["a", "b"]})
        buf = io.BytesIO()
        df.to_parquet(buf)

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.content = buf.getvalue()
        mock_session.get.return_value = mock_response

        storage = SeafileStorage() # Nutzt root_path="homelab-data" aus Env
        result_df = storage.read_parquet("my_dataset", "main")

        pd.testing.assert_frame_equal(df, result_df)

        # Erwartete URL: host / root_path / dataset / branch / data.parquet
        expected_url = "https://seafile.example.com/homelab-data/my_dataset/main/data.parquet"
        mock_session.get.assert_called_with(expected_url)
