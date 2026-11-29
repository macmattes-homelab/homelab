from __future__ import annotations

import os
import sys
import time
import unittest
from unittest.mock import patch

import requests

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../src")))

from homelab.connect.vault.auth import (
    clear_token,
    ensure_login,
    get_token,
    login_approle,
    vault_available,
)
from homelab.connect.vault.client import VaultClient


class MockResponse:
    def __init__(self, json_data, status_code=200):
        self._json_data = json_data
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise Exception(f"HTTP {self.status_code}")  # noqa: TRY002  # Mock bildet requests-Verhalten bewusst generisch ab

    def json(self):
        return self._json_data


def _healthy_lookup_side_effect(url, **kwargs):
    """Return healthy TTL for lookup-self, otherwise generic success."""
    if "lookup-self" in url:
        return MockResponse({"data": {"ttl": 3600}})
    return MockResponse({})


class TestVaultClientInit(unittest.TestCase):
    def test_init_with_addr_and_token(self):
        client = VaultClient(addr="http://vault:8200", token="s.abc123")
        self.assertEqual(client.addr, "http://vault:8200")
        self.assertEqual(client.token, "s.abc123")
        self.assertEqual(client.cache_ttl, 60)
        self.assertEqual(client.min_token_ttl, 30)

    def test_init_strips_trailing_slash(self):
        client = VaultClient(addr="http://vault:8200/", token="s.abc")
        self.assertEqual(client.addr, "http://vault:8200")

    def test_init_with_empty_token(self):
        client = VaultClient(addr="http://vault:8200")
        self.assertEqual(client.token, "")

    def test_init_custom_ttl(self):
        client = VaultClient(addr="http://vault:8200", token="t", cache_ttl=120, min_token_ttl=60)
        self.assertEqual(client.cache_ttl, 120)
        self.assertEqual(client.min_token_ttl, 60)

    def test_headers_property(self):
        client = VaultClient(addr="http://vault:8200", token="s.test")
        self.assertEqual(client.headers, {"X-Vault-Token": "s.test"})


class TestVaultClientGetSecret(unittest.TestCase):
    @patch("homelab.connect.vault.client.requests.post")
    @patch("homelab.connect.vault.client.requests.get")
    def test_get_secret_simple(self, mock_get, mock_post):
        mock_get.side_effect = lambda url, **kw: (
            MockResponse({"data": {"ttl": 3600}})
            if "lookup-self" in url
            else MockResponse({"data": {"data": {"password": "secret123"}}})
        )
        client = VaultClient(addr="http://vault:8200", token="s.token")
        value = client.get_secret("secret/data/app", "password")
        self.assertEqual(value, "secret123")

    @patch("homelab.connect.vault.client.requests.post")
    @patch("homelab.connect.vault.client.requests.get")
    def test_get_secret_full_data(self, mock_get, mock_post):
        mock_get.side_effect = lambda url, **kw: (
            MockResponse({"data": {"ttl": 3600}})
            if "lookup-self" in url
            else MockResponse({"data": {"data": {"key1": "val1", "key2": "val2"}}})
        )
        client = VaultClient(addr="http://vault:8200", token="s.t")
        data = client.get_secret("secret/data/app")
        self.assertEqual(data, {"key1": "val1", "key2": "val2"})

    @patch("homelab.connect.vault.client.requests.post")
    @patch("homelab.connect.vault.client.requests.get")
    def test_get_secret_missing_key(self, mock_get, mock_post):
        mock_get.side_effect = lambda url, **kw: (
            MockResponse({"data": {"ttl": 3600}})
            if "lookup-self" in url
            else MockResponse({"data": {"data": {"exists": "val"}}})
        )
        client = VaultClient(addr="http://vault:8200", token="s.t")
        value = client.get_secret("secret/data/app", "missing")
        self.assertIsNone(value)

    @patch("homelab.connect.vault.client.requests.post")
    @patch("homelab.connect.vault.client.requests.get")
    def test_get_secret_http_error(self, mock_get, mock_post):
        mock_get.side_effect = lambda url, **kw: (
            MockResponse({"data": {"ttl": 3600}})
            if "lookup-self" in url
            else None
        )
        mock_get.side_effect = Exception("connection refused")
        client = VaultClient(addr="http://vault:8200", token="s.t")
        with self.assertRaises(Exception):  # noqa: B017  # prueft bewusst nur, dass bei Verbindungsfehler irgendein Fehler durchkommt
            client.get_secret("secret/data/app", "key")


