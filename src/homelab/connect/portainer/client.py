import logging

import requests

from homelab.env import get_env

_log = logging.getLogger("homelab.connect.portainer")


class PortainerClient:
    def __init__(
        self,
        url: str | None = None,
        api_key: str | None = None,
    ):
        raw_url = url or get_env("HOMELAB_PORTAINER_URL", required=True)
        assert raw_url, "HOMELAB_PORTAINER_URL is required"
        self.url = raw_url.rstrip("/")
        self.api_key = api_key or get_env("HOMELAB_PORTAINER_API_KEY", required=True)
        assert self.api_key, "HOMELAB_PORTAINER_API_KEY is required"
        self._headers = {
            "X-API-Key": self.api_key,
            "Content-Type": "application/json",
        }

    def _request(self, method: str, path: str, **kwargs) -> requests.Response:
        kwargs.setdefault("timeout", 30)
        resp = requests.request(
            method, f"{self.url}{path}", headers=self._headers, **kwargs
        )
        resp.raise_for_status()
        return resp

    def list_stacks(self) -> list[dict]:
        resp = self._request("GET", "/api/stacks")
        return resp.json()

    def get_stack(self, stack_id: int) -> dict:
        resp = self._request("GET", f"/api/stacks/{stack_id}")
        return resp.json()

    def restart_stack(self, stack_id: int) -> bool:
        self._request("POST", f"/api/stacks/{stack_id}/restart")
        _log.info("Stack %d restarted via Portainer API", stack_id)
        return True

    def list_endpoints(self) -> list[dict]:
        resp = self._request("GET", "/api/endpoints")
        return resp.json()

    def list_containers(self, endpoint_id: int, all: bool = True) -> list[dict]:
        params = {"all": "true"} if all else {}
        resp = self._request("GET", f"/api/endpoints/{endpoint_id}/docker/containers/json", params=params)
        return resp.json()

    def list_registries(self) -> list[dict]:
        resp = self._request("GET", "/api/registries")
        return resp.json()

    def registry_exists(self, registry_url: str) -> bool:
        registries = self.list_registries()
        return any(
            (r.get("URL") or "").rstrip("/") == registry_url.rstrip("/")
            for r in registries
        )

    def add_registry(
        self,
        name: str,
        registry_url: str,
        username: str | None = None,
        password: str | None = None,
        skip_if_exists: bool = True,
    ) -> bool:
        payload: dict = {
            "Name": name,
            "Type": 3,
            "URL": registry_url,
        }
        if username and password:
            payload["Authentication"] = True
            payload["Username"] = username
            payload["Password"] = password
        else:
            payload["Authentication"] = False

        if skip_if_exists and self.registry_exists(registry_url):
            _log.info("Registry %s already exists in Portainer, skipping", registry_url)
            return False

        self._request("POST", "/api/registries", json=payload)
        _log.info("Registry %s (%s) added to Portainer", name, registry_url)
        return True

    @classmethod
    def from_env(cls) -> "PortainerClient":
        return cls(
            url=get_env("HOMELAB_PORTAINER_URL", required=True),
            api_key=get_env("HOMELAB_PORTAINER_API_KEY", required=True),
        )
