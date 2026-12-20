# Provider provisioning infrastructure

The hosted web service starts without a secret store or a provisioning worker. The standalone worker supports AWS Secrets Manager and Vault KV v2 for a future authorized staging pilot. See the [deployment guide](deployment.md) for the current launch path.

FastAPI enqueues new project jobs. The dashboard continues to display **Pending provisioning** during Phase 4B preparation. Workspace memory routes remain disabled, and the existing demo uses its own provider path. Existing workspace projects retain their reservations. An authorized maintenance process can enqueue a specific existing project through `enqueue_provisioning` when needed.

## Worker and recovery

`ProvisioningWorker.run_once()` claims and executes one step. A partial unique index reserves one active job per project, including cases waiting for operator review. Claims use row locks on PostgreSQL and a short write transaction on SQLite. The lease token fences all database updates. Provider calls run outside the claim transaction. A future provider adapter must use bounded timeouts and issue each key request once per attempt.

The first step materializes the reserved space with a stable external ID for the bootstrap write. Key issuance is a separate step. Before sending an issuance request, the worker commits a unique attempt ID and provider key name and sets the resume phase to reconciliation. A restart or uncertain issuance result lists keys only in that exact space. A single matching key with an unambiguous ID can be revoked. Only after confirmed revocation can the worker schedule a fresh attempt. Missing, conflicting, or ambiguous metadata leaves the job in operator review. The job never uses space deletion for recovery.

Known retryable failures back off with a cap. A key issuance reported as rejected is retryable only if the adapter knows that no key was created. Temporary verification and retirement failures are bounded. Errors saved to the job come from fixed messages and a validated provider request ID. Provider bodies, raw exceptions, and credentials stay out of database records and logs.

## Credentials and rotation

Each issuance attempt gets an immutable `project-key/<attempt UUID>` reference. PostgreSQL stores that reference and credential metadata. Vault uses create-only CAS and reads version 1. AWS uses the attempt UUID as `ClientRequestToken` and reads the matching `VersionId` using the full returned ARN. It reconciles an uncertain create by checking the name, KMS key, version and original value. It never overwrites a collision. The AWS worker checks destination visibility before Geniffy key issuance. That check can detect an outage, access denial or a name collision. Write and KMS privileges still need staging verification. `LocalMemorySecretStore` remains an explicit demo/test tool.

A credential starts as a candidate. The worker requires `limited: true` and a successful sources read in the exact project space. The standalone worker requests a 30-day expiry by default. Requested and provider-confirmed expiry are stored independently. A date-only response is interpreted as valid through that UTC date, and a timestamp is normalized to UTC. Missing expiry remains unconfirmed. A returned mismatch or an expired credential blocks activation. Rotation verifies the replacement, switches the active version in one transaction, then revokes and removes the old credential. Revision `0007_revocation_checkpoint` preserves provider revocation confirmation across restarts, including when Vault cleanup fails.

The workspace resolver checks membership and the workspace/project pairing before reading a secret. It binds the client to the saved space and active version, rejects space overrides, and evicts outdated or authorization-failed clients. Workspace memory routes remain disconnected from this resolver.

## Deployment preparation

Use trusted TLS endpoints, encrypted backups, and audit logging with sensitive fields protected. Disable SDK wire logging, request/response body capture and authorization-header capture in proxies, tracing and application logs.

Use separate PostgreSQL databases, Geniffy accounts, worker identities, and secret-store policies for staging and production. Apply Alembic through `0008_project_memory_access` before starting either process. Set `MEMORA_PROFILE=service`, `MEMORA_PROVISIONING_ENV=staging`, and an explicit PostgreSQL `DATABASE_URL` using `sslmode=verify-full` for an approved staging worker. Give the API and worker different database roles. The worker login must have no membership in the staging database owner role. For the separately approved automatic worker, see [Project Memory in Codex](project-memory.md). Set `MEMORA_LOAD_DOTENV=0` for the service API. The standalone worker reads only its process environment.

Inject `MEMORA_GENIFFY_OPERATOR_KEY` through the host's isolated worker-only secret configuration. The operator key is outside the project secret store and the API refuses this variable at startup. Keep the worker's host secret configuration, role and trust policy independent of the web service. This phase adds no secret permissions to the web service.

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
