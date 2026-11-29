from homelab.transform import Input, Output, transform


@transform(clean=Input("datasets/clean"), report=Output("datasets/report"))
def step_c(clean, report):
    return None
