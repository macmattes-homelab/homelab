from homelab.transform import Input, Output, transform


@transform(
    extracted=Input("staging/extracted", fmt="delta"),
    aggregated=Output("analytics/aggregated", fmt="delta"),
)
def transform_step(extracted, aggregated):
    pass