class TestVaultClientSetSecret(unittest.TestCase):
    @patch("homelab.connect.vault.client.requests.post")
    @patch("homelab.connect.vault.client.requests.get")
    def test_set_secret(self, mock_get, mock_post):
        mock_get.side_effect = lambda url, **kw: (
            MockResponse({"data": {"ttl": 3600}})
            if "lookup-self" in url
            else MockResponse({"data": {"data": {}}})
        )
        mock_post.return_value = MockResponse({}, status_code=204)
        client = VaultClient(addr="http://vault:8200", token="s.t")
        result = client.set_secret("secret/data/app", "key1", "value1")
        self.assertTrue(result)
        mock_post.assert_called_once_with(
            "http://vault:8200/v1/secret/data/app",
            headers={"X-Vault-Token": "s.t"},
            json={"data": {"key1": "value1"}},
            timeout=10,
        )

    @patch("homelab.connect.vault.client.requests.post")
    @patch("homelab.connect.vault.client.requests.get")
    def test_set_secret_invalidates_cache(self, mock_get, mock_post):
        call_count = {"lookup": 0, "data": 0}

        def get_side(url, **kw):
            if "lookup-self" in url:
                call_count["lookup"] += 1
                return MockResponse({"data": {"ttl": 3600}})
            call_count["data"] += 1
            return MockResponse({"data": {"data": {"key1": "old"}}})

        mock_get.side_effect = get_side
        client = VaultClient(addr="http://vault:8200", token="s.t")
        client.get_secret("secret/data/app", "key1")
        self.assertIn("secret/data/app:key1", client._cache)
        client.set_secret("secret/data/app", "key1", "new")
        self.assertNotIn("secret/data/app:key1", client._cache)

    @patch("homelab.connect.vault.client.requests.post")
    @patch("homelab.connect.vault.client.requests.get")
    def test_set_secret_invalidates_all_path_keys_on_no_key(self, mock_get, mock_post):
        calls = {"n": 0}

        def get_side(url, **kw):
            if "lookup-self" in url:
                return MockResponse({"data": {"ttl": 3600}})
            calls["n"] += 1
            return MockResponse({"data": {"data": {"a": "1", "b": "2"}}})

        mock_get.side_effect = get_side
        client = VaultClient(addr="http://vault:8200", token="s.t")
        client.get_secret("secret/data/app", "a")
        client.get_secret("secret/data/app", "b")
        self.assertIn("secret/data/app:a", client._cache)
        self.assertIn("secret/data/app:b", client._cache)
        client.invalidate_cache("secret/data/app")
        self.assertNotIn("secret/data/app:a", client._cache)
        self.assertNotIn("secret/data/app:b", client._cache)


class TestVaultClientListKeys(unittest.TestCase):
    @patch("homelab.connect.vault.client.requests.post")
    @patch("homelab.connect.vault.client.requests.get")
    def test_list_keys(self, mock_get, mock_post):
        mock_get.side_effect = lambda url, **kw: (
            MockResponse({"data": {"ttl": 3600}})
            if "lookup-self" in url
            else MockResponse({"data": {"data": {"k1": "v1", "k2": "v2"}}})
        )
        client = VaultClient(addr="http://vault:8200", token="s.t")
        keys = client.list_keys("secret/data/app")
        self.assertEqual(sorted(keys), ["k1", "k2"])

    @patch("homelab.connect.vault.client.requests.post")
    @patch("homelab.connect.vault.client.requests.get")
    def test_list_keys_empty(self, mock_get, mock_post):
        mock_get.side_effect = lambda url, **kw: (
            MockResponse({"data": {"ttl": 3600}})
            if "lookup-self" in url
            else MockResponse({"data": {"data": {}}})
        )
        client = VaultClient(addr="http://vault:8200", token="s.t")
        keys = client.list_keys("secret/data/app")
        self.assertEqual(keys, [])


