from pathlib import Path

import pytest

from homelab.pipelines.graph import DagBuilder, VisualDagBuilder, build_dag
from homelab.pipelines.search import search_steps
from homelab.pipelines.step import Step


def _chain() -> list[Step]:
    def dummy():
        return None

    src = Path(__file__)
    return [
        Step(name="step_a", inputs=[], outputs=["ds_a"], func=dummy, source_path=src),
        Step(name="step_b", inputs=["ds_a"], outputs=["ds_b"], func=dummy, source_path=src),
        Step(name="step_c", inputs=["ds_b"], outputs=["ds_c"], func=dummy, source_path=src),
        Step(name="step_d", inputs=[], outputs=["ds_d"], func=dummy, source_path=src),
    ]


def test_dag_topological_sort():
    steps = search_steps("tests/steps")
    dag = build_dag(steps)
    order = dag.topological_sort()
    assert order == ["step_a", "step_b", "step_c"]


def test_dag_cycle_detection():
    def dummy():
        return None

    steps = [
        Step(name="step_x", inputs=["ds_b"], outputs=["ds_a"], func=dummy, source_path=__file__),
        Step(name="step_y", inputs=["ds_a"], outputs=["ds_b"], func=dummy, source_path=__file__),
    ]

    dag = build_dag(steps)
    try:
        dag.topological_sort()
    except ValueError as exc:
        assert "cycle" in str(exc)
    else:
        raise AssertionError("expected cycle detection")


def test_closure_exact():
    dag = build_dag(_chain())
    assert dag.closure(["step_b"], "exact") == {"step_b"}


def test_closure_upstream():
    dag = build_dag(_chain())
    assert dag.closure(["step_c"], "upstream") == {"step_a", "step_b", "step_c"}


def test_closure_downstream():
    dag = build_dag(_chain())
    assert dag.closure(["step_a"], "downstream") == {"step_a", "step_b", "step_c"}


def test_closure_both():
    dag = build_dag(_chain())
    assert dag.closure(["step_b"], "both") == {"step_a", "step_b", "step_c"}
    assert "step_d" not in dag.closure(["step_b"], "both")


def test_closure_unknown_step():
    dag = build_dag(_chain())
    with pytest.raises(ValueError, match="step not found"):
        dag.closure(["nope"], "exact")


def test_closure_invalid_direction():
    dag = build_dag(_chain())
    with pytest.raises(ValueError, match="invalid direction"):
        dag.closure(["step_a"], "sideways")


def test_subgraph():
    dag = build_dag(_chain())
    sub = dag.subgraph({"step_a", "step_b"})
    assert set(sub.steps) == {"step_a", "step_b"}
    assert sub.edge_list[0].from_node == "step_a"
    assert sub.edge_list[0].to_node == "step_b"
    with pytest.raises(ValueError, match="step not found"):
        dag.subgraph({"nope"})


def test_topological_sort_subset():
    dag = build_dag(_chain())
    order = dag.topological_sort({"step_b", "step_c"})
    assert order == ["step_b", "step_c"]
    order = dag.topological_sort(dag.closure(["step_c"], "upstream"))
    assert order == ["step_a", "step_b", "step_c"]
    with pytest.raises(ValueError, match="step not found"):
        dag.topological_sort({"nope"})


def test_dag_builder_add_path():
    builder = DagBuilder()
    builder.add_path("tests/steps")
    dag = builder.build()
    assert set(dag.steps) == {"step_a", "step_b", "step_c"}
    assert dag.topological_sort() == ["step_a", "step_b", "step_c"]


def test_visual_dag_builder_add_path():
    builder = VisualDagBuilder()
    builder.add_path("tests/steps")
    dag = builder.build()
    step_nodes = [n for n in dag.nodes.values() if n.type == "step"]
    assert {n.name for n in step_nodes} == {"step_a", "step_b", "step_c"}
    assert any(n.type == "dataset" for n in dag.nodes.values())
