# Hosted workspace dashboard release

Hosted projects use the same engineering memory pages as the local demo. Browser URLs and API requests include both the workspace and project IDs. Geniffy remains the record store. PostgreSQL holds project access grants, benchmark comparisons, retrieval timings and provider credential metadata.

## Access policy

Workspace owners and admins retain access to every project in their workspace. Ordinary members see only projects they have been granted. Managers can grant or remove access on the **Project access** page. Project creators who still belong to their workspace receive a grant during the migration. Review the intended ordinary-member access before reopening traffic. Rejoining a workspace creates a new membership and does not restore former project grants. Project grant removal revokes the member's MCP tokens for that project.

The hosted Review Queue reads the project's Geniffy review and findings. Owners and admins can approve, reject or reopen listed findings using the project's restricted credential. Geniffy can deny a decision based on that credential's permissions. The web process has no account-level fallback. Draft lessons are visible, and the hosted interface does not submit lesson-level decisions.

## Release sequence

1. Build the exact release checkout and test it with a disposable database. Use the regular Docker smoke test against the fresh `memora-pilot` build. The pinned `-RenderProbe` path in the earlier local release procedure tests `5eb95e9`. It cannot verify this release. Verify the new image on `0009` with the production-style command, restricted database role and HTTPS ingress in staging. Check permissions, project grant and revoke, known manual Geniffy memory, and Codex before scheduling production.
2. Verify a recoverable Neon restore point. Record the image digest and retain the matching `MEMORA_PROJECT_STORE_KEY`, `MEMORA_MCP_SIGNING_KEY` and existing `MEMORA_PROJECT_KEY_*` values privately. Pause ingress, drain requests, and account for all worker, scheduler and manual registration processes. Queued provisioning jobs can remain queued.
3. In an approved operator process at the release checkout, use `MEMORA_LOAD_DOTENV=0` and a direct, trusted-CA, TLS-verified owner DSN. Confirm the source revision is `0008_project_memory_access`. Apply and verify the new revision.

   ```powershell
   python -m alembic current
   python -m alembic upgrade 0009_workspace_dashboard
   python -m alembic current
   ```

   Expect `0009_workspace_dashboard (head)`. Migration `0008` is unchanged. The migration seeds creator grants and leaves projects, sessions, credentials, queued jobs and Geniffy data intact.
4. As the database owner, retain existing grants and grant only the following privileges to the restricted web role. Set the role name to the verified production login if it differs.

   ```sql
   GRANT SELECT, INSERT, DELETE ON public.workspace_project_grant TO memora_app;
   GRANT SELECT, INSERT ON public.workspace_benchmark TO memora_app;
   GRANT SELECT, INSERT ON public.workspace_retrieval TO memora_app;
   ```

   These tables use UUIDs and require no sequence grants. Existing token-update privileges are used when revoking project access. Leave the provisioning worker stopped and omit its activation settings from the web service.
5. Deploy the approved web image with `MEMORA_WORKSPACE_MEMORY_STORE=postgres-encrypted`, its current matching store key, the existing manual project key variables and the MCP signing key if Codex is enabled. Keep `/api/ready` as the health check. Verify `/api/health`, `/api/ready`, login, a hosted project deep link, the project selector, and MEMORA Core's real memory list and search. Check that an ordinary member with one project grant receives `404` for another project, including its review, handoffs, analytics and MCP connection endpoints. Confirm the provisioning queue did not advance.

## Recovery boundary

Both the unmodified `5eb95e9` image and the earlier `0008` maintenance image are incompatible with `0009`. Use an independently validated `0009`-compatible image with the same project and MCP access enforcement, or forward-fix with ingress closed. Prepare that recovery path before the migration. If database recovery is required, follow the [separate-target restore procedure](project-memory-release.md#reset-access-after-restoring-a-database), reconcile post-backup activity, and verify the recovered access model before opening ingress. Do not stamp or downgrade a live database.

## Diagnosing a manual project

**Check memory status** refreshes the project detail response. Its `memory_blocker` reports a missing active registration, a space mismatch, missing or elapsed expiry, an unavailable secret, or an unreadable secret. The response contains no reference or credential value. A ready project still requires a successful scoped Geniffy list/search to verify the provider connection.

Compare the active registration's credential UUID and effective cutoff against the restricted operator record and the Render variable name `MEMORA_PROJECT_KEY_<CREDENTIAL_UUID_HEX_UPPERCASE>`. The encrypted store routes manual `render-key/` records to Render and managed `pg-key/` records to the database. Preserve existing keys. Do not interpret `needs_attention` as evidence that a provisioning attempt must be restarted.
