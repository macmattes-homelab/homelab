"""Pipeline DAG (Directed Acyclic Graph) module.

Provides Dag class for working with pipeline steps and their dependencies.
"""
from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from .step import Step


@dataclass(frozen=True)
class Edge:
    """Eine gerichtete Kante im DAG."""
    from_node: str
    to_node: str


@dataclass
class Dag:
    """Gerichteter azyklischer Graph (DAG) von Pipeline-Schritten.
    
    Veränderlich - Steps und Edges können hinzugefügt oder entfernt werden.
    
    Beispiel:
        dag = Dag()
        dag.add_step(Step(name="step_a", inputs=[], outputs=["data"], ...))
        dag.add_step(Step(name="step_b", inputs=["data"], outputs=[], ...))
        dag.add_edge("step_a", "step_b")
        
        # Lesen
        dag.step_list  # [Step("step_a"), Step("step_b")]
        dag.get        # {"steps": {...}, "edges": [...]}
        
        # Queries
        dag.get_step("step_a")
        dag.successors("step_a")   # ["step_b"]
        dag.predecessors("step_b")  # ["step_a"]
        
        # Transformation
        dag.to_visual_dag()  # VisualDag mit Dataset-Nodes
    """
    
    steps: dict[str, Step] = field(default_factory=dict)
    edges: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    
    # ── Rohdaten (readonly nach außen) ─────────────────────────────────────
    
    def __post_init__(self) -> None:
        # Convert edges to defaultdict(set) if regular dict
        if not isinstance(self.edges, defaultdict):
            self.edges = defaultdict(set, {
                k: set(v) if not isinstance(v, set) else v
                for k, v in self.edges.items()
            })
    
    # ── Property: Vollständiges Dict ──────────────────────────────────────
    
    @property
    def get(self) -> dict[str, Any]:
        """Gibt das DAG als vollständiges Dict zurück (für Serialisierung)."""
        return {
            "steps": {
                s.name: {
                    "name": s.name,
                    "inputs": s.inputs,
                    "outputs": s.outputs,
                    "source_path": str(s.source_path),
                }
                for s in self.step_list
            },
            "edges": [
                {"from": e.from_node, "to": e.to_node}
                for e in self.edge_list
            ],
        }
    
    # ── Listen ─────────────────────────────────────────────────────────────
    
    @property
    def step_list(self) -> list[Step]:
        """Alle Steps als sortierte Liste."""
        return sorted(self.steps.values(), key=lambda s: s.name)
    
    @property
    def edge_list(self) -> list[Edge]:
        """Alle Edges als sortierte Liste."""
        return sorted(
            (Edge(src, dst) for src, dsts in self.edges.items() for dst in dsts),
            key=lambda e: (e.from_node, e.to_node)
        )
    
    # ── Manipulation ───────────────────────────────────────────────────────
    
    def add_step(self, step: Step) -> None:
        """Step zum DAG hinzufügen."""
        self.steps[step.name] = step
    
    def remove_step(self, name: str) -> Step | None:
        """Step aus DAG entfernen. Gibt den entfernten Step zurück."""
        step = self.steps.pop(name, None)
        if step:
            # Remove all edges to/from this step
            self.edges.pop(name, None)
            for src in list(self.edges.keys()):
                self.edges[src].discard(name)
        return step
    
    def add_edge(self, from_node: str, to_node: str) -> None:
        """Edge hinzufügen: from_node → to_node."""
        if from_node not in self.steps:
            raise ValueError(f"Step '{from_node}' existiert nicht")
        if to_node not in self.steps:
            raise ValueError(f"Step '{to_node}' existiert nicht")
        self.edges[from_node].add(to_node)
    
    def remove_edge(self, from_node: str, to_node: str) -> bool:
        """Edge entfernen. Gibt True zurück wenn Edge existierte."""
        if from_node in self.edges and to_node in self.edges[from_node]:
            self.edges[from_node].discard(to_node)
            return True
        return False
    
    # ── Queries ────────────────────────────────────────────────────────────
    
    def get_step(self, name: str) -> Step | None:
        """Step nach Namen holen."""
        return self.steps.get(name)
    
    def successors(self, name: str) -> list[str]:
        """Nachgelagerte Steps (die diesen Step als Input brauchen)."""
        return sorted(self.edges.get(name, set()))
    
    def predecessors(self, name: str) -> list[str]:
        """Vorherige Steps (die dieser Step als Input braucht)."""
        return sorted(
            src for src, dsts in self.edges.items() if name in dsts
        )

    # ── Teilauswahl (Step-Ketten) ────────────────────────────────────────

    CLOSURE_DIRECTIONS = ("exact", "upstream", "downstream", "both")

    def closure(self, names: Iterable[str], direction: str = "exact") -> set[str]:
        """Ausgewählte Steps plus optionale Abhängigkeiten.

        direction:
            "exact"      - nur die angegebenen Steps
            "upstream"   - plus transitive Vorgänger (Inputs werden erzeugt)
            "downstream" - plus transitive Nachfolger
            "both"       - plus Vorgänger und Nachfolger
        """
        if direction not in self.CLOSURE_DIRECTIONS:
            raise ValueError(
                f"invalid direction: {direction!r} (choose from {self.CLOSURE_DIRECTIONS})"
            )
        selected = set(names)
        unknown = selected - set(self.steps)
        if unknown:
            raise ValueError(f"step not found: {', '.join(sorted(unknown))}")
        if direction == "exact":
            return selected

        result = set(selected)
        if direction in ("upstream", "both"):
            queue = list(selected)
            while queue:
                for pred in self.predecessors(queue.pop()):
                    if pred not in result:
                        result.add(pred)
                        queue.append(pred)
        if direction in ("downstream", "both"):
            queue = list(selected)
            while queue:
                for succ in self.successors(queue.pop()):
                    if succ not in result:
                        result.add(succ)
                        queue.append(succ)
        return result

    def subgraph(self, names: Iterable[str]) -> Dag:
        """Neuer DAG mit nur den angegebenen Steps und ihren internen Kanten."""
        keep = set(names)
        unknown = keep - set(self.steps)
        if unknown:
            raise ValueError(f"step not found: {', '.join(sorted(unknown))}")
        sub = Dag()
        for name in keep:
            sub.add_step(self.steps[name])
        for src, dsts in self.edges.items():
            if src in keep:
                for dst in dsts:
                    if dst in keep:
                        sub.edges[src].add(dst)
        return sub

    # ── Transformationen ────────────────────────────────────────────────────
    
    def to_visual_dag(self) -> VisualDag:
        """Zu VisualDag mit Dataset-Nodes konvertieren."""
        return build_visual_dag(self.step_list)
    
    # ── Algorithmen ───────────────────────────────────────────────────────
    
    def topological_sort(self, names: Iterable[str] | None = None) -> list[str]:
        """Schritte in topologischer Reihenfolge (Abhängigkeiten zuerst).

        Mit `names` wird nur die Teilmenge sortiert; Kanten zu Steps
        außerhalb der Teilmenge werden ignoriert.
        """
        if names is None:
            include = set(self.steps)
        else:
            include = set(names)
            unknown = include - set(self.steps)
            if unknown:
                raise ValueError(f"step not found: {', '.join(sorted(unknown))}")

        incoming: dict[str, int] = dict.fromkeys(include, 0)
        for src, dsts in self.edges.items():
            if src not in include:
                continue
            for dst in dsts:
                if dst in incoming:
                    incoming[dst] += 1

        ready = sorted([name for name, count in incoming.items() if count == 0])
        order: list[str] = []

        while ready:
            node = ready.pop(0)
            order.append(node)
            for dst in sorted(self.edges.get(node, set())):
                if dst not in incoming:
                    continue
                incoming[dst] -= 1
                if incoming[dst] == 0:
                    ready.append(dst)
                    ready.sort()

        if len(order) != len(include):
            raise ValueError("cycle detected in pipeline DAG")

        return order
    
    def validate(self) -> list[str]:
        """DAG validieren und Warnungen zurückgeben."""
        warnings: list[str] = []
        
        # Prüfe auf verwaiste Steps (keine Connections)
        for name in self.steps:
            has_incoming = any(name in dsts for dsts in self.edges.values())
            has_outgoing = bool(self.edges.get(name))
            if not has_incoming and not has_outgoing and len(self.steps) > 1:
                warnings.append(f"Step '{name}' hat keine Verbindungen")
        
        # Prüfe auf fehlende Step-Referenzen in Edges
        for src, dsts in self.edges.items():
            if src not in self.steps:
                warnings.append(f"Edge-Quelle '{src}' referenziert nicht-existierenden Step")
            for dst in dsts:
                if dst not in self.steps:
                    warnings.append(f"Edge-Ziel '{dst}' referenziert nicht-existierenden Step")
        
        return warnings
    
    # ── Serialisierung ────────────────────────────────────────────────────
    
    def to_json(self) -> str:
        """Als JSON String serialisieren."""
        return json.dumps(self.get, indent=2)


