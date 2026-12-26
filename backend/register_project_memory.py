"""Verify and register one pre-issued project key. Never issues provider keys."""

import argparse
from contextlib import closing
from datetime import timedelta
from getpass import GetPassWarning, getpass
import re
import sys
import warnings
from uuid import UUID

from fastapi import HTTPException
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, TimeoutError as SQLAlchemyTimeoutError
from sqlalchemy.orm import Session

from .app.config import GENIFFY_KEY_PATTERN
from .app.database import (
    DRIVER_HINTS, SQLSTATE_CATEGORIES, DatabaseSchemaError, create_database_engine, initialize_database,
)
from .app.geniffy import Geniffy, GeniffyVerificationError, SENSITIVE
from .app.geniffy_provisioning import expiry, valid_id
from .app.models import ACTIVE_PROVISIONING, ProjectCredential, ProvisioningJob, WorkspaceProject, as_utc, utc_now
from .app.project_provisioning import PendingGeniffyProvisioner
from .app.provider_secrets import RenderProjectSecrets


class RegistrationRejected(ValueError):
    """Operator-facing reason without connection or credential data."""


def register(engine, *, workspace_id, project_id, credential_id, key_id, cutoff, secret, transport=None):
    if not valid_id(key_id) or not re.fullmatch(GENIFFY_KEY_PATTERN, secret.get_secret_value()):
        raise RegistrationRejected("A valid project key ID and restricted credential are required.")
    now = utc_now()
    if cutoff is None or cutoff.utcoffset() is None or not now < cutoff <= now + timedelta(days=30):
        raise RegistrationRejected("Choose a UTC expiry in the next 30 days, no later than the provider expiry.")
    expected = PendingGeniffyProvisioner().reserve(project_id).space
    reference = RenderProjectSecrets.reference(credential_id, secret)
    with Session(engine) as db, db.begin():
        project = db.scalar(select(WorkspaceProject).where(
            WorkspaceProject.id == str(project_id), WorkspaceProject.workspace_id == str(workspace_id),
            WorkspaceProject.archived_at.is_(None),
        ).with_for_update())
        if project is None or project.provider_space != expected:
            raise RegistrationRejected("The selected active project and its reserved space did not match.")
        if project.provider_account_binding is not None:
            raise RegistrationRejected("This project uses managed Geniffy provisioning.")
        active = db.scalar(select(ProjectCredential).where(ProjectCredential.project_id == project.id,
                                                          ProjectCredential.status == "active"))
        existing = db.get(ProjectCredential, str(credential_id))
        if existing is not None:
            if (active is existing and existing.secret_ref == reference and existing.provider_key_id == key_id
                    and existing.requested_expiry is not None and as_utc(existing.requested_expiry) == cutoff):
                return RenderProjectSecrets.variable(credential_id)
            raise RegistrationRejected("This credential ID already exists. Use a new ID for a genuine replacement.")
        if active is not None and not active.secret_ref.startswith("render-key/"):
            raise RegistrationRejected("This project has a credential managed by another provisioning workflow.")
        if db.scalar(select(ProjectCredential.id).where(ProjectCredential.provider == "geniffy",
                       ProjectCredential.space == expected, ProjectCredential.provider_key_id == key_id)) is not None:
            raise RegistrationRejected("This Geniffy key was already registered. Use a newly issued limited key.")
        job = db.scalar(select(ProvisioningJob).where(ProvisioningJob.project_id == project.id,
                                                     text(ACTIVE_PROVISIONING)).with_for_update())
        if job is not None and (active is not None or job.target_space != expected or job.status != "queued"
                                or job.phase != "materialize" or job.attempt_number != 0
                                or job.attempt_id is not None or job.lease_token is not None
                                or job.started_at is not None):
            raise RegistrationRejected("Resolve the existing provisioning attempt before registering a manual key.")
        with closing(Geniffy(secret.get_secret_value(), expected, transport, strict_space=True)) as client:
            client.verify(refresh=True)
        if cutoff <= utc_now():
            raise RegistrationRejected("The credential expired before registration completed.")
        latest = db.scalar(select(func.max(ProjectCredential.version)).where(ProjectCredential.project_id == project.id))
        if active is not None:
            active.status = "retiring"
            db.flush()
        db.add(ProjectCredential(id=str(credential_id), project_id=project.id, provider="geniffy",
                                 space=expected, provider_key_id=key_id, version=(latest or 0) + 1,
                                 secret_ref=reference, requested_expiry=cutoff, status="active"))
        if job is not None:
            job.status, job.phase = "ready", "verify"
            job.completed_at = job.updated_at = utc_now()
    return RenderProjectSecrets.variable(credential_id)


