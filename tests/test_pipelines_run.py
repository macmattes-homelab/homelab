import json

import pytest

from homelab.pipelines.pipeline import Pipeline, print_dag, run


def test_pipeline_run_step():
    executed = run("tests/steps", mode="step", step_name="step_b")
    assert executed == ["step_b"]


def test_pipeline_run_step_with_upstream_deps():
    executed = run("tests/steps", mode="step", step_name="step_c", deps="upstream")
    assert executed == ["step_a", "step_b", "step_c"]


def test_pipeline_run_step_with_downstream_deps():
    executed = run("tests/steps", mode="step", step_name="step_a", deps="downstream")
    assert executed == ["step_a", "step_b", "step_c"]


def test_pipeline_run_steps_sorted_in_dag_order():
    # Eingabereihenfolge wird ignoriert, Toposort entscheidet
    executed = run("tests/steps", mode="step", step_name=["step_c", "step_a"], deps="exact")
    assert executed == ["step_a", "step_c"]


def test_pipeline_run_step_unknown():
    with pytest.raises(ValueError, match="step not found"):
        run("tests/steps", mode="step", step_name="nope")


def test_pipeline_run_all():
    pipeline = Pipeline().add("tests/steps")
    executed = pipeline.run(run_all=True)
    assert executed == ["step_a", "step_b", "step_c"]


def test_pipeline_print_dag():
    output = print_dag("tests/steps")
    payload = json.loads(output)
    edges = {(item["from"], item["to"]) for item in payload["edges"]}
    assert ("step_a", "step_b") in edges
    assert ("step_b", "step_c") in edges


def test_pipeline_dag_json_public():
    output = Pipeline().add("tests/steps").dag_json()
    payload = json.loads(output)
    assert payload["steps"] == ["step_a", "step_b", "step_c"]