# Legacy: VisualDag und VisualNode für Frontend
@dataclass(frozen=True)
class VisualNode:
    """Ein Node für den visuellen DAG - kann Step oder Dataset sein."""
    id: str
    type: str  # "step" oder "dataset"
    name: str
    step_name: str | None = None
    source_path: str | None = None
    inputs: list[str] | None = None
    outputs: list[str] | None = None


@dataclass(frozen=True)
class VisualEdge:
    """Eine Kante zwischen zwei visuellen Nodes."""
    from_node: str
    to_node: str


@dataclass(frozen=True)
class VisualDag:
    """Erweiterter DAG mit Dataset-Nodes für Visualisierung.
    
    Statt:   StepA -> StepB -> StepC
    Haben:   Dataset1 -> StepA -> Dataset2 -> StepB -> Dataset3 -> StepC -> Dataset4
    
    Kanten verbinden Datasets mit Steps (für Inputs) und Steps mit Datasets (für Outputs).
    """
    nodes: dict[str, VisualNode]
    edges: list[VisualEdge]
    
    def to_dict(self) -> dict[str, Any]:
        return {
            "nodes": [
                {
                    "id": node.id,
                    "type": node.type,
                    "name": node.name,
                    "step_name": node.step_name,
                    "source_path": node.source_path,
                    "inputs": node.inputs,
                    "outputs": node.outputs,
                }
                for node in self.nodes.values()
            ],
            "edges": [
                {"from": edge.from_node, "to": edge.to_node}
                for edge in self.edges
            ],
        }
    
    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2)