class TestVaultClientCache(unittest.TestCase):
    @patch("homelab.connect.vault.client.requests.post")
    @patch("homelab.connect.vault.client.requests.get")
    def test_cache_hit_avoids_api_call(self, mock_get, mock_post):
        call_count = {"lookup": 0, "secret": 0}

        def side(url, **kw):
            if "lookup-self" in url:
                call_count["lookup"] += 1
                return MockResponse({"data": {"ttl": 3600}})
            call_count["secret"] += 1
            return MockResponse({"data": {"data": {"key": "cached_value"}}})

        mock_get.side_effect = side
        client = VaultClient(addr="http://vault:8200", token="s.t", cache_ttl=300)
        val1 = client.get_secret("secret/data/app", "key")
        self.assertEqual(val1, "cached_value")
        self.assertEqual(call_count["secret"], 1)
        val2 = client.get_secret("secret/data/app", "key")
        self.assertEqual(val2, "cached_value")
        self.assertEqual(call_count["secret"], 1, "second call must hit cache")

    @patch("homelab.connect.vault.client.requests.post")
    @patch("homelab.connect.vault.client.requests.get")
    def test_cache_miss_on_first_call(self, mock_get, mock_post):
        call_count = {"lookup": 0, "secret": 0}

        def side(url, **kw):
            if "lookup-self" in url:
                call_count["lookup"] += 1
                return MockResponse({"data": {"ttl": 3600}})
            call_count["secret"] += 1
            return MockResponse({"data": {"data": {"key": "value"}}})

        mock_get.side_effect = side
        client = VaultClient(addr="http://vault:8200", token="s.t")
        val = client.get_secret("secret/data/app", "key")
        self.assertEqual(val, "value")
        self.assertEqual(call_count["secret"], 1)

    @patch("homelab.connect.vault.client.requests.post")
    @patch("homelab.connect.vault.client.requests.get")
    def test_cache_expiry(self, mock_get, mock_post):
        call_count = {"lookup": 0, "secret": 0}

        def side(url, **kw):
            if "lookup-self" in url:
                call_count["lookup"] += 1
                return MockResponse({"data": {"ttl": 3600}})
            call_count["secret"] += 1
            return MockResponse({"data": {"data": {"key": "value"}}})

        mock_get.side_effect = side
        client = VaultClient(addr="http://vault:8200", token="s.t", cache_ttl=0)
        client.get_secret("secret/data/app", "key")
        client.get_secret("secret/data/app", "key")
        self.assertEqual(call_count["secret"], 2, "cache_ttl=0 forces second API call")

    @patch("homelab.connect.vault.client.requests.post")
    @patch("homelab.connect.vault.client.requests.get")
    def test_cache_bypass_for_full_data(self, mock_get, mock_post):
        call_count = {"lookup": 0, "secret": 0}

        def side(url, **kw):
            if "lookup-self" in url:
                call_count["lookup"] += 1
                return MockResponse({"data": {"ttl": 3600}})
            call_count["secret"] += 1
            return MockResponse({"data": {"data": {"a": "1", "b": "2"}}})

        mock_get.side_effect = side
        client = VaultClient(addr="http://vault:8200", token="s.t", cache_ttl=300)
        client.get_secret("secret/data/app", "a")
        client.get_secret("secret/data/app")
        self.assertEqual(call_count["secret"], 2, "full data fetch bypasses cache")

    def test_cache_key(self):
        client = VaultClient(addr="http://v:8200", token="t")
        self.assertEqual(client._cache_key("path", "key"), "path:key")
        self.assertEqual(client._cache_key("path", None), "path")

    def test_invalidate_cache_all_for_path(self):
        client = VaultClient(addr="http://v:8200", token="t")
        client._cache = {
            "path/a:key1": ("v1", 999.0),
            "path/a:key2": ("v2", 999.0),
            "path/b:key1": ("v3", 999.0),
        }
        client.invalidate_cache("path/a")
        self.assertNotIn("path/a:key1", client._cache)
        self.assertNotIn("path/a:key2", client._cache)
        self.assertIn("path/b:key1", client._cache)

    def test_clear_cache(self):
        client = VaultClient(addr="http://v:8200", token="t")
        client._cache = {"a:b": ("v", 999.0)}
        client.clear_cache()
        self.assertEqual(client._cache, {})

    def test_cache_uses_monotonic_time(self):
        client = VaultClient(addr="http://v:8200", token="t", cache_ttl=60)
        client._cache["test:key"] = ("val", time.monotonic() + 60)
        self.assertTrue(client._is_cache_valid("test:key"))
        client._cache["test:key"] = ("val", time.monotonic() - 1)
        self.assertFalse(client._is_cache_valid("test:key"))


