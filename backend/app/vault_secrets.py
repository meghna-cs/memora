"""Vault KV v2 storage for immutable project credential references."""
import re
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr

from .geniffy_provisioning import KEY, TIMEOUT, json_object
from .provider_secrets import SecretStoreError


class VaultProjectSecrets:
    def __init__(self, address: str, mount: str, environment: str, token: SecretStr, *, transport=None):
        try:
            url = urlsplit(address)
            valid_address = (url.scheme == "https" and url.hostname and url.port != 0 and url.username is None
                             and url.path in {"", "/"} and not url.query and not url.fragment)
        except ValueError:
            valid_address = False
        if (not valid_address or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", mount)
                or environment not in {"staging", "production"}
                or not re.fullmatch(r"[A-Za-z0-9_.-]{1,4096}", token.get_secret_value())):
            raise ValueError("Vault requires an HTTPS origin, a KV mount, an environment, and a scoped token.")
        self._mount = mount
        self._environment = environment
        self._client = httpx.Client(base_url=address, headers={"X-Vault-Token": token.get_secret_value()},
                                    timeout=TIMEOUT, trust_env=False, follow_redirects=False, transport=transport)

    def close(self):
        self._client.close()

    def _request(self, method, kind, reference, **kwargs):
        if not re.fullmatch(r"project-key/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", reference):
            raise SecretStoreError()
        path = f"/v1/{self._mount}/{kind}/memora/{self._environment}/{reference}"
        try:
            response = self._client.request(method, path, **kwargs)
        except httpx.RequestError:
            raise SecretStoreError(retryable=True) from None
        if method in {"GET", "DELETE"} and response.status_code == 404:
            return None
        if method == "DELETE" and response.status_code == 204:
            return None
        if method == "DELETE" or response.status_code != 200:
            raise SecretStoreError(retryable=response.status_code in {408, 429} or response.status_code >= 500)
        try:
            data = json_object(response).get("data")
            if type(data) is not dict:
                raise ValueError("Missing secret-store data.")
            return data
        except ValueError:
            raise SecretStoreError() from None

    def put(self, reference, secret):
        value = secret.get_secret_value()
        if not KEY.fullmatch(value):
            raise SecretStoreError()
        result = self._request("POST", "data", reference, json={"options": {"cas": 0}, "data": {"credential": value}})
        if type(result.get("version")) is not int or result["version"] != 1:
            raise SecretStoreError()

    def get(self, reference):
        result = self._request("GET", "data", reference, params={"version": 1})
        if result is None:
            return None
        data, metadata = result.get("data"), result.get("metadata")
        if (type(data) is not dict or type(metadata) is not dict or type(metadata.get("version")) is not int
                or metadata["version"] != 1 or metadata.get("destroyed") is not False
                or metadata.get("deletion_time") != ""):
            raise SecretStoreError()
        value = data.get("credential")
        if not isinstance(value, str) or not KEY.fullmatch(value):
            raise SecretStoreError()
        return SecretStr(value)

    def delete(self, reference):
        self._request("DELETE", "metadata", reference)
