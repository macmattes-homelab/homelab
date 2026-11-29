from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

import homelab.dataset as dataset_mod


class _FakeObjectStorage:
    """Minimales In-Memory-Object-Storage fuer external-only-Tests."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def upload_bytes(
        self, key: str, data: bytes, content_type: str = "application/octet-stream"
    ) -> None:
        self.objects[key] = data

    def list_objects(self, prefix: str) -> list[str]:
        return [key for key in self.objects if key.startswith(prefix)]

    def object_exists(self, key: str) -> bool:
        return key in self.objects

    def download_object(self, key: str, destination: str) -> None:
        path = Path(destination)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.objects[key])

    def delete(self, dataset_path: str, branch: str) -> None:
        prefix = f"{dataset_path}/{branch}/"
        for key in list(self.objects):
            if key.startswith(prefix):
                self.objects.pop(key, None)


@pytest.fixture
def external_only_delta(monkeypatch, tmp_path: Path) -> _FakeObjectStorage:
    storage = _FakeObjectStorage()
    monkeypatch.setenv("HOMELAB_STORAGE_MODE", "external-only")
    monkeypatch.setenv("HOMELAB_STORAGE_BACKEND", "seaweedfs")
    monkeypatch.setenv("HOMELAB_GIT_BRANCH", "test")
    monkeypatch.setenv("HOMELAB_DATASET_REGISTRY_BACKEND", "json")
    monkeypatch.setenv("HOMELAB_DATASET_REGISTRY_PATH", str(tmp_path / "registry.json"))
    monkeypatch.delenv("HOMELAB_DATASET_MODE", raising=False)

    monkeypatch.setattr(dataset_mod, "get_object_storage", lambda *a, **k: storage)
    monkeypatch.setattr(dataset_mod, "object_storage_available", lambda backend, bucket=None: True)
    monkeypatch.setattr(dataset_mod, "get_storage", lambda *a, **k: object())
    return storage


def _delta_log_versions(storage: _FakeObjectStorage) -> list[str]:
    return [
        key
        for key in storage.objects
        if "_delta_log" in key and key.endswith(".json")
    ]


def test_external_only_append_accumulates(external_only_delta: _FakeObjectStorage) -> None:
    """mode='append' muss im external-only-Modus wirklich anhängen (Regression).

    Vorher startete jeder Write in einem leeren Temp-Verzeichnis und überschrieb
    die Remote-Version 0 — append verhielt sich wie overwrite (Datenverlust).
    """
    from homelab.dataset import Dataset

    ds = Dataset("tests/external_only_append", fmt="delta")
    ds.write(pd.DataFrame({"v": [1, 2, 3]}), mode="overwrite")
    assert len(ds.read()) == 3

    ds.write(pd.DataFrame({"v": [4, 5]}), mode="append")
    values = sorted(ds.read().to_pandas()["v"].tolist())
    assert values == [1, 2, 3, 4, 5]
    # overwrite (v0) + append (v1)
    assert len(_delta_log_versions(external_only_delta)) == 2


def test_external_only_overwrite_replaces(external_only_delta: _FakeObjectStorage) -> None:
    """mode='overwrite' ersetzt weiterhin den kompletten Datenbestand."""
    from homelab.dataset import Dataset

    ds = Dataset("tests/external_only_overwrite", fmt="delta")
    ds.write(pd.DataFrame({"v": [1, 2, 3]}), mode="overwrite")
    ds.write(pd.DataFrame({"v": [9]}), mode="overwrite")
    assert ds.read().to_pandas()["v"].tolist() == [9]


def test_external_only_incremental_reads_last_batch(
    external_only_delta: _FakeObjectStorage,
) -> None:
    """mode='incremental' liest im external-only-Modus nur den letzten Batch.

    Regression: Der inkrementelle Read nutzte den lokalen Cache (``_data_base``),
    der im external-only-Modus leer ist -> FileNotFoundError/TableNotFoundError.
    """
    from homelab.dataset import Dataset

    ds = Dataset("tests/external_only_incremental", fmt="delta")
    ds.write(pd.DataFrame({"v": [1, 2, 3]}), mode="overwrite")
    ds.write(pd.DataFrame({"v": [4, 5]}), mode="append")

    inc = Dataset("tests/external_only_incremental", fmt="delta", mode="incremental")
    assert sorted(inc.read().to_pandas()["v"].tolist()) == [4, 5]


def test_append_with_merge_schema(external_only_delta: _FakeObjectStorage) -> None:
    """Regression: append + merge_schema=True darf NICHT an write_deltalake
    durchgereicht werden (deltalake 0.17 kennt kein ``merge_schema``), sondern
    wird auf ``schema_mode="merge"`` gemappt. Die neue Spalte wird gemerged.
    """
    from homelab.dataset import Dataset

    ds = Dataset("tests/external_only_merge_schema", fmt="delta")
    ds.write(pd.DataFrame({"v": [1, 2, 3]}), mode="overwrite")
    # Neuer Batch mit zusätzlicher Spalte -> Schema-Evolution
    ds.write(pd.DataFrame({"v": [4], "w": [9]}), mode="append", merge_schema=True)

    df = ds.read().to_pandas()
    assert len(df) == 4
    assert "w" in df.columns
    # Alte Zeilen haben für die neue Spalte keinen Wert.
    assert df["w"].isna().sum() == 3


def test_overwrite_with_overwrite_schema(external_only_delta: _FakeObjectStorage) -> None:
    """overwrite_schema=True funktioniert weiterhin (Schema wird ersetzt)."""
    from homelab.dataset import Dataset

    ds = Dataset("tests/external_only_overwrite_schema", fmt="delta")
    ds.write(pd.DataFrame({"v": [1, 2, 3]}), mode="overwrite")
    ds.write(pd.DataFrame({"x": [1.5]}), mode="overwrite", overwrite_schema=True)

    df = ds.read().to_pandas()
    assert list(df.columns) == ["x"]
    assert df["x"].tolist() == [1.5]


def test_build_write_options_maps_and_filters() -> None:
    """Homelab-Kwargs werden gemappt; unbekannte kwargs nicht durchgereicht."""
    from homelab.dataset_formats.delta import _build_write_options

    merge = _build_write_options("append", merge_schema=True)
    assert merge["schema_mode"] == "merge"
    assert merge.get("engine") == "rust"  # sonst wirft die pyarrow-Engine
    assert "merge_schema" not in merge

    overwrite = _build_write_options("overwrite", overwrite_schema=True)
    assert overwrite["schema_mode"] == "overwrite"
    assert "overwrite_schema" not in overwrite

    filtered = _build_write_options(
        "append", extra={"merge_schema": True, "voellig_unbekannt": 1}
    )
    assert "merge_schema" not in filtered
    assert "voellig_unbekannt" not in filtered
    assert filtered["mode"] == "append"
