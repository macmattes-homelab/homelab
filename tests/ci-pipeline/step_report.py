from homelab.transform import Input, Output, transform


@transform(
    aggregated=Input("analytics/aggregated", fmt="delta"),
    report=Output("reports/final", fmt="binary"),
)
def generate_report(aggregated, report):
    pass
