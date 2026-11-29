# File: tests/integration/test_dataset_binary.py

import pytest

from homelab.dataset import Dataset


@pytest.mark.integration
def test_binary_roundtrip(tmp_path):
    """Binary: upload, list, download."""
    ds = Dataset("tests/test_dataset_binary/test", fmt="binary")
    ds._data_base = tmp_path / "tests/test_dataset_binary"  # override
    ds._meta_path = ds._data_base / "_metadata.json"
    ds._sync_meta()

    # Upload
    src = tmp_path / "file.txt"
    src.write_text("hello world")
    ds.upload_file(src, "demo/file.txt")

    # List
    files = ds.list_files()
    assert "demo/file.txt" in files

    # Download
    out = tmp_path / "out.txt"
    ds.download_file("demo/file.txt", out)
    assert out.read_text() == "hello world"
