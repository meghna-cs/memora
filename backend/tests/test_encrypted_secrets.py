from base64 import urlsafe_b64encode
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy.orm import Session

from backend.app.database import create_database_engine
from backend.app.encrypted_secrets import EncryptedProjectSecrets
from backend.app.models import Base, ProjectSecret
from backend.app.provider_secrets import SecretStoreError


def test_encrypted_credentials_are_bound_to_reference_and_immutable():
    engine = create_database_engine("sqlite://")
    Base.metadata.create_all(engine)
    key = SecretStr(urlsafe_b64encode(b"a" * 32).decode())
    writer = EncryptedProjectSecrets(engine, key, writable=True)
    reference, other = [f"pg-key/{uuid4()}" for _ in range(2)]
    credential = SecretStr("gnf_live_encrypted_test")
    try:
        writer.check_new_reference(reference)
        writer.put(reference, credential)
        writer.put(reference, credential)
        reader = EncryptedProjectSecrets(engine, key)
        assert reader.get(reference) == credential
        with pytest.raises(SecretStoreError):
            writer.put(reference, SecretStr("gnf_live_different"))
        with pytest.raises(SecretStoreError):
            reader.delete(reference)
        wrong_key = SecretStr(urlsafe_b64encode(b"b" * 32).decode())
        with pytest.raises(SecretStoreError):
            EncryptedProjectSecrets(engine, wrong_key).get(reference)
        with Session(engine) as db, db.begin():
            stored = db.get(ProjectSecret, reference)
            assert credential.get_secret_value().encode() not in stored.ciphertext
            db.add(ProjectSecret(reference=other, ciphertext=stored.ciphertext))
        with pytest.raises(SecretStoreError):
            reader.get(other)
        writer.delete(reference)
        writer.delete(reference)
        assert reader.get(reference) is None
    finally:
        engine.dispose()
