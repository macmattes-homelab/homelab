from homelab.pipelines.search import search_steps


def test_search_steps_discovers_transforms():
    steps = search_steps("tests/steps")
    names = [step.name for step in steps]
    assert names == ["step_a", "step_b", "step_c"]

    step_a = steps[0]
    assert step_a.inputs == ["external/source"]
    assert step_a.outputs == ["datasets/raw"]

    step_b = steps[1]
    assert step_b.inputs == ["datasets/raw"]
    assert step_b.outputs == ["datasets/clean"]
