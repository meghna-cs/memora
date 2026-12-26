# Provider provisioning infrastructure

The web service and standalone worker run separately. Managed Geniffy provisioning uses the existing PostgreSQL encrypted project store. The optional legacy staging adapters remain available. See the [deployment guide](deployment.md) for the hosted startup path.

Set `MEMORA_MANAGED_GENIFFY_BINDING` to an approved UUID in both the web and worker process settings to enroll new projects. Leave it unset in the web process to keep enrollment disabled. The value labels the approved provider account in MEMORA. It is neither a provider identity claim nor a credential. Configure the web process with `MEMORA_WORKSPACE_MEMORY_STORE=postgres-encrypted`. New projects and their queued jobs are committed together. The dashboard reads provisioning state from PostgreSQL, including when it refreshes a selected pending project. Migration `0010_managed_geniffy_binding` leaves existing projects unbound and prohibits updates to the binding. Legacy projects, jobs and credentials are outside managed dispatch and rotation.

## Worker and recovery

`ProvisioningWorker.run_once()` claims and executes one step. A partial unique index reserves one active job per project, including cases waiting for operator review. Claims use row locks on PostgreSQL and a short write transaction on SQLite. The lease token fences all database updates. Provider calls run outside the claim transaction. A future provider adapter must use bounded timeouts and issue each key request once per attempt.

The worker verifies routing and inspects keys, sources and the full file prefix before materializing a space. It accepts an empty inventory or the exact bootstrap marker from an earlier attempt. The scoped write uses a stable external ID and must be read back with matching source ID and metadata. The bootstrap is a real source and can appear in Geniffy or recall. It remains in the space. Before issuing a restricted key, the worker commits a unique attempt ID and provider key name and sets the resume phase to reconciliation. A restart or uncertain issuance lists keys only in that exact space. A single matching key with an unambiguous ID can be revoked. A fresh attempt requires a confirmed revocation checkpoint. Ambiguous metadata leaves the job in operator review.

Known retryable failures back off with a cap. A key issuance reported as rejected is retryable only if the adapter knows that no key was created. Temporary verification and retirement failures are bounded. Errors saved to the job come from fixed messages and a validated provider request ID. Provider bodies, raw exceptions, and credentials stay out of database records and logs.

## Credentials and rotation

Each issuance attempt gets an immutable `project-key/<attempt UUID>` reference. PostgreSQL stores that reference and credential metadata. Vault uses create-only CAS and reads version 1. AWS uses the attempt UUID as `ClientRequestToken` and reads the matching `VersionId` using the full returned ARN. It reconciles an uncertain create by checking the name, KMS key, version and original value. It never overwrites a collision. The AWS worker checks destination visibility before Geniffy key issuance. That check can detect an outage, access denial or a name collision. Write and KMS privileges still need staging verification. `LocalMemorySecretStore` remains an explicit demo/test tool.

A credential starts as a candidate. The worker requires `limited: true`, a scoped read of the exact bootstrap marker, and a provider-confirmed expiry matching the requested cutoff before a managed credential becomes active. The default lifetime is 30 days. Requested and confirmed expiration are stored independently. A date-only response is interpreted as valid through that UTC date, and a timestamp is normalized to UTC. A missing, mismatched, or expired cutoff blocks activation. Rotation verifies the replacement, switches the active version in one transaction, then revokes and removes the old credential. Revision `0007_revocation_checkpoint` preserves provider revocation confirmation across restarts.

The workspace resolver checks membership and the workspace/project pairing before reading a restricted secret. It binds the client to the saved space and active version, rejects space overrides, and evicts outdated or authorization-failed clients. Review decisions use the restricted key. If Geniffy rejects a decision with HTTP 403, MEMORA reports the decision as unavailable and leaves readable review results accessible.

## Deployment preparation

Use trusted TLS endpoints, encrypted backups, and audit logging with sensitive fields protected. Disable SDK wire logging, request/response body capture and authorization-header capture in proxies, tracing and application logs.

Use separate PostgreSQL databases, Geniffy accounts and worker identities for staging and production. Apply Alembic through the checked-out image’s head on an approved target before startup. Set `MEMORA_PROFILE=service`, `MEMORA_PROVISIONING_ENV=staging`, and an explicit PostgreSQL `DATABASE_URL` using `sslmode=verify-full` for an approved staging worker. Give the API and worker different database roles. The worker login must have no membership in the staging database owner role. For the separately approved automatic worker, see [Project Memory](project-memory.md). Set `MEMORA_LOAD_DOTENV=0` for the service API.

Configure these worker-only settings privately:

| Variable | Purpose |
| --- | --- |
| `GENIFFY_MASTER_API_KEY` | Account-level key obtained in the trusted MEMORA Geniffy account session. |
| `MEMORA_GENIFFY_MASTER_KEY_SHA256` | Independently approved SHA-256 hex fingerprint of the exact key enrolled from that account. |
| `MEMORA_GENIFFY_ACCOUNT_PROBE_SPACE` | Existing approved `memora-control-<32 lowercase hex>` or `memora-wp-<32 lowercase hex>` space in that account. |

