import os

import pytest

from homelab.connect.vault.client import VaultClient


def test_vault_read_simple() -> None:
    addr = os.getenv("HOMELAB_VAULT_ENDPOINT")
    token = os.getenv("HOMELAB_VAULT_TOKEN")
    secret_path = os.getenv("HOMELAB_TEST_VAULT_SECRET_PATH")
    secret_key = os.getenv("HOMELAB_TEST_VAULT_SECRET_KEY")

    if not all([addr, token, secret_path, secret_key]):
        pytest.skip("Vault test env vars not set")

    client = VaultClient(addr, token)
    value = client.get_secret(secret_path, secret_key)
    assert value is not None
