from homelab.transform import Input, Output, transform


@transform(source=Input("external/source"), raw=Output("datasets/raw"))
def step_a(source, raw):
    return None