Remove `MEMORA_GENIFFY_OPERATOR_KEY` from the worker environment when explicitly migrating configuration. The web service rejects both key names. The worker checks the fingerprint and makes read-only `GET /v1/me` and scoped `GET /v1/keys` requests before processing jobs. The fingerprint confirms the exact credential, and the reads confirm current permission. Neither independently establishes the provider account identity. Verify the account in the trusted dashboard and reapprove the pin on credential replacement. Keep `MEMORA_PROJECT_STORE_KEY` separate and preserve its existing value for encrypted project credentials.

### AWS Secrets Manager

Install the optional worker dependencies in the isolated worker environment with `python -m pip install -r backend/requirements-worker.txt`. Configure these worker settings alongside the database and staging approval variables below.

| Variable | Value |
|---|---|
| `MEMORA_SECRET_STORE` | `aws` |
| `AWS_REGION` | Region for the staging Secrets Manager resources and KMS key |
| `MEMORA_AWS_SECRET_PREFIX` | `memora/staging/project-key` |
| `MEMORA_AWS_KMS_KEY_ARN` | Full customer-managed key ARN in that region and account |

Boto3 uses the AWS credential chain. Bind an isolated workload role through the hosting platform. For web identity, configure `AWS_ROLE_ARN` and `AWS_WEB_IDENTITY_TOKEN_FILE` and restrict the IAM trust to the worker's expected issuer, subject and audience. Keep static AWS access keys out of the deployment. Confirm the eventual worker host can supply a supported renewable workload identity before choosing it. [Boto3 credential providers](https://docs.aws.amazon.com/boto3/latest/guide/credentials.html)

