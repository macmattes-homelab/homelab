import os

import pytest
import requests

from homelab.connect.vault.auth import _is_token_valid, clear_token, ensure_login


@pytest.mark.skipif(
    os.getenv("CI", "").lower() == "true",
    reason="OIDC login is interactive and should not run in CI",
)
def test_vault_oidc_login_local():
    if os.getenv("HOMELAB_TEST_RUN_OIDC", "").lower() not in ("1", "true", "yes"):
        pytest.skip("Set HOMELAB_TEST_RUN_OIDC=true to run the interactive OIDC test")

    try:
        token = ensure_login()
        assert token
        assert _is_token_valid(token)

        vault_addr = os.getenv("HOMELAB_VAULT_ADDR") or os.getenv(
            "HOMELAB_VAULT_ENDPOINT", "https://vault.example.com"
        )
        test_path = os.getenv(
            "HOMELAB_TEST_VAULT_SECRET_PATH", "secret/data/homelab/dev"
        )
        resp = requests.get(
            f"{vault_addr.rstrip('/')}/v1/{test_path.lstrip('/')}",
            headers={"X-Vault-Token": token},
            timeout=10,
        )
        assert resp.status_code == 200
    finally:
        clear_token()
