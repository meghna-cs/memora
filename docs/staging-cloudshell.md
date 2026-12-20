# Proposed staging AWS setup with IAM and CloudShell

Use this checklist after separate approval. It covers AWS setup and a synthetic Secrets Manager check. Keep the local MEMORA worker stopped and keep the Geniffy operator credential out of CloudShell. Continue the database-only checks in the [isolated staging checklist](staging-infrastructure.md) from the operator workstation.

| Identity | Access |
|---|---|
| Existing authorized staging bootstrap administrator | Creates the dedicated KMS key, IAM policies, console user, and role. Manages IAM and the key lifecycle. |
| IAM user `memora-staging-admin` | Console sign-in with MFA, one approved Singapore CloudShell environment, read-only inspection of the staging KMS key, and assumption of the canary role. |
| IAM role `MemoraStagingCanary` | Secrets Manager and KMS access restricted to the synthetic `memora/staging/canary/` namespace. |
| IAM role `MemoraStagingWorker` | Separate project-secret permissions for the approved provisioning workload. CloudShell identities cannot assume it. |

Keep these identities in the dedicated staging AWS account. Bootstrap retains KMS lifecycle and IAM administration. The two roles use the same staging KMS key through Secrets Manager, with separate encryption-context restrictions for their namespaces. The operator has no direct secret access or access-key creation permission. The canary role cannot read or delete project secrets or read the Geniffy operator credential.

## 1. Bootstrap in the staging account

