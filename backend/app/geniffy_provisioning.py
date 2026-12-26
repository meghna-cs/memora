"""Geniffy provisioning transport. Only the standalone worker constructs it."""
import re
from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID

import httpx
from pydantic import SecretStr

from .geniffy import ORIGIN, safe_request_id
from .project_provisioning import IssuedKey, KeyMetadata, ProviderFailure

KEY = re.compile(r"gnf_live_[A-Za-z0-9_-]{1,240}")
TARGET = re.compile(r"memora-wp-[0-9a-f]{32}")
ACCOUNT_PROBE = re.compile(r"memora-(?:wp|control)-[0-9a-f]{32}")
KEY_NAME = re.compile(r"memora-[0-9a-f-]{36}-[0-9a-f-]{36}")
SOURCE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:?\d{2})")
BEFORE_SEND = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
TIMEOUT = httpx.Timeout(12, connect=4, write=8, pool=4)


def json_object(response):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("Duplicate JSON fields.")
        return obj

    if response.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise ValueError("Expected JSON.")
    data = response.json(object_pairs_hook=unique)
    if type(data) is not dict:
        raise ValueError("Expected a JSON object.")
    return data


def expiry(value):
    if value is None:
        return None
    if isinstance(value, str):
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            end = date.fromisoformat(value) + timedelta(days=1)
            return datetime.combine(end, time.min, timezone.utc)
        if TIMESTAMP.fullmatch(value):
            return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    raise ValueError("Unrecognized expiry.")


def valid_id(value):
    return type(value) is int and 0 < value <= 2**63 - 1


