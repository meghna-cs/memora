from base64 import urlsafe_b64encode
from hashlib import sha256
from hmac import compare_digest
import os
import re
from threading import Lock
from typing import Protocol
from uuid import UUID

from pydantic import SecretStr

from .config import GENIFFY_KEY_PATTERN
from .read_cache import ReadCache


class SecretStore(Protocol):
    """Store a secret under an opaque reference. Delete must be idempotent."""

    def put(self, reference: str, secret: SecretStr) -> None: ...
    def get(self, reference: str) -> SecretStr | None: ...
    def delete(self, reference: str) -> None: ...


class SecretStoreError(Exception):
    def __init__(self, *, retryable=False):
        super().__init__("The provider secret store operation failed.")
        self.retryable = retryable


class RenderProjectSecrets:
    """Read-only process secrets, bound to the exact credential verified by the operator."""

    @staticmethod
    def variable(identifier: UUID) -> str:
        return f"MEMORA_PROJECT_KEY_{identifier.hex.upper()}"

    @staticmethod
    def reference(identifier: UUID, secret: SecretStr) -> str:
        digest = sha256(secret.get_secret_value().encode()).digest()
        return f"render-key/{identifier.hex}/{urlsafe_b64encode(digest).decode().rstrip('=')}"

    def get(self, reference: str) -> SecretStr | None:
        match = re.fullmatch(r"render-key/([0-9a-f]{32})/([A-Za-z0-9_-]{43})", reference)
        if not match:
            return None
        identifier = UUID(hex=match[1])
        value = os.environ.get(self.variable(identifier))
        if value is None:
            return None
        if not re.fullmatch(GENIFFY_KEY_PATTERN, value):
            raise SecretStoreError()
        secret = SecretStr(value)
        if not compare_digest(self.reference(identifier, secret), reference):
            raise SecretStoreError()
        return secret

    def put(self, reference: str, secret: SecretStr) -> None:
        raise SecretStoreError()

    def delete(self, reference: str) -> None:
        raise SecretStoreError()


class HostedProjectSecrets:
    """Resolve existing manually supplied keys and new worker-managed keys."""

    def __init__(self, managed, *, legacy=None):
        self.manual = RenderProjectSecrets()
        self.managed = managed
        self.legacy = legacy
        self.reads = ReadCache()

    def get(self, reference):
        if reference.startswith("render-key/"):
            return self.manual.get(reference)
        if self.legacy is not None and reference.startswith("project-key/"):
            return self.reads.get(reference, 10, lambda: self.legacy.get(reference))
        return self.reads.get(reference, 10, lambda: self.managed.get(reference))

    def close(self):
        self.managed.close()
        if self.legacy is not None:
            self.legacy.close()


class LocalMemorySecretStore:
    """Explicit local/test adapter. Secrets are lost on process exit."""

    def __init__(self, *, profile: str):
        if profile != "demo":
            raise ValueError("In-memory provider secrets are only available in the local demo profile.")
        self._secrets: dict[str, SecretStr] = {}
        self._lock = Lock()

    def put(self, reference, secret):
        with self._lock:
            self._secrets[reference] = secret

    def get(self, reference):
        with self._lock:
            return self._secrets.get(reference)

    def delete(self, reference):
        with self._lock:
            self._secrets.pop(reference, None)
