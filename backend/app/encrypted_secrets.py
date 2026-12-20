"""Immutable project credentials encrypted before they reach PostgreSQL."""

from base64 import b64decode
from binascii import Error as Base64Error
from hmac import compare_digest
import re
from secrets import token_bytes

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import SecretStr
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from .config import GENIFFY_KEY_PATTERN
from .models import ProjectSecret
from .provider_secrets import SecretStoreError


class EncryptedProjectSecrets:
    reference_prefix = "pg-key/"

    def __init__(self, engine, key: SecretStr, *, writable=False):
        try:
            encoded = key.get_secret_value()
            if not re.fullmatch(r"[A-Za-z0-9_-]{43}=?", encoded):
                raise ValueError
            decoded = b64decode(encoded.rstrip("=") + "=", altchars=b"-_", validate=True)
            if len(decoded) != 32:
                raise ValueError
        except (Base64Error, ValueError):
            raise ValueError("Configure a private base64url-encoded 32-byte project-store key.") from None
        self.engine = engine
        self.cipher = AESGCM(decoded)
        self.writable = writable

    def close(self):
        pass  # The application owns the shared database engine.

    @staticmethod
    def _context(reference):
        if not re.fullmatch(r"pg-key/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", reference):
            raise SecretStoreError()
        return f"memora:project-secret:v1:{reference}".encode()

    def check_new_reference(self, reference):
        if not self.writable or self.get(reference) is not None:
            raise SecretStoreError()

    def put(self, reference, secret):
        try:
            with Session(self.engine) as db, db.begin():
                self.put_in_transaction(db, reference, secret)
        except IntegrityError:
            existing = self.get(reference)
            if existing is None or not compare_digest(existing.get_secret_value(), secret.get_secret_value()):
                raise SecretStoreError() from None
        except SQLAlchemyError:
            raise SecretStoreError(retryable=True) from None

    def put_in_transaction(self, db, reference, secret):
        context = self._context(reference)
        value = secret.get_secret_value()
        if not self.writable or not re.fullmatch(GENIFFY_KEY_PATTERN, value):
            raise SecretStoreError()
        row = db.get(ProjectSecret, reference)
        if row is not None:
            if not compare_digest(self._decrypt(row.ciphertext, context), value):
                raise SecretStoreError()
            return
        nonce = token_bytes(12)
        db.add(ProjectSecret(reference=reference, ciphertext=nonce + self.cipher.encrypt(nonce, value.encode(), context)))

    def get(self, reference):
        context = self._context(reference)
        try:
            with Session(self.engine) as db:
                row = db.get(ProjectSecret, reference)
                if row is None:
                    return None
                data = row.ciphertext
        except SQLAlchemyError:
            raise SecretStoreError(retryable=True) from None
        return SecretStr(self._decrypt(data, context))

    def _decrypt(self, data, context):
        try:
            value = self.cipher.decrypt(data[:12], data[12:], context).decode()
        except (InvalidTag, UnicodeError, ValueError):
            raise SecretStoreError() from None
        if not re.fullmatch(GENIFFY_KEY_PATTERN, value):
            raise SecretStoreError()
        return value

    def delete(self, reference):
        try:
            with Session(self.engine) as db, db.begin():
                self.delete_in_transaction(db, reference)
        except SQLAlchemyError:
            raise SecretStoreError(retryable=True) from None

    def delete_in_transaction(self, db, reference):
        self._context(reference)
        if not self.writable:
            raise SecretStoreError()
        db.execute(delete(ProjectSecret).where(ProjectSecret.reference == reference))