def build_dag(steps: list[Step]) -> Dag:
    """Baut einen DAG aus einer Liste von Steps."""
    dag = Dag()
    for step in steps:
        dag.add_step(step)
    
    # Build edges from step inputs/outputs
    output_to_step: dict[str, str] = {}
    for step in steps:
        for output in step.outputs:
            output_to_step[output] = step.name
    
    for step in steps:
        for inp in step.inputs:
            src = output_to_step.get(inp)
            if src and src != step.name:
                dag.add_edge(src, step.name)
    
    return dag


def build_visual_dag(steps: list[Step]) -> VisualDag:
    """Baut einen visuellen DAG mit Dataset-Nodes zwischen Steps.
    
    Statt:
        StepA -> StepB -> StepC
    
    Produziert:
        Dataset_input_A -> StepA -> Dataset_output_A -> Dataset_input_B -> StepB -> ...
    
    Args:
        steps: Liste von Steps.
    
    Returns:
        VisualDag mit Nodes und Kanten für Visualisierung.
    """
    # Track all datasets
    dataset_producers: dict[str, str] = {}  # dataset_name -> step_name
    dataset_consumers: dict[str, list[str]] = {}  # dataset_name -> [step_names]
    
    for step in steps:
        for output in step.outputs:
            dataset_producers[output] = step.name
        for inp in step.inputs:
            if inp not in dataset_consumers:
                dataset_consumers[inp] = []
            dataset_consumers[inp].append(step.name)
    
    # Collect all unique datasets
    all_datasets: set[str] = set()
    for step in steps:
        all_datasets.update(step.inputs)
        all_datasets.update(step.outputs)
    
    # Build nodes
    nodes: dict[str, VisualNode] = {}
    
    # Add step nodes
    for step in steps:
        node_id = f"step:{step.name}"
        nodes[node_id] = VisualNode(
            id=node_id,
            type="step",
            name=step.name,
            step_name=step.name,
            source_path=str(step.source_path),
            inputs=step.inputs,
            outputs=step.outputs,
        )
    
    # Add dataset nodes
    for dataset_name in sorted(all_datasets):
        node_id = f"dataset:{dataset_name}"
        nodes[node_id] = VisualNode(
            id=node_id,
            type="dataset",
            name=dataset_name,
            step_name=None,
            source_path=None,
            inputs=None,
            outputs=None,
        )
    
    # Build edges
    edges: list[VisualEdge] = []
    
    for step in steps:
        step_node_id = f"step:{step.name}"
        
        # Step -> Dataset (für Outputs)
        for output in step.outputs:
            dataset_node_id = f"dataset:{output}"
            edges.append(VisualEdge(from_node=step_node_id, to_node=dataset_node_id))
        
        # Dataset -> Step (für Inputs, nur wenn von anderem Step produziert)
        for inp in step.inputs:
            dataset_node_id = f"dataset:{inp}"
            if inp in dataset_producers and dataset_producers[inp] != step.name:
                edges.append(VisualEdge(from_node=dataset_node_id, to_node=step_node_id))
    
    return VisualDag(nodes=nodes, edges=edges)


