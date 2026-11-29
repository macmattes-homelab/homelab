from __future__ import annotations

from deltalake import DeltaTable, write_deltalake
from deltalake.exceptions import TableNotFoundError

from .base import DatasetFormat
from .binary import BinaryFormat
from .delta import DeltaFormat
from .sql import SqlFormat

FORMAT_REGISTRY: dict[str, type[DatasetFormat]] = {
    "binary": BinaryFormat,
    "delta": DeltaFormat,
    "sql": SqlFormat,
}


def get_format_backend(fmt: str) -> type[DatasetFormat]:
    fmt_key = fmt.lower().strip()
    if fmt_key not in FORMAT_REGISTRY:
        raise ValueError(
            f"Format '{fmt}' nicht unterstützt (nur {sorted(FORMAT_REGISTRY)})."
        )
    return FORMAT_REGISTRY[fmt_key]


__all__ = [
    "FORMAT_REGISTRY",
    "BinaryFormat",
    "DatasetFormat",
    "DeltaFormat",
    "DeltaTable",
    "SqlFormat",
    "TableNotFoundError",
    "get_format_backend",
    "write_deltalake",
]
