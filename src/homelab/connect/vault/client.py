import time
from typing import Any

import requests


class VaultClient:
    def __init__(
        self,
        addr: str,
        token: str | None = None,
        cache_ttl: int = 60,
        min_token_ttl: int = 30,
    ):
        self.addr = addr.rstrip("/")
        self.token = token or ""
        self.cache_ttl = cache_ttl
        self.min_token_ttl = min_token_ttl
        self._cache: dict[str, tuple[Any, float]] = {}

    @property
    def headers(self) -> dict[str, str]:
        return {"X-Vault-Token": self.token}

    def _cache_key(self, path: str, key: str | None) -> str:
        return f"{path}:{key}" if key else path

    def _is_cache_valid(self, key: str) -> bool:
        if key not in self._cache:
            return False
        _value, expiry = self._cache[key]
        return time.monotonic() < expiry

    def clear_cache(self) -> None:
        self._cache.clear()

    def invalidate_cache(self, path: str, key: str | None = None) -> None:
        cache_key = self._cache_key(path, key)
        self._cache.pop(cache_key, None)
        if key is None:
            keys_to_remove = [k for k in self._cache if k.startswith(f"{path}:")]
            for k in keys_to_remove:
                self._cache.pop(k, None)

    def _check_token_ttl(self) -> bool:
        if not self.token:
            return False
        try:
            resp = requests.get(
                f"{self.addr}/v1/auth/token/lookup-self",
                headers=self.headers,
                timeout=5,
            )
            if resp.status_code != 200:
                return False
            data = resp.json().get("data", {})
            ttl: int = data.get("ttl", 0)
            return ttl > self.min_token_ttl
        except (requests.RequestException, ValueError):
            return False

    def renew_token(self) -> bool:
        if not self.token:
            return False
        try:
            resp = requests.post(
                f"{self.addr}/v1/auth/token/renew-self",
                headers=self.headers,
                timeout=5,
            )
            if resp.status_code == 200:
                data = resp.json().get("auth", {})
                if "client_token" in data:
                    self.token = data["client_token"]
                return True
            return False
        except (requests.RequestException, ValueError):
            return False

    def _ensure_token(self) -> None:
        if not self.token:
            return
        try:
            if not self._check_token_ttl():
                self.renew_token()
        except Exception:  # noqa: BLE001, S110  # Best-Effort-Token-Refresh, darf nie werfen
            pass

    def get_secret(self, path: str, key: str | None = None) -> Any:
        self._ensure_token()
        if key is not None:
            ck = self._cache_key(path, key)
            if self._is_cache_valid(ck):
                return self._cache[ck][0]
        url = f"{self.addr}/v1/{path}"
        response = requests.get(url, headers=self.headers, timeout=10)
        response.raise_for_status()
        data = response.json().get("data", {}).get("data", {})
        if key is None:
            return data
        value = data.get(key)
        ck = self._cache_key(path, key)
        self._cache[ck] = (value, time.monotonic() + self.cache_ttl)
        return value

    def set_secret(self, path: str, key: str, value: str) -> bool:
        self._ensure_token()
        url = f"{self.addr}/v1/{path}"
        payload = {"data": {key: value}}
        response = requests.post(url, headers=self.headers, json=payload, timeout=10)
        response.raise_for_status()
        self.invalidate_cache(path, key)
        return True

    def list_keys(self, path: str) -> list[str]:
        self._ensure_token()
        url = f"{self.addr}/v1/{path}"
        response = requests.get(url, headers=self.headers, timeout=10)
        response.raise_for_status()
        return list(response.json()["data"]["data"].keys())
