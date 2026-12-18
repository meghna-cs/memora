from threading import Lock
from typing import Protocol

from pydantic import SecretStr


class SecretStore(Protocol):
    """Store a secret under an opaque reference. Delete must be idempotent."""

    def put(self, reference: str, secret: SecretStr) -> None: ...
    def get(self, reference: str) -> SecretStr | None: ...
    def delete(self, reference: str) -> None: ...


class SecretStoreError(Exception):
    def __init__(self, *, retryable=False):
        super().__init__("The provider secret store operation failed.")
        self.retryable = retryable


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
