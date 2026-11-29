from __future__ import annotations

import importlib.util
from collections.abc import Iterable, Sequence
from pathlib import Path
from types import ModuleType

from .step import Step


def _load_module_from_path(path: Path) -> ModuleType:
    module_name = f"homelab_pipelines_{path.stem}_{abs(hash(path))}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load module from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _collect_steps_from_module(module: ModuleType, source_path: Path) -> list[Step]:
    steps: list[Step] = []
    for name in dir(module):
        obj = getattr(module, name)
        if callable(obj) and getattr(obj, "__homelab_transform__", False):
            inputs = list(getattr(obj, "__homelab_inputs__", []))
            outputs = list(getattr(obj, "__homelab_outputs__", []))
            steps.append(
                Step(
                    name=obj.__name__,
                    inputs=inputs,
                    outputs=outputs,
                    func=obj,
                    source_path=source_path,
                )
            )
    return steps


def _iter_pipeline_roots(pipelines_dirs: Iterable[str | Path]) -> Sequence[Path]:
    roots: list[Path] = []
    for entry in pipelines_dirs:
        root = Path(entry).resolve()
        if not root.exists():
            raise FileNotFoundError(f"pipelines dir not found: {root}")
        roots.append(root)
    return roots


def search_steps(pipelines_dirs: str | Path | Iterable[str | Path]) -> list[Step]:
    if isinstance(pipelines_dirs, (str, Path)):
        roots = _iter_pipeline_roots([pipelines_dirs])
    else:
        roots = _iter_pipeline_roots(pipelines_dirs)

    steps: list[Step] = []
    for root in roots:
        for path in sorted(root.rglob("*.py")):
            module = _load_module_from_path(path)
            steps.extend(_collect_steps_from_module(module, path))

    steps.sort(key=lambda s: s.name)
    return steps