class GeniffyProvisioning:
    def __init__(self, operator_key: SecretStr, *, transport=None):
        if not KEY.fullmatch(operator_key.get_secret_value()):
            raise ValueError("A valid worker Geniffy credential is required.")
        self._operator = operator_key
        self._client = httpx.Client(base_url=ORIGIN, timeout=TIMEOUT, follow_redirects=False,
                                    trust_env=False, transport=transport)

    def close(self):
        self._client.close()

    def _request(self, method, path, space, *, status, secret=None, body=None, params=None):
        key = (secret if secret is not None else self._operator).get_secret_value()
        scope_ok = (TARGET.fullmatch(space) if isinstance(space, str) else space is None and
                    method == "GET" and path == "/v1/me")
        if method == "GET" and path == "/v1/keys" and isinstance(space, str):
            scope_ok = ACCOUNT_PROBE.fullmatch(space)
        if not scope_ok or not KEY.fullmatch(key):
            raise ProviderFailure(issuance_rejected=True)
        issuance = method == "POST" and path == "/v1/keys"
        try:
            headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
            if space is not None:
                headers["X-Geniffy-Space"] = space
            response = self._client.request(method, path, json=body, params=params, headers=headers)
        except httpx.RequestError as error:
            before_send = isinstance(error, BEFORE_SEND)
            raise ProviderFailure(retryable=method == "GET" or path == "/v1/memories" or before_send,
                                  issuance_rejected=issuance and before_send) from None
        trace = safe_request_id(response.headers.get("X-Request-ID"))
        if response.status_code != status:
            # For issuance only an explicit auth refusal or a pre-send failure
            # is treated as a confirmed rejection. Ignore raw error messages.
            rejected = issuance and response.status_code in {401, 403}
            retryable = (method == "GET" or path == "/v1/memories") and (
                response.status_code in {408, 429} or response.status_code >= 500)
            raise ProviderFailure(retryable=retryable, issuance_rejected=rejected, request_id=trace)
        try:
            return json_object(response), trace
        except (ValueError, UnicodeError):
            raise ProviderFailure(request_id=trace) from None

    @staticmethod
    def _metadata(data, space):
        if (type(data) is not dict or data.get("space") != space or not valid_id(data.get("id"))
                or not isinstance(data.get("name"), str) or not 1 <= len(data["name"]) <= 100):
            raise ValueError("Invalid key metadata.")
        return KeyMetadata(data["id"], space, data["name"], expiry(data.get("expires_at")))

    def verify_account(self, probe_space):
        """Verify current account-level access, independently of the credential pin."""
        if not isinstance(probe_space, str) or not ACCOUNT_PROBE.fullmatch(probe_space):
            raise ProviderFailure()
        identity, trace = self._request("GET", "/v1/me", None, status=200)
        if not identity or ("limited" in identity and identity["limited"] is not False):
            raise ProviderFailure(request_id=trace)
        self.list_keys(probe_space)

    def verify_local_account(self):
        """Check the operator-selected key without requiring a preexisting space."""
        identity, trace = self._request("GET", "/v1/me", None, status=200)
        if identity.get("limited") is not False:
            raise ProviderFailure(request_id=trace)

    @staticmethod
    def _inventory(data, field, maximum, trace):
        items = data.get(field)
        total = data.get("total")
        if (type(items) is not list or type(total) is not int or total != len(items)
                or total > maximum or data.get("next") is not None):
            raise ProviderFailure(request_id=trace)
        return items

    @staticmethod
    def _marker(source, space, external_id, trace, source_id=None):
        if (type(source) is not dict or not isinstance(source.get("id"), str)
                or not SOURCE_ID.fullmatch(source["id"]) or (source_id is not None and source["id"] != source_id)
                or source.get("space", space) != space or source.get("external_id") != external_id
                or source.get("title") != "MEMORA space initialization"
                or source.get("labels") != {"memora_app": "provisioning"}):
            raise ProviderFailure(request_id=trace)

    def materialize_space(self, space, *, external_id):
        if (not TARGET.fullmatch(space)
                or external_id != f"memora-bootstrap-{UUID(hex=space.removeprefix('memora-wp-'))}"):
            raise ProviderFailure()
        body = {
            "title": "MEMORA space initialization", "text": "MEMORA initialized this project memory space.",
            "external_id": external_id, "labels": {"memora_app": "provisioning"}, "space": space,
        }
        identity, trace = self._request("GET", "/v1/timezone", space, status=200, params={"space": space})
        if identity.get("space") != space or self.list_keys(space):
            raise ProviderFailure(request_id=trace)
        files, trace = self._request("GET", "/v1/files", space, status=200, params={"prefix": "/", "limit": 1})
        self._inventory(files, "files", 0, trace)
        data, trace = self._request("GET", "/v1/sources", space, status=200, params={"limit": 2})
        existing = self._inventory(data, "sources", 1, trace)
        if existing:
            self._marker(existing[0], space, external_id, trace)
            return trace
        data, trace = self._request("POST", "/v1/memories", space, status=201, body=body)
        source = data.get("source")
        if type(source) is not dict or not isinstance(source.get("id"), str) or not SOURCE_ID.fullmatch(source["id"]):
            raise ProviderFailure(request_id=trace)
        self._read_marker(space, external_id, source_id=source["id"])
        return trace

    def _read_marker(self, space, external_id, *, secret=None, source_id=None):
        data, trace = self._request("GET", "/v1/sources", space, status=200, secret=secret,
                                    params={"external_id": external_id, "limit": 2})
        items = self._inventory(data, "sources", 1, trace)
        if len(items) != 1:
            raise ProviderFailure(retryable=True, request_id=trace)
        self._marker(items[0], space, external_id, trace, source_id=source_id)

    def issue_key(self, space, *, name, expires_at):
        if (not KEY_NAME.fullmatch(name) or not TARGET.fullmatch(space)
                or not name.startswith(f"memora-{UUID(hex=space.removeprefix('memora-wp-'))}-")):
            raise ProviderFailure(issuance_rejected=True)
        body = {"name": name, "space": space}
        if expires_at is not None:
            if expires_at.utcoffset() is None:
                raise ProviderFailure(issuance_rejected=True)
            body["expires_at"] = expires_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        data, trace = self._request("POST", "/v1/keys", space, status=201, body=body)
        try:
            key = data.get("key")
            meta = self._metadata(data, space)
            if (meta.name != name or not isinstance(key, str) or not KEY.fullmatch(key)
                    or key == self._operator.get_secret_value()):
                raise ValueError("Invalid issued key.")
            return IssuedKey(meta, SecretStr(key), trace)
        except (ValueError, OverflowError):
            raise ProviderFailure(request_id=trace) from None

    def list_keys(self, space):
        data, trace = self._request("GET", "/v1/keys", space, status=200)
        try:
            if type(data.get("keys")) is not list or data.get("next") is not None:
                raise ValueError("Expected a complete key listing.")
            keys = [self._metadata(item, space) for item in data["keys"]]
            if len({key.id for key in keys}) != len(keys):
                raise ValueError("Key identifiers were duplicated.")
            return keys
        except (ValueError, OverflowError):
            raise ProviderFailure(request_id=trace) from None

    def _restricted(self, secret):
        if not isinstance(secret, SecretStr) or secret.get_secret_value() == self._operator.get_secret_value():
            raise ProviderFailure()
        return secret

    def verify_scope(self, space, secret):
        data, trace = self._request("GET", "/v1/me", space, status=200, secret=self._restricted(secret))
        # A successful identity response must still be followed by a scoped
        # memory read, which verifies access to the exact requested space.
        if data.get("limited") is not True or data.get("space", space) != space:
            raise ProviderFailure(request_id=trace)
        return True

    def check_health(self, space, secret):
        if not TARGET.fullmatch(space):
            raise ProviderFailure()
        external_id = f"memora-bootstrap-{UUID(hex=space.removeprefix('memora-wp-'))}"
        self._read_marker(space, external_id, secret=self._restricted(secret))
        return True

    def revoke_key(self, space, key_id):
        if not valid_id(key_id):
            raise ProviderFailure()
        data, trace = self._request("DELETE", f"/v1/keys/{key_id}", space, status=200)
        if not valid_id(data.get("id")) or data["id"] != key_id or data.get("space") != space or data.get("revoked") is not True:
            raise ProviderFailure(request_id=trace)
        return trace
