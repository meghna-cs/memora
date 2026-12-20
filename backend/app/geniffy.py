import re
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException

from .read_cache import ReadCache


ORIGIN = "https://api.geniffy.com"
SECRET = re.compile(r"gnf_live_[A-Za-z0-9_-]+", re.IGNORECASE)
SENSITIVE = re.compile(
    r"gnf_live_[\w-]+|(?:\bbearer\s+)[\w.~/+\-=]{8,}|"
    r"\b(?:api[_-]?key|password|secret|access[_-]?token)\s*[:=]\s*[\"']?[^\s\"',;]{8,}|"
    r"\b(?:ghp_|github_pat_|sk-(?:proj-)?|AKIA)[A-Za-z0-9_-]{12,}",
    re.IGNORECASE,
)


def reject_sensitive(value):
    if SENSITIVE.search(str(value)):
        raise HTTPException(422, "Remove credentials or secrets before sending this request.")


def safe_request_id(value):
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,100}", value) and not SENSITIVE.search(value):
        return value
    return None


def redact(data):
    if isinstance(data, str):
        return SENSITIVE.sub("[redacted]", data)
    if isinstance(data, dict):
        return {redact(key): redact(value) for key, value in data.items()}
    if isinstance(data, list):
        return [redact(item) for item in data]
    return data


class Geniffy:
    def __init__(self, key: str, space: str, transport=None, *, strict_space=False, on_auth_failure=None):
        self.configured = bool(key)
        self.space = space
        self.client = httpx.Client(
            base_url=ORIGIN, transport=transport, timeout=12, follow_redirects=False, trust_env=not strict_space,
            headers={"Authorization": f"Bearer {key}", "X-Geniffy-Space": space},
        )
        self.scope_until = 0.0
        self.scope_lock = Lock()
        self.submission_lock = Lock()
        self.reads = ReadCache()
        self.strict_space = strict_space
        self.on_auth_failure = on_auth_failure

    def close(self):
        self.client.close()

    def read(self, path, *, params=None, ttl=15, authorize=None):
        if authorize is not None:
            authorize()
        query = tuple(sorted(httpx.QueryParams(params).multi_items()))
        return self.reads.get((path, query), ttl,
                              lambda: self.request("GET", path, params=params, authorize=authorize))

    def invalidate_memory(self, source_id=None, *, redact_sources=False):
        def affected(key):
            path, _ = key
            return (path in {"/v1/sources", "source-category-counts"}
                    or path == "/v1/memories" or path.startswith("/v1/memories/")
                    or redact_sources and path.startswith("/v1/sources/")
                    or source_id is not None and path in {f"/v1/sources/{source_id}", f"/v1/sources/{source_id}/text"})

        self.reads.invalidate(affected)

    def verify(self, *, refresh=False, authorize=None):
        if authorize is not None:
            authorize()
        if monotonic() < self.scope_until and not refresh:
            return
        with self.scope_lock:
            if monotonic() < self.scope_until and not refresh:
                return
            identity = self.request("GET", "/v1/me", authorize=authorize)
            if (identity.get("limited") is not True
                    or self.strict_space and identity.get("space", self.space) != self.space):
                self._clear_authorization()
                raise HTTPException(403, "MEMORA requires a key limited to its project space.")
            if self.strict_space:
                sources = self.request("GET", "/v1/sources", params={"limit": 1}, authorize=authorize)
                if not isinstance(sources.get("sources"), list):
                    raise HTTPException(502, "Geniffy did not confirm scoped source access.")
            self.scope_until = monotonic() + 60
            return identity

    def request(self, method, path, *, params=None, body=None, authorize=None):
        if self.strict_space:
            url = urlsplit(path)
            if (not re.fullmatch(r"/v1/[A-Za-z0-9_/-]+", path) or "//" in path or url.query
                    or "space" in httpx.QueryParams(params) or isinstance(body, dict) and "space" in body):
                raise HTTPException(422, "Use the workspace project's assigned provider space.")
        reject_sensitive(params)
        reject_sensitive(body)
        if not self.configured:
            raise HTTPException(503, "Configure the backend's project-scoped Geniffy key.")
        if authorize is not None:
            authorize()
        try:
            response = self.client.request(method, path, params=params, json=body)
        except httpx.RequestError:
            raise HTTPException(503, "Geniffy could not be reached.") from None
        if not response.is_success:
            messages = {
                401: "Geniffy rejected the key. Check whether it expired or was revoked.",
                403: "The Geniffy key lacks permission for this operation or space.",
                402: "The Geniffy plan allowance was reached.",
                404: "Geniffy could not find this item or endpoint.",
                429: "Geniffy rate limited the request. Retry shortly.",
            }
            status = response.status_code
            if status in {401, 403}:
                self._clear_authorization()
            code = status if status in messages else 502
            trace = response.headers.get("X-Request-ID", "")
            suffix = f" Request ID {trace}." if re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", trace) and not SECRET.search(trace) else ""
            raise HTTPException(code, messages.get(status, "Geniffy rejected the request.") + suffix)
        if not response.content:
            return {}
        try:
            payload = response.json()
        except ValueError:
            raise HTTPException(502, "Geniffy returned an unreadable response.") from None
        if not isinstance(payload, dict):
            raise HTTPException(502, "Geniffy returned an unexpected response.")
        return redact(payload)

    def _clear_authorization(self):
        self.scope_until = 0.0
        self.reads.invalidate(lambda _: True)
        if self.on_auth_failure is not None:
            self.on_auth_failure(self)
