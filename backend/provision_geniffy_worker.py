"""Standalone provisioning process. Configuration comes only from its environment."""
import argparse
import json
import os
import sys
from contextlib import ExitStack
from datetime import timedelta
from time import sleep
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.aws_secrets import AWSProjectSecrets
from backend.app.database import create_database_engine, initialize_database
from backend.app.encrypted_secrets import EncryptedProjectSecrets
from backend.app.geniffy import safe_request_id
from backend.app.geniffy_provisioning import GeniffyProvisioning
from backend.app.models import ProvisioningJob, utc_now
from backend.app.provisioning_worker import ArchivedProjectRejected, ProvisioningWorker, preflight_job
from backend.app.provisioning_queue import next_job
from backend.app.staging_provisioning import ActivationRejected, AutomaticApproval, StagingApproval
from backend.app.vault_secrets import VaultProjectSecrets


def report(engine, job_id=None):
    with Session(engine) as db:
        if job_id is not None:
            job = db.get(ProvisioningJob, job_id)
            if job is None:
                return {"found": False}
            return {
                "id": job.id, "project_id": job.project_id, "space": job.target_space, "state": job.status,
                "phase": job.phase, "attempt_number": job.attempt_number, "attempt_id": job.attempt_id,
                "provider_key_name": job.provider_key_name, "error_code": job.last_error_code,
                "request_id": safe_request_id(job.provider_request_id), "revoked_key_id": job.revoked_key_id,
            }
        counts = db.execute(select(ProvisioningJob.status, func.count()).group_by(ProvisioningJob.status))
        expired = db.scalar(select(func.count()).select_from(ProvisioningJob).where(
            ProvisioningJob.lease_until <= utc_now(),
        ))
        return {"queue": dict(counts.all()), "expired_leases": expired}


def project_secrets(env, mode, engine=None):
    store = env.get("MEMORA_SECRET_STORE", "vault")
    if store == "aws":
        secrets = AWSProjectSecrets(environment=mode, region=env.get("AWS_REGION", ""),
                                    prefix=env.get("MEMORA_AWS_SECRET_PREFIX", ""),
                                    kms_key_arn=env.get("MEMORA_AWS_KMS_KEY_ARN", ""))
        return secrets, secrets.check_new_reference
    if store == "vault":
        return VaultProjectSecrets(env.get("MEMORA_VAULT_ADDR", ""), env.get("MEMORA_VAULT_MOUNT", ""), mode,
                                   SecretStr(env.get("MEMORA_VAULT_WORKER_TOKEN", ""))), None
    if store == "postgres-encrypted" and engine is not None:
        secrets = EncryptedProjectSecrets(engine, SecretStr(env.get("MEMORA_PROJECT_STORE_KEY", "")), writable=True)
        return secrets, secrets.check_new_reference
    raise ValueError("Select a supported worker secret store.")


def main(argv=None, env=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="Read job state locally without connecting to a provider or secret store.").add_argument("--job", type=UUID)
    run = commands.add_parser("run", help="Claim and process queued jobs.")
    run.add_argument("--activate", action="store_true", help="Explicitly authorize this process to make provider calls.")
    run.add_argument("--once", action="store_true", help="Process at most one job step and exit.")
    run.add_argument("--job", type=UUID, help="Required. Process only the explicitly approved job.")
    queue = commands.add_parser("run-queue", help="Process jobs in an explicitly marked automatic-provisioning database.")
    queue.add_argument("--activate", action="store_true")
    queue.add_argument("--once", action="store_true")
    args = parser.parse_args(argv)
    env = os.environ if env is None else env
    job = getattr(args, "job", None)
    job_id = str(job) if job else None
    automatic = args.command == "run-queue"
    if args.command != "status" and not args.activate:
        parser.error("Worker activation requires --activate")
    if args.command == "run" and job_id is None:
        parser.error("run requires --job")
    mode = env.get("MEMORA_PROVISIONING_ENV")
    url = env.get("DATABASE_URL", "")
    if env.get("MEMORA_PROFILE") != "service" or mode not in {"staging", "production"} or not url:
        parser.error("Set the service profile, provisioning environment, and an explicit database URL.")
    if args.command == "run" and mode != "staging":
        parser.error("Live provisioning activation is restricted to staging.")
    if automatic and mode != "production":
        parser.error("Automatic dispatch requires the production provisioning profile.")
    try:
        approval = StagingApproval.load(env, job_id, url) if args.command == "run" else None
        if automatic:
            approval = AutomaticApproval.load(env, url)
        with ExitStack() as close:
            engine = create_database_engine(url)
            close.callback(engine.dispose)
            if engine.dialect.name != "postgresql":
                parser.error("The standalone worker requires a migrated PostgreSQL database.")
            if approval is not None:
                approval.verify_database(engine)
            initialize_database(engine, require_revision=approval is not None)
            if args.command == "status":
                result = report(engine, job_id)
                print(json.dumps(result))
                return 1 if result.get("found") is False else 0
            if not automatic:
                preflight_job(engine, approval)
            if env.get("MEMORA_SECRET_STORE") == "postgres-encrypted":
                secrets, check_secret_destination = project_secrets(env, mode, engine)
            else:
                secrets, check_secret_destination = project_secrets(env, mode)
            close.callback(secrets.close)
            operator = SecretStr(env.get("MEMORA_GENIFFY_OPERATOR_KEY", ""))
            provider = GeniffyProvisioning(operator, automatic=True) if automatic else GeniffyProvisioning(operator)
            close.callback(provider.close)
            worker = ProvisioningWorker(engine, provider, secrets, default_key_lifetime=timedelta(days=30),
                                        approval=approval, check_secret_destination=check_secret_destination,
                                        secret_backend=env.get("MEMORA_SECRET_STORE", "vault"))
            if automatic:
                while True:
                    selected = next_job(engine, approval)
                    try:
                        processed = selected is not None and worker.run_once(job_id=selected)
                    except ArchivedProjectRejected:
                        processed = False
                    if args.once:
                        return 0
                    if not processed:
                        sleep(5)
            if args.once:
                worker.run_once(job_id=job_id)
                return 0
            while True:
                if not worker.run_once(job_id=job_id):
                    sleep(2)
    except KeyboardInterrupt:
        return 0
    except ActivationRejected as error:
        print(str(error), file=sys.stderr)
        return 1
    except Exception:
        print("Provisioning worker stopped. Check its configuration and the job status.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