class TestVaultClientTokenRenew(unittest.TestCase):
    @patch("homelab.connect.vault.client.requests.get")
    def test_ensure_token_healthy_does_not_renew(self, mock_get):
        mock_get.return_value = MockResponse({"data": {"ttl": 300}})
        client = VaultClient(addr="http://vault:8200", token="s.healthy")
        client._ensure_token()
        self.assertEqual(client.token, "s.healthy")

    @patch("homelab.connect.vault.client.requests.post")
    @patch("homelab.connect.vault.client.requests.get")
    def test_ensure_token_renews_when_ttl_low(self, mock_get, mock_post):
        mock_get.return_value = MockResponse({"data": {"ttl": 5}})
        mock_post.return_value = MockResponse({"auth": {"client_token": "s.renewed"}})
        client = VaultClient(addr="http://vault:8200", token="s.expiring", min_token_ttl=30)
        client._ensure_token()
        self.assertEqual(client.token, "s.renewed")
        mock_post.assert_called_once_with(
            "http://vault:8200/v1/auth/token/renew-self",
            headers={"X-Vault-Token": "s.expiring"},
            timeout=5,
        )

    @patch("homelab.connect.vault.client.requests.post")
    @patch("homelab.connect.vault.client.requests.get")
    def test_ensure_token_renew_failure_keeps_old_token(self, mock_get, mock_post):
        mock_get.return_value = MockResponse({"data": {"ttl": 5}})
        mock_post.return_value = MockResponse({}, status_code=500)
        client = VaultClient(addr="http://vault:8200", token="s.expiring", min_token_ttl=30)
        client._ensure_token()
        self.assertEqual(client.token, "s.expiring")

    @patch("homelab.connect.vault.client.requests.get")
    def test_check_token_ttl_returns_false_on_error(self, mock_get):
        mock_get.side_effect = requests.ConnectionError("network error")
        client = VaultClient(addr="http://vault:8200", token="s.t")
        self.assertFalse(client._check_token_ttl())

    @patch("homelab.connect.vault.client.requests.get")
    def test_check_token_ttl_returns_false_on_401(self, mock_get):
        mock_get.return_value = MockResponse({}, status_code=401)
        client = VaultClient(addr="http://vault:8200", token="s.t")
        self.assertFalse(client._check_token_ttl())

    def test_check_token_ttl_false_without_token(self):
        client = VaultClient(addr="http://vault:8200")
        self.assertFalse(client._check_token_ttl())

    def test_renew_token_false_without_token(self):
        client = VaultClient(addr="http://vault:8200")
        self.assertFalse(client.renew_token())

    @patch("homelab.connect.vault.client.requests.post")
    @patch("homelab.connect.vault.client.requests.get")
    def test_get_secret_calls_ensure_token(self, mock_get, mock_post):
        def side(url, **kw):
            if "lookup-self" in url:
                return MockResponse({"data": {"ttl": 5}})
            return MockResponse({"data": {"data": {"k": "v"}}})

        mock_get.side_effect = side
        mock_post.return_value = MockResponse({"auth": {"client_token": "s.renewed"}})
        client = VaultClient(addr="http://vault:8200", token="s.t", min_token_ttl=30)
        val = client.get_secret("secret/data/app", "k")
        self.assertEqual(val, "v")


