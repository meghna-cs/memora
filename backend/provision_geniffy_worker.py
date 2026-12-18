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

from backend.app.database import create_database_engine, initialize_database
from backend.app.geniffy import safe_request_id
from backend.app.geniffy_provisioning import GeniffyProvisioning
from backend.app.models import ProvisioningJob, utc_now
from backend.app.provisioning_worker import ProvisioningWorker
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


def main(argv=None, env=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="Read job state locally. No provider or Vault connection.").add_argument("--job", type=UUID)
    run = commands.add_parser("run", help="Claim and process queued jobs.")
    run.add_argument("--activate", action="store_true", help="Explicitly authorize this process to make provider calls.")
    run.add_argument("--once", action="store_true", help="Process at most one job step and exit.")
    run.add_argument("--job", type=UUID, help="Process only this job.")
    args = parser.parse_args(argv)
    env = os.environ if env is None else env
    job_id = str(args.job) if args.job else None
    if args.command == "run" and not args.activate:
        parser.error("run requires --activate")
    mode = env.get("MEMORA_PROVISIONING_ENV")
    url = env.get("DATABASE_URL", "")
    if env.get("MEMORA_PROFILE") != "service" or mode not in {"staging", "production"} or not url:
        parser.error("Set the service profile, provisioning environment, and an explicit database URL.")
    try:
        with ExitStack() as close:
            engine = create_database_engine(url)
            close.callback(engine.dispose)
            if engine.dialect.name != "postgresql":
                parser.error("The standalone worker requires a migrated PostgreSQL database.")
            initialize_database(engine)
            if args.command == "status":
                result = report(engine, job_id)
                print(json.dumps(result))
                return 1 if result.get("found") is False else 0
            provider = GeniffyProvisioning(SecretStr(env.get("MEMORA_GENIFFY_OPERATOR_KEY", "")))
            close.callback(provider.close)
            secrets = VaultProjectSecrets(env.get("MEMORA_VAULT_ADDR", ""), env.get("MEMORA_VAULT_MOUNT", ""), mode,
                                          SecretStr(env.get("MEMORA_VAULT_WORKER_TOKEN", "")))
            close.callback(secrets.close)
            worker = ProvisioningWorker(engine, provider, secrets, default_key_lifetime=timedelta(days=30))
            if args.once:
                worker.run_once(job_id=job_id)
                return 0
            while True:
                if not worker.run_once(job_id=job_id):
                    sleep(2)
    except KeyboardInterrupt:
        return 0
    except Exception:
        print("Provisioning worker stopped. Check its configuration and the job status.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