def private_prompt(prompt):
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        return getpass(prompt)


def safe_database_name(value, url):
    if (not isinstance(value, str) or not re.fullmatch(r"[\w.-]{1,63}", value)
            or SENSITIVE.search(value)
            or any(credential and credential in value for credential in (url.username, url.password))):
        return "[redacted]"
    return value


def safe_failure_message(error):
    # Driver errors may contain connection details. Use their text only to select a fixed category.
    category = None
    if isinstance(error, DatabaseSchemaError):
        if error.category in {"schema_missing", "revision_mismatch"}:
            category = error.category
    elif isinstance(error, DBAPIError):
        state = getattr(error.orig, "sqlstate", None)
        if isinstance(state, str):
            category = SQLSTATE_CATEGORIES.get(state)
        if category in {None, "connection_failed"}:
            driver_message = str(error.orig).casefold()
            category = next((name for name, hints in DRIVER_HINTS.items()
                             if any(hint in driver_message for hint in hints)), category)
    elif isinstance(error, SQLAlchemyTimeoutError):
        category = "connection_pool_timeout"
    elif isinstance(error, ValueError) and error.args == (
        "DATABASE_URL selects a missing or unsupported database driver.",
    ):
        category = "database_driver_missing_or_unsupported"
    return f"Database diagnosis: {category.replace('_', ' ')}." if category else "No safe diagnostic detail is available."


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--activate", action="store_true", required=True)
    parser.add_argument("--database-host", required=True)
    parser.add_argument("--database-name", required=True)
    parser.add_argument("--workspace", type=UUID, required=True)
    parser.add_argument("--project", type=UUID, required=True)
    parser.add_argument("--credential-id", type=UUID, required=True)
    parser.add_argument("--key-id", type=int, required=True)
    parser.add_argument("--expires-at", required=True, help="Effective UTC cutoff, no later than the issued key's expiry.")
    args = parser.parse_args(argv)
    stage = "validate database URL and expiry"
    try:
        raw = private_prompt("Approved direct PostgreSQL connection URL: ")
        url = make_url(raw)
        if (url.drivername not in {"postgres", "postgresql", "postgresql+psycopg"}
                or url.host != args.database_host or url.database != args.database_name or not url.username
                or any(char in args.database_host for char in ",/ ")
                or url.query.get("sslmode") != "verify-full"
                or set(url.query) - {"sslmode", "sslrootcert", "channel_binding"}):
            raise RegistrationRejected("Use the approved PostgreSQL host and database with sslmode=verify-full.")
        cutoff = expiry(args.expires_at)
        stage = "create SQLAlchemy engine"
        engine = create_database_engine(raw)
        try:
            stage = "connect to database"
            with engine.connect() as connection:
                stage = "verify TLS and database identity"
                # Neon's proxy terminates client TLS before the PostgreSQL backend.
                tls = connection.connection.driver_connection.pgconn.ssl_in_use
                actual_database = connection.execute(text("SELECT current_database()")).scalar_one()
                if actual_database != args.database_name or tls is not True:
                    expected_name = safe_database_name(args.database_name, url)
                    actual_name = safe_database_name(actual_database, url)
                    tls_label = str(tls) if tls is None or isinstance(tls, bool) else "unknown"
                    raise RegistrationRejected(
                        f"The connected database name or TLS state did not match. "
                        f"Expected database={expected_name!r}; current_database()={actual_name!r}; "
                        f"libpq_client_tls={tls_label}."
                    )
            stage = "validate database schema and migration revision"
            initialize_database(engine, require_revision=True)
            stage = "read restricted Geniffy key"
            secret = SecretStr(private_prompt("New project-restricted Geniffy key: "))
            stage = "register project credential"
            variable = register(engine, workspace_id=args.workspace, project_id=args.project, credential_id=args.credential_id,
                                key_id=args.key_id, cutoff=cutoff, secret=secret)
            stage = "dispose SQLAlchemy engine"
        finally:
            engine.dispose()
    except (EOFError, KeyboardInterrupt, GetPassWarning):
        print("Registration stopped. Use a private interactive prompt.", file=sys.stderr)
        return 1
    except RegistrationRejected as error:
        print(str(error), file=sys.stderr)
        return 1
    except GeniffyVerificationError as error:
        print(error.diagnostic, file=sys.stderr)
        return 1
    except HTTPException as error:
        print(f"Geniffy did not verify the restricted credential (HTTP {error.status_code}).", file=sys.stderr)
        return 1
    except Exception as error:
        print(f"Registration failed during {stage} ({type(error).__name__}). {safe_failure_message(error)}",
              file=sys.stderr)
        return 1
    print(f"Verified credential registered. Expected Render secret name: {variable}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
