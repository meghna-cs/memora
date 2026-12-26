"""Standalone provisioning process. Configuration comes only from its environment."""
import argparse
from hashlib import sha256
from hmac import compare_digest
import json
import os
import re
import signal
import sys
from contextlib import ExitStack
from datetime import timedelta
from threading import current_thread, main_thread
from time import monotonic, sleep
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.aws_secrets import AWSProjectSecrets
from backend.app.database import create_database_engine, initialize_database
from backend.app.encrypted_secrets import EncryptedProjectSecrets
from backend.app.geniffy import safe_request_id
from backend.app.geniffy_provisioning import ACCOUNT_PROBE, KEY, GeniffyProvisioning
from backend.app.models import ProvisioningJob, utc_now
from backend.app.provisioning_worker import ArchivedProjectRejected, ProvisioningWorker, preflight_job
from backend.app.provisioning_queue import next_job
from backend.app.project_provisioning import ProviderFailure
from backend.app.staging_provisioning import ActivationRejected, AutomaticApproval, LocalQueueApproval, StagingApproval
from backend.app.vault_secrets import VaultProjectSecrets


class WorkerShutdown:
    def __init__(self):
        self.requested = False

    def request(self, _signum, _frame):
        # Do not raise or perform I/O in the signal handler. Finish the current phase.
        self.requested = True

    def wait(self, seconds):
        end = monotonic() + seconds
        while not self.requested:
            remaining = end - monotonic()
            if remaining <= 0:
                return
            sleep(min(remaining, 0.25))

    def stopping(self):
        return self.requested

    def report(self):
        if self.requested:
            print("Provisioning worker stopped dispatching after reaching a safe phase boundary.", file=sys.stderr)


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


def master_configuration(env, *, local_queue=False):
    if "MEMORA_GENIFFY_OPERATOR_KEY" in env:
        raise ActivationRejected("Remove the legacy Geniffy operator setting before worker activation.")
    key = env.get("GENIFFY_MASTER_API_KEY", "")
    fingerprint = env.get("MEMORA_GENIFFY_MASTER_KEY_SHA256", "")
    probe_space = env.get("MEMORA_GENIFFY_ACCOUNT_PROBE_SPACE", "")
    if local_queue and KEY.fullmatch(key) and not fingerprint and not probe_space:
        return SecretStr(key), None
    if not KEY.fullmatch(key) or not re.fullmatch(r"[0-9a-fA-F]{64}", fingerprint):
        raise ActivationRejected("Worker activation requires a valid Geniffy master key and an approved fingerprint.")
    if not compare_digest(sha256(key.encode()).hexdigest(), fingerprint.lower()):
        raise ActivationRejected("The Geniffy master key does not match its approved fingerprint.")
    if not ACCOUNT_PROBE.fullmatch(probe_space):
        raise ActivationRejected("Worker activation requires an approved Geniffy account probe space.")
    return SecretStr(key), probe_space


def main(argv=None, env=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="Read job state locally without connecting to a provider or secret store.").add_argument("--job", type=UUID)
    commands.add_parser("remote-status", help="Verify the approved remote database and read queue status only.")
    run = commands.add_parser("run", help="Claim and process queued jobs.")
    run.add_argument("--activate", action="store_true", help="Explicitly authorize this process to make provider calls.")
    run.add_argument("--once", action="store_true", help="Process at most one job step and exit.")
    run.add_argument("--job", type=UUID, help="Required. Process only the explicitly approved job.")
    queue = commands.add_parser("run-queue", help="Process jobs in an explicitly marked automatic-provisioning database.")
    queue.add_argument("--activate", action="store_true")
    queue.add_argument("--once", action="store_true")
    local = commands.add_parser("run-local-queue", help="Process already queued projects in disposable local Docker.")
    local.add_argument("--activate", action="store_true")
    local.add_argument("--once", action="store_true")
    args = parser.parse_args(argv)
    env = os.environ if env is None else env
    job = getattr(args, "job", None)
    job_id = str(job) if job else None
    local_queue = args.command == "run-local-queue"
    automatic = args.command in {"run-queue", "run-local-queue"}
    approved_queue = automatic or args.command == "remote-status"
    status = args.command in {"status", "remote-status"}
    if not status and not args.activate:
        parser.error("Worker activation requires --activate")
    if args.command == "run" and job_id is None:
        parser.error("run requires --job")
    mode = env.get("MEMORA_PROVISIONING_ENV")
    url = env.get("DATABASE_URL", "")
    if env.get("MEMORA_PROFILE") != "service" or mode not in {"staging", "production"} or not url:
        parser.error("Set the service profile, provisioning environment, and an explicit database URL.")
    if args.command == "run" and mode != "staging":
        parser.error("Live provisioning activation is restricted to staging.")
    if approved_queue and mode != ("staging" if local_queue else "production"):
        parser.error("The queue command does not match the provisioning environment.")
    try:
        approval = StagingApproval.load(env, job_id, url) if args.command == "run" else None
        if approved_queue:
            approval = (LocalQueueApproval if local_queue else AutomaticApproval).load(env, url)
        with ExitStack() as close:
            shutdown = WorkerShutdown()
            if not status and current_thread() is main_thread():
                for sig in (signal.SIGTERM, signal.SIGINT):
                    previous = signal.signal(sig, shutdown.request)
                    close.callback(signal.signal, sig, previous)
                close.callback(shutdown.report)
            engine = create_database_engine(url)
            close.callback(engine.dispose)
            if engine.dialect.name != "postgresql":
                parser.error("The standalone worker requires a migrated PostgreSQL database.")
            if approval is not None:
                approval.verify_database(engine)
            initialize_database(engine, require_revision=approval is not None)
            if status:
                result = report(engine, job_id)
                print(json.dumps(result))
                return 1 if result.get("found") is False else 0
            if shutdown.requested:
                return 0
            if not automatic:
                preflight_job(engine, approval)
            master, probe_space = master_configuration(env, local_queue=local_queue)
            provider = GeniffyProvisioning(master)
            close.callback(provider.close)
            try:
                if probe_space is None:
                    provider.verify_local_account()
                else:
                    provider.verify_account(probe_space)
            except ProviderFailure:
                raise ActivationRejected("The Geniffy account-level permission check failed.") from None
            if shutdown.requested:
                return 0
            if env.get("MEMORA_SECRET_STORE") == "postgres-encrypted":
                secrets, check_secret_destination = project_secrets(env, mode, engine)
            else:
                secrets, check_secret_destination = project_secrets(env, mode)
            close.callback(secrets.close)
            worker = ProvisioningWorker(engine, provider, secrets, default_key_lifetime=timedelta(days=30),
                                        approval=approval, check_secret_destination=check_secret_destination,
                                        secret_backend=env.get("MEMORA_SECRET_STORE", "vault"))
            if automatic:
                while not shutdown.requested:
                    selected = next_job(engine, approval, existing_jobs_only=local_queue, should_stop=shutdown.stopping)
                    try:
                        processed = (selected is not None and not shutdown.requested
                                     and worker.run_once(job_id=selected, should_stop=shutdown.stopping))
                    except ArchivedProjectRejected:
                        processed = False
                    if args.once:
                        return 0
                    if not processed:
                        shutdown.wait(5)
                return 0
            if args.once:
                worker.run_once(job_id=job_id, should_stop=shutdown.stopping)
                return 0
            while not shutdown.requested:
                if not worker.run_once(job_id=job_id, should_stop=shutdown.stopping):
                    shutdown.wait(2)
            return 0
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