1. Sign in as the existing authorized bootstrap administrator. Confirm the AWS account ID against the staging operator record. In **KMS → Customer managed keys → Create key**, select **Asia Pacific (Singapore)**, **Symmetric**, **Encrypt and decrypt**, **KMS** key material, and **Single-Region**. Name the alias `memora-staging-project-credentials`. Assign the authorized key administrator and retain the standard same-account IAM delegation statement. Leave the staging user and worker role out of the key administrators and broad key-user lists. Record the full key ARN, `arn:aws:kms:ap-southeast-1:<account>:key/<uuid>`. [KMS console setup](https://docs.aws.amazon.com/kms/latest/developerguide/create-keys.html) · [KMS key policy and IAM delegation](https://docs.aws.amazon.com/kms/latest/developerguide/key-policy-default.html)
2. In **IAM → Users → Create user**, name the console-only user `memora-staging-admin` at path `/`. Deliver the unique bootstrap password privately. Clear the forced first-sign-in reset so the operator can sign in with MFA before changing the password. Leave access keys and group memberships empty. Bootstrap enrolls the operator's FIDO2 key or passkey with the operator present. [IAM user creation](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_users_create.html) · [Register a security key](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_mfa_enable_fido.html)
3. Record the approved environment ARN `arn:aws:cloudshell:ap-southeast-1:<account>:environment/<environment-id>` for this user's Singapore CloudShell environment. If it is new, bootstrap can temporarily attach a separate enrollment policy limited by MFA and Singapore. Allow console password change for the named user, and allow `CreateEnvironment` on `*` plus `CreateSession`, `GetEnvironmentStatus`, and `StartEnvironment` only on the staging account's Singapore environment ARN pattern. Exclude `PutCredentials`, secret access, role assumption, and environment deletion during enrollment. Have the user change the bootstrap password and open CloudShell. Bootstrap verifies the environment ID and operator identity in the Singapore CloudTrail `createEnvironment` or subsequent environment event. Remove the enrollment policy before granting the final policy. If the ID cannot be verified, stop. [CloudShell IAM permissions](https://docs.aws.amazon.com/service-authorization/latest/reference/list_cloudshell.html) · [CloudShell CloudTrail events](https://docs.aws.amazon.com/cloudshell/latest/userguide/logging-and-monitoring.html)
4. Render [staging-admin-iam.json](staging-admin-iam.json), [staging-canary-iam.json](staging-canary-iam.json), [staging-canary-trust.json](staging-canary-trust.json), [staging-worker-iam.json](staging-worker-iam.json), and [staging-worker-trust.json](staging-worker-trust.json) privately. Replace each occurrence of `<STAGING_AWS_ACCOUNT_ID>`, `<STAGING_KMS_KEY_ARN>`, `<STAGING_CLOUDSHELL_ENVIRONMENT_ARN>`, and `<STAGING_WORKER_SOURCE_ROLE_ARN>` where present. The last placeholder must be the existing dedicated staging workload's source IAM role ARN, distinct from the canary and worker roles. If that workload does not exist yet, leave the worker unconfigured. Do not use the CloudShell user as a stand-in. Require MFA even when its context key is absent. [MFA request context and `BoolIfExists`](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_policies_condition-keys.html#condition-keys-multifactorauthpresent)
5. Attach only `MemoraStagingAdmin` to the named user and use the same policy as its permissions boundary. Create `MemoraStagingCanary` with the canary trust and use its separate canary permissions as both attachment and boundary. For a separately approved provisioning workload, create `MemoraStagingWorker` with the worker trust, use its project-only permissions as both attachment and boundary, and allow only the dedicated source role to call regional `sts:AssumeRole` on the worker. Keep the roles at `/`. Set the canary role's maximum session duration to AWS's one-hour minimum and request 900 seconds in the runbook. AWS's role setting does not enforce a 15-minute maximum for direct assumptions. [STS session duration](https://docs.aws.amazon.com/STS/latest/APIReference/API_AssumeRole.html)

Before handing off, confirm there are no additional policy attachments, KMS grants, or resource policies. Test MFA missing, false, and true for console and canary assumption. Require denial of another region or environment, operator environment deletion, IAM access-key creation, direct secret reads, and assumption of the worker role by either CloudShell identity. Evaluate both roles against synthetic ARN examples for the project and canary namespaces. Require denial of reads, creates, and scheduled deletions across those namespaces, direct KMS access, other KMS keys, secret listing or overwrite, replicas, and forced deletion. Validate the rendered trust policies and verify the actual canary session below. [IAM policy simulator](https://docs.aws.amazon.com/IAM/latest/UserGuide/access_policies_testing-policies.html)

## 2. Verify the console user in Singapore CloudShell

Sign in as `memora-staging-admin` with MFA and select **Asia Pacific (Singapore)** in the console. Open the approved **CloudShell** environment and use Bash. CloudShell forwards the console credentials through `cloudshell:PutCredentials` for that environment. Use the default credential chain. Leave AWS profiles, `aws configure`, and long-lived access keys out of this setup. [CloudShell session permissions](https://docs.aws.amazon.com/cloudshell/latest/userguide/sec-auth-with-identities.html)

Paste the following into CloudShell after replacing the two placeholders. Run the commands without CLI debugging or shell tracing.

```bash
set +x
REGION=ap-southeast-1
ACCOUNT='<12-digit staging AWS account ID>'
KEY_ARN='<full staging KMS key ARN>'
export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION"
export AWS_STS_REGIONAL_ENDPOINTS=regional AWS_IGNORE_CONFIGURED_ENDPOINT_URLS=true
export AWS_PAGER=''

verify_admin() {
  [[ "$ACCOUNT" =~ ^[0-9]{12}$ ]] || { echo 'Invalid staging account ID.' >&2; return 1; }
  [[ "$KEY_ARN" == "arn:aws:kms:$REGION:$ACCOUNT:key/"* ]] || {
    echo 'The key ARN must be in the approved Singapore staging account.' >&2
    return 1
  }
  local caller
  caller=$(aws sts get-caller-identity --region "$REGION" --query Arn --output text) || return 1
  [[ "$caller" == "arn:aws:iam::$ACCOUNT:user/memora-staging-admin" ]] || {
    echo 'Wrong CloudShell principal. Open a fresh MFA-authenticated operator session.' >&2
    return 1
  }
  printf '%s\n' "$caller"
}

verify_admin && aws kms describe-key --region "$REGION" --key-id "$KEY_ARN" \
  --query 'KeyMetadata.{Arn:Arn,State:KeyState,Manager:KeyManager,Origin:Origin,Spec:KeySpec,Usage:KeyUsage,MultiRegion:MultiRegion}' \
  --output json
```

Expect the exact user ARN and key ARN, `Enabled`, `CUSTOMER`, `AWS_KMS`, `SYMMETRIC_DEFAULT`, `ENCRYPT_DECRYPT`, and `MultiRegion: false`. Compare the key policy against the bootstrapped policy with `aws kms get-key-policy --region "$REGION" --key-id "$KEY_ARN" --policy-name default --query Policy --output text`. A successful `GetCallerIdentity` identifies the principal. It can succeed despite an IAM deny and therefore does not prove MFA permissions. The KMS metadata call and the MFA-conditioned role assumption are the positive authorization checks. If either receives `AccessDenied`, use a fresh MFA sign-in and have bootstrap inspect policy and CloudTrail context before proceeding. [GetCallerIdentity authorization behavior](https://docs.aws.amazon.com/STS/latest/APIReference/API_GetCallerIdentity.html)

With the user identity still active, run `aws secretsmanager list-secrets --region "$REGION" --query 'length(SecretList)' --output text`. Require `AccessDenied`. A successful listing or an inconclusive network error blocks the canary until reviewed.

## 3. Run the AWS canary under the synthetic-only role

Use the same verified CloudShell terminal. The subshell requests a 15-minute canary session. Temporary credentials stay in that subshell. Closing it restores the parent terminal to the CloudShell console identity. Use the separately approved workload identity for future provisioning.

```bash
(
  set +x
  set -euo pipefail
  verify_admin >/dev/null
  role_arn="arn:aws:iam::$ACCOUNT:role/MemoraStagingCanary"
  session=$(aws sts assume-role --region "$REGION" --role-arn "$role_arn" \
    --role-session-name memora-staging-canary --duration-seconds 900 \
    --query 'Credentials.[AccessKeyId,SecretAccessKey,SessionToken]' --output text)
  IFS=$'\t' read -r AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN <<< "$session"
  unset session AWS_PROFILE AWS_DEFAULT_PROFILE AWS_SECURITY_TOKEN
  export AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN
  canary_arn=$(aws sts get-caller-identity --region "$REGION" --query Arn --output text)
  [[ "$canary_arn" == "arn:aws:sts::$ACCOUNT:assumed-role/MemoraStagingCanary/memora-staging-canary" ]]
  printf '%s\n' "$canary_arn"

  attempt=$(python3 -c 'from uuid import uuid4; print(uuid4())')
  name="memora/staging/canary/$attempt"
  printf 'Record this synthetic canary name: %s\n' "$name"
  if probe=$(aws secretsmanager describe-secret --region "$REGION" --secret-id "$name" --query ARN --output text 2>&1); then
    echo 'Unexpected existing secret. Stop and inspect the collision.' >&2
    exit 1
  fi
  [[ "$probe" == *ResourceNotFoundException* ]] || { echo 'Unused-name probe was inconclusive.' >&2; exit 1; }

  secret_arn=$(aws secretsmanager create-secret --region "$REGION" --name "$name" \
    --kms-key-id "$KEY_ARN" --client-request-token "$attempt" \
    --secret-string 'MEMORA public staging canary' --query ARN --output text)
  [[ "$secret_arn" == "arn:aws:secretsmanager:$REGION:$ACCOUNT:secret:$name-"* ]]

  cleanup_canary() {
    local rc=$?
    if ! aws secretsmanager delete-secret --region "$REGION" --secret-id "$secret_arn" \
      --recovery-window-in-days 7 --query '{ARN:ARN,DeletionDate:DeletionDate}' --output json; then
      echo 'Cleanup is unconfirmed. Reconcile the recorded canary name.' >&2
      rc=1
    fi
    exit "$rc"
  }
  trap cleanup_canary EXIT
  aws secretsmanager describe-secret --region "$REGION" --secret-id "$secret_arn" \
    --query '{Name:Name,KmsKeyId:KmsKeyId,Versions:VersionIdsToStages}' --output json
  version=$(aws secretsmanager get-secret-value --region "$REGION" --secret-id "$secret_arn" \
    --version-id "$attempt" --query VersionId --output text)
  [[ "$version" == "$attempt" ]]
  printf 'Verified canary version %s\n' "$version"
  if listing=$(aws secretsmanager list-secrets --region "$REGION" --query 'length(SecretList)' --output text 2>&1); then
    echo 'Unexpected Secrets Manager listing permission.' >&2
    exit 1
  fi
  [[ "$listing" == *AccessDenied* ]] || { echo 'List denial was inconclusive.' >&2; exit 1; }
)
```

Expect the canary role, exact staging key and attempt version, and a deletion date about seven days out. This verifies the synthetic namespace and KMS path. Worker access must be verified separately. On interruption, assume a fresh canary session using the same role-assumption steps. Inspect the recorded `memora/staging/canary/<attempt UUID>` with `aws secretsmanager describe-secret --region ap-southeast-1 --secret-id '<recorded canary name>' --query '{ARN:ARN,Name:Name,Key:KmsKeyId,Versions:VersionIdsToStages,DeletedDate:DeletedDate}' --output json`. Confirm the namespace, name, key and attempt UUID. If `DeletedDate` is absent for the verified synthetic canary, schedule deletion by its full ARN with `aws secretsmanager delete-secret --region ap-southeast-1 --secret-id '<verified canary ARN>' --recovery-window-in-days 7`. Reconcile an uncertain attempt before creating another. Actual Geniffy credentials must follow the worker's revocation checkpoint. [AWS recovery-window behavior](https://docs.aws.amazon.com/secretsmanager/latest/apireference/API_DeleteSecret.html)

## 4. Rollback and cleanup

- **End routine access.** Exit the canary subshell, close CloudShell, and sign out of the console. Bootstrap handles any deletion of the confirmed disposable environment through an authorized admin flow. Keep the canary UUID, key ARN and check results in the operator record without session credentials.
- **Contain compromised access.** Bootstrap denies all permissions for the named console user and disables its password. Suspend new assumptions of `MemoraStagingCanary` through its trust policy and use **IAM → Roles → MemoraStagingCanary → Revoke sessions** for previously issued credentials. Verify that any older human-assumable worker trust was replaced and its previous sessions revoked before introducing project credentials. Review CloudTrail before restoring access. [Disabling temporary credential permissions](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_temp_control-access_disable-perms.html) · [Revoke role sessions](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_use_revoke-sessions.html)
- **Retire staging resources.** Finish canary cleanup before removing the operator's access. For any later live provisioning, complete provider revocation and the worker checkpoint before AWS cleanup. Keep the key enabled through required recovery and retention windows. After confirming no remaining dependencies, the bootstrap key administrator can schedule key deletion with a 30-day window, and bootstrap can remove the dedicated console user, MFA registration, role, and policy attachments when no longer needed. [KMS key deletion](https://docs.aws.amazon.com/kms/latest/developerguide/deleting-keys.html)