Give the staging worker these IAM permissions. The template uses the standard AWS partition. Substitute the staging region, account and full KMS ARN. Configure the KMS key policy to delegate to IAM in that account or to grant the same worker role and restrictions directly. The workload role also needs a separate trust policy for its actual host identity. [Secrets Manager IAM actions and conditions](https://docs.aws.amazon.com/service-authorization/latest/reference/list_secretsmanager.html) · [KMS encryption and encryption context](https://docs.aws.amazon.com/secretsmanager/latest/userguide/security-encryption.html)

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": "secretsmanager:CreateSecret",
      "Resource": "arn:aws:secretsmanager:<REGION>:<ACCOUNT>:secret:memora/staging/project-key/*",
      "Condition": {
        "StringEquals": {"secretsmanager:KmsKeyArn": "<KMS_KEY_ARN>"},
        "StringLike": {"secretsmanager:Name": "memora/staging/project-key/*"}
      }
    },
    {
      "Effect": "Allow",
      "Action": ["secretsmanager:DescribeSecret", "secretsmanager:GetSecretValue"],
      "Resource": "arn:aws:secretsmanager:<REGION>:<ACCOUNT>:secret:memora/staging/project-key/*"
    },
    {
      "Effect": "Allow",
      "Action": "secretsmanager:DeleteSecret",
      "Resource": "arn:aws:secretsmanager:<REGION>:<ACCOUNT>:secret:memora/staging/project-key/*",
      "Condition": {"NumericEquals": {"secretsmanager:RecoveryWindowInDays": 7}}
    },
    {
      "Effect": "Deny",
      "Action": "secretsmanager:DeleteSecret",
      "Resource": "*",
      "Condition": {"Bool": {"secretsmanager:ForceDeleteWithoutRecovery": "true"}}
    },
    {
      "Effect": "Allow",
      "Action": ["kms:GenerateDataKey", "kms:Decrypt"],
      "Resource": "<KMS_KEY_ARN>",
      "Condition": {
        "StringEquals": {"kms:ViaService": "secretsmanager.<REGION>.amazonaws.com"},
        "StringLike": {"kms:EncryptionContext:SecretARN": "arn:aws:secretsmanager:<REGION>:<ACCOUNT>:secret:memora/staging/project-key/*"}
      }
    }
  ]
}
```

The worker policy needs no list, overwrite, restore or operator-secret read permissions. A future runtime role would need only `DescribeSecret`, `GetSecretValue` and `kms:Decrypt` under its environment's project prefix and KMS key. Keep the operator key out of that namespace and deny web access to its host secret and the worker role. Before activation, use the actual staging identities to verify worker permissions, web denial, cross-environment denial, CloudTrail visibility and the intended KMS key. Account for Secrets Manager charges for one secret per attempt, overlapping versions during rotation and KMS/API usage. [AWS Secrets Manager pricing](https://aws.amazon.com/secrets-manager/pricing/)

AWS deletion is scheduled for seven days after the worker commits the Geniffy revocation checkpoint. AWS permanently deletes the secret asynchronously after the window. Use the recorded attempt UUID to audit delayed visibility after a lost response. A recovered AWS secret still holds a revoked Geniffy credential. Leave collisions in operator review and inspect metadata before scheduling any manual cleanup. Treat the chosen backend, AWS prefix and KMS key as persistent environment configuration. Moving an environment with existing references between Vault and AWS requires a reviewed credential migration. [CreateSecret](https://docs.aws.amazon.com/secretsmanager/latest/apireference/API_CreateSecret.html) · [DeleteSecret](https://docs.aws.amazon.com/secretsmanager/latest/apireference/API_DeleteSecret.html)

### Vault KV v2

`MEMORA_SECRET_STORE=vault` retains the original behavior and is the default when the variable is absent. Set `MEMORA_VAULT_ADDR`, `MEMORA_VAULT_MOUNT`, and `MEMORA_VAULT_WORKER_TOKEN`. Use a renewable or regularly replaced token scoped to create/read under `<mount>/data/memora/<environment>/project-key/*` and delete under the matching `metadata` prefix. A future runtime API role would have read-only access to its environment's project paths. [Vault KV v2](https://developer.hashicorp.com/vault/docs/secrets/kv/kv-v2)

## Health and operator review

Use `python -m backend.provision_geniffy_worker status` to report counts by state and expired leases. Use `status --job <job UUID>` for one job's phase, attempt name, sanitized error code, and provider request ID. Both commands read the database only and need no provider credentials. Alert on persistent expired leases, recurring retryable failures, and `operator_review`. The report reflects durable queue state. It performs no external health probe.

1. For uncertain issuance, inspect the saved attempt name and the exact target space. Use the provider request ID to locate the original call if available. Compare the saved attempt with scoped key metadata. If there is one unambiguous match, revoke that key through the authorized operator workflow and verify the revocation. A missing listing entry may reflect delayed visibility and cannot establish that issuance failed. Leave ambiguous cases quarantined and use Geniffy support when needed. Never replay the original POST or erase the space.
2. If the job has a revocation checkpoint, recover secret-store access and allow the worker to finish cleanup. Without a checkpoint after an uncertain revoke, confirm the provider result before clearing the job. For operator-reviewed jobs, keep the job quarantined until a reviewed database maintenance action records the confirmed outcome. There is no public reset endpoint.
3. Schedule routine rotation via `enqueue_rotation` in an authorized database maintenance transaction. Check that the replacement passed both verification steps and that the earlier version was revoked before its secret was removed in Vault or scheduled for deletion in AWS. For a suspected compromise, stop serving that project and revoke the exact saved provider key ID in the recorded space before secret cleanup. Reconcile the database credential state and evict any runtime clients before resuming the project. Archive and revocation do not require space deletion.
4. Keep PostgreSQL backups and secret-store disaster recovery aligned with the same environment's access and retention policy. A database backup contains references, so it cannot recover a lost Geniffy secret. Pause worker processing before restoration. Reconcile restored jobs, active credential versions, expiry, and provider revocations before resuming. Never replay issuance from an old snapshot. If the original credential cannot be recovered or trusted, account for the old key and issue a verified replacement.

## Staging activation gate

Use the [isolated staging setup checklist](staging-infrastructure.md) and its [restricted worker IAM policy](staging-worker-iam.json) for the local AWS staging pilot. Complete its AWS and database checks before supplying a Geniffy credential.

Keep the worker stopped until staging is explicitly authorized. On the **isolated staging database only**, an operator using the database owner role must set the database comment to `memora:staging:<fresh UUID>`, for example via `COMMENT ON DATABASE "<STAGING_DATABASE>" IS 'memora:staging:<UUID>';`. Generate a different UUID for each staging database and clear or replace the marker before a clone is used for another environment. Keep database ownership with the operator. This setup is outside the application migration chain.

Set the following independently in the staging worker's environment:

| Variable | Approved value |
|---|---|
| `MEMORA_STAGING_DATABASE_ID` | The UUID in the staging database comment |
| `MEMORA_STAGING_DATABASE_HOST` | The exact verified PostgreSQL host |
| `MEMORA_STAGING_DATABASE_NAME` | The staging database name |
| `MEMORA_STAGING_DATABASE_ROLE` | The restricted staging worker login |
| `MEMORA_STAGING_JOB_ID` | One explicitly approved job UUID, also supplied as `--job` |
| `MEMORA_STAGING_WORKSPACE_ID` | The approved workspace UUID |
| `MEMORA_STAGING_PROJECT_ID` | The approved project UUID |

Before creating provider or secret-store clients, activation checks the configured endpoint, the connected PostgreSQL database, login, TLS, marker and schema revision, and the selected job's saved workspace, project and deterministic space. It repeats database identity checks during processing. An archived project cannot materialize a space or issue a key. The worker can reconcile a previously issued candidate and finish revocation cleanup after archiving. A reconciled orphan on an archived project cannot trigger another issuance.

After a separate approval, use `python -m backend.provision_geniffy_worker run --activate --once --job <job UUID>` and inspect each step with `status`. The command can write to Geniffy. Confirm first-write materialization, key metadata, expiry response formats, listing visibility, and revoke behavior in staging. Verify two approved projects cannot access each other's Geniffy spaces before considering workspace memory activation. This runbook does not authorize those calls.

[Keys API](https://docs.geniffy.com/api/keys) · [Spaces guide](https://docs.geniffy.com/keys-and-spaces) · [Request IDs](https://docs.geniffy.com/errors)
