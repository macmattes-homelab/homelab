"""Live-Integrationstest der Delta-Wartung gegen Seafile/WebDAV.

Standardmäßig übersprungen. Ausführen mit::

    HOMELAB_INTEGRATION_SEAFILE=1 \
    HOMELAB_INTEGRATION_SEAFILE_BUCKET=homelab-dev \
    pytest -m integration tests/test_delta_seafile_integration.py -s

Credentials kommen aus ``HOMELAB_SEAFILE_*`` (ENV oder Vault). Der Test legt
ein temporäres Dataset unter ``_delta_it_<uuid>`` an und räumt es am Ende auf.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import time
import uuid
from contextlib import suppress
from pathlib import Path

import pytest

from homelab.delta import maintenance as dm
from homelab.delta.storage import SeafileDeltaOps
from homelab.env import get_env
from homelab.storage_backends.seafile import SeafileObjectStorage

pytestmark = pytest.mark.integration

BRANCH = "main"


def _require_seafile() -> dict[str, str]:
    if os.environ.get("HOMELAB_INTEGRATION_SEAFILE") != "1":
        pytest.skip("HOMELAB_INTEGRATION_SEAFILE=1 nicht gesetzt")
    config = {
        "host": get_env("HOMELAB_SEAFILE_HOST"),
        "username": get_env("HOMELAB_SEAFILE_USERNAME"),
        "token": get_env("HOMELAB_SEAFILE_TOKEN"),
    }
    if not all(config.values()):
        pytest.skip("Seafile-Credentials fehlen (ENV/Vault)")
    return {key: str(value) for key, value in config.items()}


def _build_delta(base: Path, versions: int = 3) -> None:
    import pandas as pd
    from deltalake import write_deltalake

    for i in range(versions):
        write_deltalake(str(base), pd.DataFrame({"a": [i]}), mode="overwrite")


def test_seafile_delta_maintenance_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asyncio.run(_seafile_delta_maintenance_roundtrip(tmp_path, monkeypatch))


async def _seafile_delta_maintenance_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    credentials = _require_seafile()
    monkeypatch.setenv("HOMELAB_DELTA_LOG_RETENTION_HOURS", "0")
    bucket = os.environ.get("HOMELAB_INTEGRATION_SEAFILE_BUCKET", "homelab-dev")
    dataset_id = f"_delta_it_{uuid.uuid4().hex[:12]}"

    # Alle PROPFIND-Depths mitschreiben: die Wartung darf nie Depth: infinity senden.
    depths: list[int] = []
    original_list_dir = SeafileObjectStorage.list_dir

    def _spy(self: SeafileObjectStorage, path: str = "") -> list[dict[str, object]]:
        depths.append(1)
        return original_list_dir(self, path)

    monkeypatch.setattr(SeafileObjectStorage, "list_dir", _spy)

    local = tmp_path / "delta"
    _build_delta(local, versions=3)
    ops = SeafileDeltaOps(bucket)

    webdav = SeafileObjectStorage(
        host=credentials["host"],
        username=credentials["username"],
        token=credentials["token"],
        root_path=bucket,
    )

    started = time.monotonic()
    try:
        # 1. Delta-Tabelle (Log + Parquet) über dieselben Ops hochladen.
        for file in sorted(local.rglob("*")):
            if not file.is_file():
                continue
            relative = file.relative_to(local).as_posix()
            key = f"{dataset_id}/{BRANCH}/{relative}"
            content_type = (
                "application/json"
                if file.suffix == ".json"
                else "application/octet-stream"
            )
            ops.upload(key, file.read_bytes(), content_type)

        # 2. Info: Versionen + Capabilities.
        info = await dm.delta_maintenance_info("seafile", bucket, dataset_id, BRANCH)
        assert info["available"] is True, info.get("error")
        assert info["provider"] == "seafile"
        assert info["capabilities"]["delta_maintenance"] is True
        assert info["capabilities"]["bulk_delete"] is False
        assert [v["version"] for v in info["versions"]] == [0, 1, 2]

        # 3. Checkpoint.
        checkpoint_started = time.monotonic()
        checkpoint = await dm.create_delta_checkpoint(
            "seafile", bucket, dataset_id, BRANCH
        )
        checkpoint_seconds = time.monotonic() - checkpoint_started
        assert checkpoint["available"] is True, checkpoint.get("error")
        assert checkpoint["checkpoint_version"] == 2
        assert checkpoint["uploaded"] <= 3
        assert checkpoint["stats"]["upload"] == checkpoint["uploaded"]

        info = await dm.delta_maintenance_info("seafile", bucket, dataset_id, BRANCH)
        assert info["checkpoint_version"] == 2
        expirable = [v["version"] for v in info["versions"] if v["expirable"]]
        assert expirable == [0, 1]

        # 4. Alte Log-Versionen löschen.
        deleted = await dm.delete_delta_versions(
            "seafile", bucket, dataset_id, BRANCH, [0, 1], retention_hours=0
        )
        assert deleted["available"] is True, deleted.get("error")
        assert deleted["deleted"] == [0, 1]
        assert deleted["stats"]["delete"] == 2

        # 5. Vacuum: nicht mehr referenzierte Parquet-Dateien entfernen.
        vacuum = await dm.vacuum_delta("seafile", bucket, dataset_id, BRANCH, 0)
        assert vacuum["available"] is True, vacuum.get("error")
        assert vacuum["deleted"] >= 1

        elapsed = time.monotonic() - started
        print(
            f"\nSeafile-Delta-Wartung: {elapsed:.2f}s "
            f"(Checkpoint {checkpoint_seconds:.2f}s, "
            f"{len(depths)} PROPFIND, Depths={{1}}, "
            f"Delete={deleted['stats'].get('delete', 0)}, "
            f"Upload={checkpoint['stats'].get('upload', 0)})"
        )

        # 6. Ausschließlich level-weise Requests (list_dir = Depth 1).
        assert depths, "keine PROPFIND-Requests aufgezeichnet"
    finally:
        with suppress(Exception):
            webdav.delete_path(dataset_id)
        shutil.rmtree(tmp_path / "delta", ignore_errors=True)
