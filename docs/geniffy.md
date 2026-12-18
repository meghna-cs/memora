# Geniffy Path 2 setup

The Studio1 Buildathon team is **team nova**. Every coding agent shares `team_nova` through Geniffy's native MCP server at `https://api.geniffy.com/mcp`. Each teammate has a distinct key limited to that one space. [Studio1 Buildathon Path 2](https://www.buildathon.studio1hq.com/rulebook#path-2) · [Geniffy team setup](https://docs.geniffy.com/recall/teams)

## Provision one key per teammate

The existing Team key is used only by its holder to create restricted keys. Keep it in the team's private secret store and enter it only at the masked prompt. Keep all credentials out of Git, frontend code, chat, and logs.

1. Run the provisioning script on a trusted machine from the MEMORA repository root. If `.env` already exists, first move it to a private location of your choice. The script stops before asking for the Team key if `.env` exists. After provisioning, restore any needed unrelated settings manually.
2. Run the command below with the teammate's actual name. When prompted, enter the existing Team key privately. The script sends `POST https://api.geniffy.com/v1/keys` with `space` set to `team_nova`, `name` set to the supplied teammate name, and `expires_at` set to `2026-12-25`.
3. Geniffy returns the new credential once in `key`. The script saves it as `GENIFFY_API_KEY` alongside `GENIFFY_SPACE_ID=team_nova` in a new Git-ignored root `.env`. It does not display the key or overwrite an existing file. [Limited-key API](https://docs.geniffy.com/api/keys)

If an earlier provisioning attempt returned HTTP 201 but did not save `.env`, account for that key before retrying. Use the original request ID to identify and revoke the unused restricted key. If it is missing from the dashboard, contact Geniffy with the request ID. Avoid replaying the creation request from the Requests view. [Geniffy request IDs](https://docs.geniffy.com/errors)

```powershell
powershell -NoProfile -File .\scripts\provision-geniffy-key.ps1 -TeammateName 'Your Name'
```

For additional teammates, have the Team key holder provision one named key per person in a separate checkout with no `.env`, or use the shared space's key management in Geniffy once the space is visible under **API → End users**. Use the same expiry. Share only the recipient's restricted key through your team's secret manager. Each teammate adds their own key to their private root `.env` using the variable names in `.env.example`. Retain the Team key with its holder. [Geniffy keys and spaces](https://docs.geniffy.com/keys-and-spaces)

## Connect Codex to native MCP

The MEMORA backend and proof read the teammate's restricted `GENIFFY_API_KEY` from the root `.env` or process environment. The Codex plugin and its MCP transport read that teammate's restricted key from the environment that starts Codex. A terminal's existing `GENIFFY_API_KEY` takes precedence over `.env` for npm proof commands, so use a clean terminal or load the teammate key as shown below.

1. Add Geniffy's official Codex marketplace.

   ```powershell
   codex plugin marketplace add Geniffy/geniffy-codex
   ```

2. Open `/plugins` in Codex, install **Geniffy**, and allow the plugin. Review and trust its hooks under `/hooks` if prompted. For Path 2, use the restricted credential and skip the personal browser sign-in.
3. Set or update the Geniffy server entry in the teammate's local `~/.codex/config.toml` so the native MCP transport uses the process environment. Keep any other settings.

   ```toml
   [mcp_servers.geniffy]
   url = "https://api.geniffy.com/mcp"
   bearer_token_env_var = "GENIFFY_API_KEY"
   ```

4. After provisioning, run the following from the repository root in the PowerShell session that will launch Codex. It loads the restricted key into that process without displaying it. For the IDE extension, start the IDE from an environment with the same variable available and restart any already-running IDE process that would otherwise reuse its old environment.

   ```powershell
   $memoraKeyLine = @(Get-Content -LiteralPath .env | Where-Object { $_ -match '^GENIFFY_API_KEY=gnf_live_[A-Za-z0-9_-]+$' })
   if ($memoraKeyLine.Count -ne 1) { throw 'Expected one restricted GENIFFY_API_KEY in the root .env.' }
   $env:GENIFFY_API_KEY = $memoraKeyLine[0].Substring('GENIFFY_API_KEY='.Length)
   Remove-Variable memoraKeyLine
   codex
   ```

5. Check `/mcp` for Geniffy, then ask Codex to call `briefing` with the current task as `cue` and `MEMORA` as `project`. A restricted key selects `team_nova` automatically. When a client presents an explicit `space` field, use `team_nova`. Other coding agents use the same native endpoint and their own restricted bearer credentials. [Geniffy Codex setup](https://docs.geniffy.com/mcp/codex) · [Geniffy MCP tools](https://docs.geniffy.com/mcp/tools)

## Enable Geniffy Review

Open [Skills → Review](https://geniffy.com/app/skills/review), select `team_nova`, and turn on **Approve before agents use them**. Geniffy's reference also calls the setting **Approve everything first**. This holds newly learned fixes and rules from sessions for a person to review before sharing them with agents. [Buildathon rule book](https://www.buildathon.studio1hq.com/rulebook#path-2) · [Geniffy Review](https://docs.geniffy.com/recall/review)

## Run the live proof after provisioning

```powershell
npm run check
npm run geniffy:proof
```

The proof checks `GET /v1/me` for Geniffy's documented `limited: true` and verifies access with a read that explicitly names `team_nova`. Geniffy documents that a limited key reaches exactly one space and rejects other named spaces with `out_of_scope`. The proof uses those two behaviors together to verify scope, without relying on a space-name field in `/v1/me`. [Geniffy keys and spaces](https://docs.geniffy.com/keys-and-spaces) · [Geniffy Sources API](https://docs.geniffy.com/api/sources)

The writer saves a synthetic build artifact reference with a unique run ID and waits for the source to report `learned`. After the writer exits, a fresh reader finds the source by run ID, checks the saved note, and calls `/v1/context` with a question that omits the reference number. It prints `PASS` and exits with code `0` only when Geniffy returns the correct fact in nonempty memory context. The note stays in `team_nova`. [Memories API](https://docs.geniffy.com/api/memories) · [Learning status](https://docs.geniffy.com/add-memories/when-learning-is-done) · [Recall API](https://docs.geniffy.com/api/recall)

The writer prints the run ID. To verify a successful write again or retry a delayed read without creating another note, use the printed ID.

```powershell
npm run geniffy:read -- YOUR_RUN_ID
```