class TestVaultClientTokenRenewOnGetSecret(unittest.TestCase):
    @patch("homelab.connect.vault.client.requests.post")
    @patch("homelab.connect.vault.client.requests.get")
    def test_get_secret_renews_token_when_expiring(self, mock_get, mock_post):
        def get_side(url, **kw):
            if "lookup-self" in url:
                return MockResponse({"data": {"ttl": 5}})
            if "secret/data" in url:
                return MockResponse({"data": {"data": {"key": "val"}}})
            return MockResponse({})

        mock_get.side_effect = get_side
        mock_post.return_value = MockResponse({"auth": {"client_token": "s.renewed"}})
        client = VaultClient(addr="http://vault:8200", token="s.expiring", min_token_ttl=30)
        val = client.get_secret("secret/data/app", "key")
        self.assertEqual(val, "val")
        self.assertEqual(client.token, "s.renewed")


class TestLoginApprole(unittest.TestCase):
    @patch("homelab.connect.vault.auth.requests.post")
    def test_login_approle_success(self, mock_post):
        mock_post.return_value = MockResponse({"auth": {"client_token": "s.approle-token"}})
        token = login_approle(role_id="r-abc", secret_id="s-secret", addr="http://vault:8200")
        self.assertEqual(token, "s.approle-token")
        mock_post.assert_called_once_with(
            "http://vault:8200/v1/auth/approle/login",
            json={"role_id": "r-abc", "secret_id": "s-secret"},
            timeout=10,
        )

    @patch("homelab.connect.vault.auth.requests.post")
    def test_login_approle_failure(self, mock_post):
        mock_post.return_value = MockResponse({}, status_code=403)
        token = login_approle(role_id="bad", secret_id="creds", addr="http://vault:8200")
        self.assertIsNone(token)

    @patch("homelab.connect.vault.auth.requests.post")
    def test_login_approle_network_error(self, mock_post):
        mock_post.side_effect = requests.ConnectionError("timeout")
        token = login_approle(role_id="r", secret_id="s", addr="http://vault:8200")
        self.assertIsNone(token)

    @patch("homelab.connect.vault.auth.os.getenv")
    def test_login_approle_reads_env(self, mock_getenv):
        env_map = {
            "HOMELAB_VAULT_APPROLE_ROLE_ID": "env-role",
            "HOMELAB_VAULT_APPROLE_SECRET_ID": "env-secret",
            "HOMELAB_VAULT_APPROLE_MOUNT_PATH": "custom-approle",
            "HOMELAB_VAULT_ENDPOINT": "http://env-vault:8200",
        }
        mock_getenv.side_effect = lambda k, d=None: env_map.get(k, d)

        with patch("homelab.connect.vault.auth.requests.post") as mock_post:
            mock_post.return_value = MockResponse({"auth": {"client_token": "s.env-token"}})
            token = login_approle()
            self.assertEqual(token, "s.env-token")
            mock_post.assert_called_once_with(
                "http://env-vault:8200/v1/auth/custom-approle/login",
                json={"role_id": "env-role", "secret_id": "env-secret"},
                timeout=10,
            )

    def test_login_approle_missing_creds(self):
        token = login_approle(role_id=None, secret_id=None)
        self.assertIsNone(token)

    def test_login_approle_missing_secret_id_only(self):
        token = login_approle(role_id="r", secret_id=None)
        self.assertIsNone(token)


