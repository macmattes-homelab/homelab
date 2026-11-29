from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable
from pathlib import Path

from .graph import build_dag
from .pipeline import Pipeline
from .search import search_steps


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Homelab pipelines")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("-r", "--run", action="store_true", help="Run all steps")
    group.add_argument("-e", "--dag", action="store_true", help="Print DAG")
    group.add_argument("-s", "--step", help="Run step(s), comma-separated")
    parser.add_argument(
        "-d", "--deps",
        choices=("exact", "upstream", "downstream", "both"),
        default="exact",
        help="Include step dependencies: upstream/downstream/both (default: exact)",
    )
    return parser


def _resolve_steps_dir(default_steps_dir: str) -> Path:
    base = Path(sys.argv[0]).resolve().parent
    candidate = Path(default_steps_dir)
    if candidate.is_absolute():
        return candidate
    return (base / candidate).resolve()


def run_from_argv(
    default_steps_dir: str = "steps",
    argv: Iterable[str] | None = None,
) -> None:
    parser = build_arg_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    steps_dir = _resolve_steps_dir(default_steps_dir)
    pipeline = Pipeline().add(str(steps_dir))

    if args.dag:
        dag = build_dag(search_steps([steps_dir]))
        payload = {
            "steps": sorted(dag.steps.keys()),
            "edges": [
                {"from": src, "to": dst}
                for src in sorted(dag.edges.keys())
                for dst in sorted(dag.edges[src])
            ],
        }
        print(json.dumps(payload, indent=2))
        return

    if args.step:
        steps = [name.strip() for name in args.step.split(",") if name.strip()]
        pipeline.run(steps=steps, deps=args.deps)
        return

    pipeline.run(run_all=True)
