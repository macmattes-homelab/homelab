from __future__ import annotations

import argparse
import json
import uuid
from collections.abc import Iterable, Sequence

from homelab.connect.config.manager import load_env

from .graph import build_dag
from .search import search_steps
from .status import cancel_requested, report_run_status, report_step_status
from .step import run_step


def _report_outcomes(outcomes: dict[str, str], run_id: str) -> None:
    """Sicherheitsnetz: terminale Stati am Lauf-Ende erneut melden.

    Geht ein einzelner Report unter (Netz/Timeout), korrigiert dieser Schwung
    den persistierten Stand — Steps bleiben so nie auf ``running`` hängen.
    """
    for step_name, status in outcomes.items():
        report_step_status(step_name, status, run_id)


def _run_steps(dag, order) -> None:
    """Führt die Steps in Reihenfolge aus und meldet running/success/failure."""
    run_id = uuid.uuid4().hex
    outcomes: dict[str, str] = {}
    report_run_status("running", run_id)
    for step_name in order:
        # Kooperatives Cancel: vor jedem Step prüfen (laufender Step wird nicht
        # unterbrochen). Abgebrochen wird am Step-Grenzübergang.
        if cancel_requested():
            for remaining in order[order.index(step_name):]:
                outcomes[remaining] = "skipped"
            _report_outcomes(outcomes, run_id)
            report_run_status("cancelled", run_id)
            print("⛔ Pipeline abgebrochen (Abbruch angefordert)")
            return
        print(f"▶️  Running step: {step_name}")
        report_step_status(step_name, "running", run_id)
        try:
            run_step(dag.steps[step_name])
        except Exception:
            outcomes[step_name] = "failure"
            report_step_status(step_name, "failure", run_id)
            # Noch nicht gestartete Steps als übersprungen markieren.
            for remaining in order[order.index(step_name) + 1:]:
                outcomes[remaining] = "skipped"
            _report_outcomes(outcomes, run_id)
            report_run_status("failure", run_id)
            raise
        outcomes[step_name] = "success"
        report_step_status(step_name, "success", run_id)
        print(f"✅  Step completed: {step_name}")
    _report_outcomes(outcomes, run_id)
    report_run_status("success", run_id)


class Pipeline:
    def __init__(self) -> None:
        self._paths: list[str] = []

    def add(self, path: str) -> Pipeline:
        self._paths.append(path)
        return self

    def _load_steps(self):
        if not self._paths:
            raise ValueError("no pipeline paths configured")
        load_env()
        return search_steps(self._paths)

    def print_dag(self) -> str:
        steps = self._load_steps()
        dag = build_dag(steps)
        order = dag.topological_sort()

        lines = ["Steps:"]
        for name in order:
            lines.append(f"- {name}")

        lines.append("Edges:")
        for src in sorted(dag.edges.keys()):
            for dst in sorted(dag.edges[src]):
                lines.append(f"- {src} -> {dst}")

        output = "\n".join(lines)
        print(output)
        return output

    def dag_json(self) -> str:
        steps = self._load_steps()
        dag = build_dag(steps)
        payload = {
            "steps": sorted(dag.steps.keys()),
            "edges": [
                {"from": src, "to": dst}
                for src in sorted(dag.edges.keys())
                for dst in sorted(dag.edges[src])
            ],
        }
        output = json.dumps(payload, indent=2)
        print(output)
        return output

    def _print_dag_json(self) -> str:
        return self.dag_json()

    @staticmethod
    def _parse_args(argv: Iterable[str] | None = None) -> argparse.Namespace:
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
        return parser.parse_args(list(argv) if argv is not None else None)

    def run(
        self,
        run_all: bool = False,
        print_dag: bool = False,
        steps: Iterable[str] | None = None,
        deps: str = "exact",
        argv: Iterable[str] | None = None,
    ) -> list[str]:
        flags = [bool(run_all), bool(print_dag), bool(steps)]
        if sum(flags) != 1:
            if sum(flags) == 0:
                args = self._parse_args(argv)
                return self.run(
                    run_all=args.run,
                    print_dag=args.dag,
                    steps=(
                        [name.strip() for name in args.step.split(",") if name.strip()]
                        if args.step
                        else None
                    ),
                    deps=getattr(args, "deps", "exact"),
                )
            raise ValueError("choose exactly one of: run_all, print_dag, steps")

        if print_dag:
            self.dag_json()
            return []

        dag = build_dag(self._load_steps())

        if steps:
            selected = [name.strip() for name in steps if name.strip()]
            order = dag.topological_sort(dag.closure(selected, deps))
            _run_steps(dag, order)
            return order

        if run_all:
            order = dag.topological_sort()
            _run_steps(dag, order)
            return order

        raise ValueError("invalid run configuration")


def _normalize_paths(pipelines_dirs: str | Iterable[str]) -> Sequence[str]:
    if isinstance(pipelines_dirs, str):
        return [pipelines_dirs]
    return list(pipelines_dirs)


def print_dag(pipelines_dir: str | Iterable[str]) -> str:
    pipeline = Pipeline()
    for path in _normalize_paths(pipelines_dir):
        pipeline.add(path)
    return pipeline._print_dag_json()


def run(
    pipelines_dir: str | Iterable[str],
    mode: str,
    step_name: str | Iterable[str] | None = None,
    deps: str = "exact",
) -> list[str]:
    pipeline = Pipeline()
    for path in _normalize_paths(pipelines_dir):
        pipeline.add(path)

    if mode == "dag":
        return pipeline.run(print_dag=True)

    if mode == "step":
        if not step_name:
            raise ValueError("step_name required for mode 'step'")
        steps = [step_name] if isinstance(step_name, str) else list(step_name)
        return pipeline.run(steps=steps, deps=deps)

    if mode == "run":
        return pipeline.run(run_all=True)

    raise ValueError(f"unsupported mode: {mode}")
