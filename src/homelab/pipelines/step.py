from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Step:
    name: str
    inputs: list[str]
    outputs: list[str]
    func: Callable[[], object]
    source_path: Path


def run_step(step: Step) -> object:
    return step.func()
