# File: src/homelab/transform.py
"""
Homelab Transform Engine (backend-aware)

Features
--------
- Backend pro IO steuerbar: fmt ∈ {"delta", "binary"}
- Fallback auf ENV: HOMELAB_DATASET_BACKEND (default: "delta")
- Branch-Override je IO (branch=...), sonst homelab.util.get_branch()
- Kompatible IO-API:
    • input.dataframe()
    • output.write_dataframe(df)
    • output.upload_file(...)/list_files()/download_file() für binary
- Automatisches Schreiben:
    • Wenn die Transform-Funktion ein Dict mit {output_name: DataFrame/Polars/Pandas-Arrow} zurückgibt,
      wird es in das zugehörige Output geschrieben.
- Rückgabe: Dict[str, OutputHandle] – direkt nutzbar für .dataframe() etc.

Beispiel
--------
from homelab.transform import transform, Input, Output

@transform(
    sensorA=Input("tests/input/sensorA", fmt="delta"),
    sensorB=Input("tests/input/sensorB", fmt="delta"),
    combined=Output("tests/output/combined", fmt="delta"),
    filtered=Output("tests/output/filtered"),  # nimmt .env Backend
)
def multi_transform(sensorA, sensorB, combined, filtered):
    df_a = sensorA.dataframe()
    df_b = sensorB.dataframe()
    df_all = df_a.to_pandas().append(df_b.to_pandas(), ignore_index=True)

    # Variante 1: Manuell schreiben
    combined.write_dataframe(df_all)
    filtered.write_dataframe(df_all[df_all["sensor"] == "A"])

    # Variante 2 (alternativ): automatisch schreiben
    # return {"combined": df_all, "filtered": df_all[df_all["sensor"] == "A"]}

    # Rückgabe der Handles ist optional (der Decorator erzeugt sie auch so)
    return {"combined": combined, "filtered": filtered}
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import wraps
from typing import Any

import pandas as pd
import polars as pl
import pyarrow as pa

from homelab.dataset import Dataset
from homelab.env import get_env
from homelab.storage.factory import is_sql_backend
from homelab.util import get_branch

# ---------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------

def _default_backend() -> str:
    """Backend-Fallback aus ENV (delta|binary)."""
    return get_env("HOMELAB_DATASET_BACKEND", "delta").lower().strip()


def _ensure_pandas(df_like: pd.DataFrame | pl.DataFrame | pa.Table) -> pd.DataFrame:
    """Konvertiert DataFrame-artige Objekte nach Pandas."""
    if isinstance(df_like, pd.DataFrame):
        return df_like
    if isinstance(df_like, pl.DataFrame):
        return df_like.to_pandas()
    if isinstance(df_like, pa.Table):
        return df_like.to_pandas()
    raise TypeError(f"Unsupported dataframe type: {type(df_like)}")


# ---------------------------------------------------------------------
# IO Spezifikationen, die der Nutzer im Decorator angibt
# ---------------------------------------------------------------------

@dataclass(frozen=True)
class Input:
    dataset: str
    fmt: str | None = None           # delta|binary|sql|None
    branch: str | None = None        # expliziter Branch
    storage: str | None = None       # minio|seaweedfs|seafile|postgres|None (ENV)


@dataclass(frozen=True)
class Output:
    dataset: str
    fmt: str | None = None           # delta|binary|sql|None
    branch: str | None = None        # expliziter Branch
    storage: str | None = None       # minio|seaweedfs|seafile|postgres|None (ENV)


# ---------------------------------------------------------------------
# Runtime-Handles, die an die Transform-Funktion übergeben / zurückgegeben werden
# ---------------------------------------------------------------------

class _BaseHandle:
    """Gemeinsame Funktionalität für Input/Output-Handles."""

    def __init__(
        self,
        dataset_path: str,
        fmt: str | None,
        branch: str | None,
        storage: str | None = None,
    ):
        self._path = dataset_path.strip("/")
        self._storage = (storage or "").lower().strip() or None
        self._branch = branch or get_branch()

        fmt_normalized = (fmt or _default_backend()).lower().strip()
        # Ein SQL-Backend (postgres) erzwingt das Format 'sql'.
        if self._storage and is_sql_backend(self._storage):
            if fmt is not None and fmt_normalized != "sql":
                raise ValueError(
                    f"storage='{self._storage}' nutzt das Format 'sql'; "
                    f"fmt='{fmt_normalized}' ist damit nicht kombinierbar."
                )
            fmt_normalized = "sql"
        self._fmt = fmt_normalized

        # validieren früh, um spätere Überraschungen zu vermeiden
        if self._fmt not in ("delta", "binary", "sql"):
            raise ValueError(f"Unsupported backend fmt='{self._fmt}'")

        # Der Dataset wird lazy erzeugt, um unnötige Zugriffe zu vermeiden
        self._ds: Dataset | None = None

    @property
    def ds(self) -> Dataset:
        if self._ds is None:
            self._ds = Dataset(
                self._path,
                branch=self._branch,
                fmt=self._fmt,
                backend=self._storage,
            )
        return self._ds

    @property
    def storage(self) -> str | None:
        return self._storage

    @property
    def path(self) -> str:
        return self._path

    @property
    def fmt(self) -> str:
        return self._fmt

    @property
    def branch(self) -> str:
        return self._branch


class InputHandle(_BaseHandle):
    """Handle, das in die Transform-Funktion injiziert wird (für Inputs)."""

    # Tabellarisch lesen (delta)
    def dataframe(self) -> pd.DataFrame | pl.DataFrame:
        return self.ds.read()

    # Binary-Unterstützung
    def list_files(self):
        return self.ds.list_files()

    def download_file(self, relpath: str, out_path: str):
        return self.ds.download_file(relpath, out_path)


class OutputHandle(_BaseHandle):
    """Handle, das in die Transform-Funktion injiziert wird (für Outputs)."""

    # Tabellarisch schreiben (delta)
    def write_dataframe(self, df_like: pd.DataFrame | pl.DataFrame | pa.Table, **write_kwargs) -> None:
        pdf = _ensure_pandas(df_like)
        self.ds.write(pdf, **write_kwargs)

    # Direkt wieder lesen (praktisch für Tests)
    def dataframe(self) -> pd.DataFrame | pl.DataFrame:
        return self.ds.read()

    # Binary-Unterstützung
    def upload_file(self, src_path: str, dest_relpath: str) -> None:
        if self.fmt != "binary":
            raise RuntimeError("upload_file() requires fmt='binary'")
        self.ds.upload_file(src_path, dest_relpath)

    def list_files(self):
        if self.fmt != "binary":
            raise RuntimeError("list_files() requires fmt='binary'")
        return self.ds.list_files()

    def download_file(self, relpath: str, out_path: str):
        if self.fmt != "binary":
            raise RuntimeError("download_file() requires fmt='binary'")
        return self.ds.download_file(relpath, out_path)


# ---------------------------------------------------------------------
# Decorator
# ---------------------------------------------------------------------

def transform(**declared_ios: dict[str, Any]):
    """
    Dekorator für Transform-Schritte.

    Verwendung:
        @transform(
            a=Input("input/a", fmt="delta"),
            b=Input("input/b"),  # nimmt ENV-Backend
            out1=Output("output/x", fmt="delta"),
            out2=Output("output/y", fmt="binary"),
        )
        def step(a, b, out1, out2):
            df_a = a.dataframe()
            df_b = b.dataframe()
            df = df_a.to_pandas().append(df_b.to_pandas(), ignore_index=True)

            # Schreiben (Variante 1): manuell
            out1.write_dataframe(df)
            # Binary Beispiel:
            # out2.upload_file("/tmp/x.txt", "2025-11-07/x.txt")

            # Schreiben (Variante 2): automatisch über Return
            # return {"out1": df}

            # Rückgabe der Handles ist optional (Decorator erzeugt sie auch als Resultat)
            return {"out1": out1, "out2": out2}

    Verhalten:
      - Inputs (Input) werden als InputHandle injiziert.
      - Outputs (Output) werden als OutputHandle injiziert.
      - Rückgabe:
          * Dict[str, DataFrame] → automatisch in die gleichnamigen Outputs geschrieben
          * Dict[str, OutputHandle] → unverändert zurück; Decorator gibt Handles zurück
          * None / anderer Typ → Decorator gibt Dict aller OutputHandles zurück
    """

    # Vorab: baue geordnete Maps der Spezifikationen
    input_specs: dict[str, Input] = {}
    output_specs: dict[str, Output] = {}

    for name, spec in declared_ios.items():
        if isinstance(spec, Input):
            input_specs[name] = spec
        elif isinstance(spec, Output):
            output_specs[name] = spec
        else:
            raise TypeError(f"{name}: Unsupported IO spec type: {type(spec)}")

    def decorator(func: Callable[..., Any]) -> Callable[..., dict[str, Any]]:
        @wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
            # 1) Input-Handles (und ggf. Output-Handles) aufbauen
            input_handles: dict[str, InputHandle] = {
                name: InputHandle(spec.dataset, spec.fmt, spec.branch, spec.storage)
                for name, spec in input_specs.items()
            }
            output_handles: dict[str, OutputHandle] = {
                name: OutputHandle(spec.dataset, spec.fmt, spec.branch, spec.storage)
                for name, spec in output_specs.items()
            }

            # 2) Funktionsargumente zusammensetzen: Inputs & Outputs injizieren
            call_kwargs = {**input_handles, **output_handles}
            call_kwargs.update(kwargs)

            # 3) Ausführen
            result = func(*args, **call_kwargs)

            # 4) Ergebnis interpretieren
            #    Fall A: Dict[str, DataFrame/Polars/Arrow] → auto write in gleichnamigen Output
            if isinstance(result, dict):
                wrote_any = False
                for name, artifact in result.items():
                    if name in output_handles and isinstance(
                        artifact, (pd.DataFrame, pl.DataFrame, pa.Table)
                    ):
                        output_handles[name].write_dataframe(artifact)
                        wrote_any = True

                # Wenn die Rückgabe Handles enthält, geben wir sie durch;
                # ansonsten (z. B. DataFrames) geben wir die OutputHandles zurück.
                if any(isinstance(v, OutputHandle) for v in result.values()):
                    return result
                # Falls geschrieben wurde, gib die Handles zurück (praktisch für Tests)
                if wrote_any:
                    return output_handles

            # 5) Ansonsten: Standard-Rückgabe sind die Output-Handles
            return output_handles

        wrapper.__homelab_transform__ = True
        wrapper.__homelab_inputs__ = [spec.dataset for spec in input_specs.values()]
        wrapper.__homelab_outputs__ = [spec.dataset for spec in output_specs.values()]
        wrapper.__homelab_io__ = {
            "inputs": {name: spec.dataset for name, spec in input_specs.items()},
            "outputs": {name: spec.dataset for name, spec in output_specs.items()},
        }

        return wrapper

    return decorator