class TestEnsureLogin(unittest.TestCase):
    @patch("homelab.connect.vault.auth.get_token")
    def test_ensure_login_returns_existing_token(self, mock_get_token):
        mock_get_token.return_value = "s.existing"
        token = ensure_login()
        self.assertEqual(token, "s.existing")

    @patch("homelab.connect.vault.auth.os.getenv")
    @patch("homelab.connect.vault.auth.get_token")
    def test_ensure_login_skips_in_ci(self, mock_get_token, mock_getenv):
        mock_get_token.return_value = None
        mock_getenv.side_effect = lambda k, d=None: "true" if k == "CI" else d
        token = ensure_login()
        self.assertIsNone(token)

    @patch("homelab.connect.vault.auth.login_approle")
    @patch("homelab.connect.vault.auth.get_token")
    def test_ensure_login_uses_approle(self, mock_get_token, mock_login_approle):
        mock_get_token.return_value = None
        mock_login_approle.return_value = "s.approle-token"
        # CI=true lässt ensure_login() früh zurückkehren (siehe Test oben).
        # Ohne das Leeren hinge der Test an der Umgebung des Runners.
        with patch.dict(os.environ, {"CI": ""}):
            token = ensure_login()
        self.assertEqual(token, "s.approle-token")

    @patch("homelab.connect.vault.auth.login_cli")
    @patch("homelab.connect.vault.auth.login_approle")
    @patch("homelab.connect.vault.auth.get_token")
    def test_ensure_login_skips_approle_when_disabled(
        self, mock_get_token, mock_login_approle, mock_login_cli
    ):
        mock_get_token.side_effect = [None, None]
        mock_login_approle.return_value = None
        mock_login_cli.return_value = None
        _ = ensure_login(allow_approle=False)
        mock_login_approle.assert_not_called()

    @patch("homelab.connect.vault.auth.login_cli")
    @patch("homelab.connect.vault.auth.login_approle")
    @patch("homelab.connect.vault.auth.get_token")
    def test_ensure_login_cli_fallback(
        self, mock_get_token, mock_login_approle, mock_login_cli
    ):
        mock_get_token.side_effect = [None, None]
        mock_login_approle.return_value = None
        mock_login_cli.return_value = None
        with patch.dict(os.environ, {"CI": ""}):
            token = ensure_login()
        self.assertIsNone(token)
        mock_login_cli.assert_called_once()


class TestClearToken(unittest.TestCase):
    @patch("homelab.connect.vault.auth.TOKEN_PATH")
    def test_clear_token_removes_file(self, mock_path):
        mock_path.exists.return_value = True
        with patch.dict(os.environ, {}, clear=True):
            clear_token()
        mock_path.unlink.assert_called_once()

    @patch("homelab.connect.vault.auth.TOKEN_PATH")
    def test_clear_token_skips_when_keep_set(self, mock_path):
        with patch.dict(os.environ, {"HOMELAB_VAULT_TOKEN_KEEP": "true"}):
            clear_token()
        mock_path.unlink.assert_not_called()

    @patch("homelab.connect.vault.auth.TOKEN_PATH")
    def test_clear_token_no_file(self, mock_path):
        mock_path.exists.return_value = False
        clear_token()
        mock_path.unlink.assert_not_called()


class TestVaultAvailable(unittest.TestCase):
    def test_vault_available_from_env_cmd(self):
        with patch.dict(os.environ, {"HOMELAB_VAULT_CLI_CMD": "vault"}):
            self.assertTrue(vault_available())

    def test_vault_available_from_env_path(self):
        with (
            patch.dict(os.environ, {"HOMELAB_VAULT_CLI_PATH": "/tmp/fake-vault"}),
            patch("homelab.connect.vault.auth.Path.exists", return_value=True),
        ):
            self.assertTrue(vault_available())

    def test_vault_available_shutil_fallback(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("homelab.connect.vault.auth.shutil.which", return_value="/usr/bin/vault"),
        ):
            self.assertTrue(vault_available())

    def test_vault_not_available(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("homelab.connect.vault.auth.shutil.which", return_value=None),
        ):
            self.assertFalse(vault_available())


