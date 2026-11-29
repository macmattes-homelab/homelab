from homelab.transform import Input, Output, transform


@transform(
    source=Input("raw/source_data", fmt="binary"),
    extracted=Output("staging/extracted", fmt="delta"),
)
def extract(source, extracted):
    pass
