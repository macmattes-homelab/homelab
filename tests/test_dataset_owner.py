from homelab.dataset import Dataset


def _dataset_with_meta(meta: dict) -> Dataset:
    ds = Dataset.__new__(Dataset)
    ds._read_meta = lambda: meta  # type: ignore[method-assign]
    return ds


def test_dataset_owner_from_branch_metadata():
    ds = _dataset_with_meta({"branch": {"owner": "alice"}})
    assert ds.owner == "alice"


def test_dataset_owner_missing():
    assert _dataset_with_meta({}).owner is None
    assert _dataset_with_meta({"branch": {}}).owner is None
    assert _dataset_with_meta({"branch": "broken"}).owner is None
