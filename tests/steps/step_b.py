from homelab.transform import Input, Output, transform


@transform(raw=Input("datasets/raw"), clean=Output("datasets/clean"))
def step_b(raw, clean):
    return None