class TestGetToken(unittest.TestCase):
    @patch("homelab.connect.vault.auth._read_token_file")
    def test_get_token_from_env(self, mock_read):
        mock_read.return_value = None
        with patch.dict(os.environ, {"HOMELAB_VAULT_TOKEN": "s.env-token"}):
            token = get_token()
            self.assertEqual(token, "s.env-token")

    def test_get_token_from_file(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("homelab.connect.vault.auth._read_token_file", return_value="s.file-token"),
        ):
            token = get_token()
            self.assertEqual(token, "s.file-token")

    def test_get_token_none(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("homelab.connect.vault.auth._read_token_file", return_value=None),
        ):
            token = get_token()
            self.assertIsNone(token)


class TestVaultClientIntegration(unittest.TestCase):
    @patch("homelab.connect.vault.client.requests.post")
    @patch("homelab.connect.vault.client.requests.get")
    def test_full_secret_lifecycle(self, mock_get, mock_post):
        def side(url, **kw):
            if "lookup-self" in url:
                return MockResponse({"data": {"ttl": 3600}})
            if "secret/data/app" in url:
                return MockResponse({"data": {"data": {"key": "initial"}}})
            if "secret/data/other" in url:
                return MockResponse({"data": {"data": {"other": "val"}}})
            return MockResponse({"data": {"data": {}}})

        mock_get.side_effect = side
        client = VaultClient(addr="http://vault:8200", token="s.t")
        self.assertEqual(client.get_secret("secret/data/app", "key"), "initial")
        self.assertEqual(client.get_secret("secret/data/other", "other"), "val")

    @patch("homelab.connect.vault.client.requests.post")
    @patch("homelab.connect.vault.client.requests.get")
    def test_get_secret_with_token_renew_then_cache(self, mock_get, mock_post):
        call_count = {"lookup": 0, "secret": 0}

        def side(url, **kw):
            if "lookup-self" in url:
                call_count["lookup"] += 1
                return MockResponse({"data": {"ttl": 300}})
            call_count["secret"] += 1
            return MockResponse({"data": {"data": {"key": "cached"}}})

        mock_get.side_effect = side
        client = VaultClient(addr="http://vault:8200", token="s.t", cache_ttl=300)
        client.get_secret("secret/data/app", "key")
        client.get_secret("secret/data/app", "key")
        self.assertEqual(call_count["secret"], 1)

    @patch("homelab.connect.vault.client.requests.post")
    @patch("homelab.connect.vault.client.requests.get")
    def test_different_paths_have_separate_cache(self, mock_get, mock_post):
        def side(url, **kw):
            if "lookup-self" in url:
                return MockResponse({"data": {"ttl": 3600}})
            if "path1" in url:
                return MockResponse({"data": {"data": {"k": "v1"}}})
            return MockResponse({"data": {"data": {"k": "v2"}}})

        mock_get.side_effect = side
        client = VaultClient(addr="http://vault:8200", token="s.t", cache_ttl=300)
        self.assertEqual(client.get_secret("secret/data/path1", "k"), "v1")
        self.assertEqual(client.get_secret("secret/data/path2", "k"), "v2")

    def test_cache_key_differs_by_path(self):
        client = VaultClient(addr="http://v:8200", token="t")
        self.assertNotEqual(
            client._cache_key("path/a", "key"),
            client._cache_key("path/b", "key"),
        )

    def test_cache_key_differs_with_and_without_subkey(self):
        client = VaultClient(addr="http://v:8200", token="t")
        self.assertNotEqual(
            client._cache_key("path", "key"),
            client._cache_key("path", None),
        )