class VisualDagBuilder:
    """Builder für VisualDag mit Dataset Nodes."""
    
    def __init__(self) -> None:
        self._nodes: dict[str, VisualNode] = {}
        self._edges: list[VisualEdge] = []
    
    def add_step_node(self, step: Step) -> VisualDagBuilder:
        node_id = f"step:{step.name}"
        self._nodes[node_id] = VisualNode(
            id=node_id,
            type="step",
            name=step.name,
            step_name=step.name,
            source_path=str(step.source_path),
            inputs=step.inputs,
            outputs=step.outputs,
        )
        return self
    
    def add_dataset_node(self, name: str) -> VisualDagBuilder:
        node_id = f"dataset:{name}"
        self._nodes[node_id] = VisualNode(
            id=node_id,
            type="dataset",
            name=name,
            step_name=None,
            source_path=None,
            inputs=None,
            outputs=None,
        )
        return self
    
    def add_edge(self, from_id: str, to_id: str) -> VisualDagBuilder:
        self._edges.append(VisualEdge(from_node=from_id, to_node=to_id))
        return self

    def add_path(self, path: str) -> VisualDagBuilder:
        """Steps aus einem Verzeichnis laden und als Nodes/Kanten hinzufügen."""
        from .search import search_steps

        steps = search_steps(path)
        built = build_visual_dag(steps)
        self._nodes.update(built.nodes)
        self._edges.extend(built.edges)
        return self

    def build(self) -> VisualDag:
        return VisualDag(nodes=self._nodes, edges=self._edges)


class DagBuilder:
    """Builder für Dag (veränderlich)."""
    
    def __init__(self) -> None:
        self._dag = Dag()
    
    def add_step(self, step: Step) -> DagBuilder:
        self._dag.add_step(step)
        return self
    
    def add_edge(self, from_node: str, to_node: str) -> DagBuilder:
        self._dag.add_edge(from_node, to_node)
        return self

    def add_path(self, path: str) -> DagBuilder:
        """Steps aus einem Verzeichnis laden und zum DAG hinzufügen."""
        from .search import search_steps

        built = build_dag(search_steps(path))
        for step in built.step_list:
            self._dag.add_step(step)
        for edge in built.edge_list:
            self._dag.edges[edge.from_node].add(edge.to_node)
        return self

    def build(self) -> Dag:
        return self._dag
