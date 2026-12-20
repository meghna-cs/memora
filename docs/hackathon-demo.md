# Local hackathon demo

This demo uses a disposable workspace database and two named spaces in a dedicated Geniffy Personal account. MEMORA saves and searches through one restricted key per project. Codex and Claude Code connect directly to Geniffy's native MCP server with separate keys. Keep the live setup steps pending until a staging operator is ready to perform them. The original demo, provisioning worker, and hosted service use their existing settings.

## 1. Initialize and start the local app

Use PowerShell 7 from the repository root. Repeat this path block when opening a new terminal. On Windows, the database lives at `%LOCALAPPDATA%\MEMORA-hackathon-mvp\workspace.sqlite3`.

```powershell
if (-not $env:LOCALAPPDATA) { throw 'LOCALAPPDATA is required.' }
$local = (Resolve-Path -LiteralPath $env:LOCALAPPDATA -ErrorAction Stop).ProviderPath
$root = Join-Path $local 'MEMORA-hackathon-mvp'
$db = Join-Path $root 'workspace.sqlite3'
$viteEnv = Join-Path $root 'vite-env'
$python = (Resolve-Path -LiteralPath '.\.venv\Scripts\python.exe' -ErrorAction Stop).ProviderPath
$env:MEMORA_LOAD_DOTENV = '0'
```

Run this in the backend terminal. It requires a fresh directory, applies the existing migration chain to the new SQLite file, and starts a service-profile process without project keys. The mode refuses inherited or unrelated databases, hosted configuration, and legacy demo credentials.

```powershell
if (Test-Path -LiteralPath $root) { throw 'The demo directory exists. Inspect it or follow the reset steps.' }
New-Item -ItemType Directory -Path $root -ErrorAction Stop | Out-Null
New-Item -ItemType Directory -Path $viteEnv -ErrorAction Stop | Out-Null

Remove-Item Env:DATABASE_URL,Env:GENIFFY_API_KEY,Env:GENIFFY_SPACE_ID,Env:MEMORA_DEMO_OWNER_ID,Env:MEMORA_GENIFFY_OPERATOR_KEY,Env:MEMORA_VAULT_WORKER_TOKEN,Env:MEMORA_WEB_DIST,Env:MEMORA_HACKATHON_PROJECT_KEYS_JSON,Env:MEMORA_INVITATION_FROM,Env:MEMORA_RESEND_API_KEY,Env:MEMORA_DEV_INVITATION_LINKS -ErrorAction SilentlyContinue
$env:MEMORA_PROFILE = 'service'
$env:MEMORA_HACKATHON_DEMO = '1'
$env:FRONTEND_ORIGIN = 'http://127.0.0.1:15175'
$env:DATABASE_URL = 'sqlite:///' + $db.Replace('\', '/')

& $python -B -m alembic upgrade head
if ($LASTEXITCODE -ne 0) { throw 'Disposable database initialization failed.' }
& $python -B -m uvicorn backend.app.main:app --host 127.0.0.1 --port 18081 --no-proxy-headers
```

In a frontend terminal, repeat the path block and run the following. Install the locked frontend dependencies with `npm --prefix frontend ci` first if required. The empty environment directory keeps Vite from reading repository dotenv files.

```powershell
$env:MEMORA_VITE_EMPTY_ENV_DIR = (Resolve-Path -LiteralPath $viteEnv -ErrorAction Stop).ProviderPath
$env:MEMORA_PROXY_PORT = '18081'
Push-Location frontend
try {
    .\node_modules\.bin\vite.cmd --host 127.0.0.1 --port 15175 --strictPort
} finally {
    Pop-Location
}
```

Open `http://127.0.0.1:15175/signup`, register a disposable user, and create one workspace with distinct Projects A and B. Record the workspace UUID and both project UUIDs from their local URLs. Stop FastAPI before the operator step. Vite can stay open.

## 2. Verify the Personal account and prepare the two spaces

In a separate browser profile, confirm the intended Personal account in Geniffy Settings and identify the key from that account's API Keys page. Record the account display name independently of the API response. If the name or key's provenance is ambiguous, stop. The temporary operator process below prompts for the Personal key and performs an unscoped `GET /v1/me` before writing. It checks the expected name, rejects a team identity, and requires account-level access. If the identity omits `limited`, only a successful read-only account key listing establishes account-level permission. Any uncertainty blocks the bootstrap writes. [Geniffy identity and key contracts](https://docs.geniffy.com/api/keys) · [Team key identity](https://docs.geniffy.com/teams)

Open a dedicated operator terminal, repeat the path block, and confirm the three UUIDs. The snippet verifies project reservations in SQLite read-only mode. `materialize` writes the two bootstrap notes, `issue` creates and validates the four keys, and `validate` rechecks keys you already have. Define the snippet first, then run the appropriate command below. HTTP `201` and a valid source ID confirm acceptance of a bootstrap write. [Provisioning adapter](../backend/app/geniffy_provisioning.py)

```powershell
$workspaceId = '52bae943a1434b8b82039d2bcc38994f'
$projectA = '59c1bba22c3f4f80bde1e82f6b425bcb'
$projectB = '6b4aceaf724540ec8707d0e8f44044c0'
$operator = @'
from contextlib import closing
from datetime import datetime, timedelta, timezone
from getpass import GetPassWarning, getpass
from pathlib import Path
from uuid import UUID, uuid4
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import warnings

import httpx
from pydantic import SecretStr

from backend.app.config import GENIFFY_KEY_PATTERN, hackathon_database_path
from backend.app.geniffy import ORIGIN
from backend.app.geniffy_provisioning import GeniffyProvisioning, TIMEOUT, json_object
from backend.app.project_provisioning import ProviderFailure

mode, supplied_db, wid, aid, bid = sys.argv[1:]
db = hackathon_database_path()
if Path(supplied_db) != db or db.resolve(strict=True) != db:
    raise SystemExit("Unexpected disposable database path.")
workspace, a, b = map(UUID, (wid, aid, bid))
if a == b or mode not in {"materialize", "validate", "issue"}:
    raise SystemExit("Invalid operation or duplicate project UUID.")
spaces = {project: f"memora-wp-{project.hex}" for project in (a, b)}
assignments = (("Backend A", a, b), ("Backend B", b, a),
               ("Codex A", a, b), ("Claude Code A", a, b))
credential_files = {"Backend A": "backend-a.dpapi", "Backend B": "backend-b.dpapi",
                    "Codex A": "codex-a.dpapi", "Claude Code A": "claude-code-a.dpapi"}

def check_reservation(project):
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as connection:
        row = connection.execute(
            "SELECT provider_space FROM workspace_project "
            "WHERE workspace_id = ? AND id = ? AND archived_at IS NULL",
            (workspace.hex, project.hex),
        ).fetchone()
    if row != (spaces[project],):
        raise SystemExit("The project reservation did not match the disposable database.")

def prompt_key(label):
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        try:
            value = getpass(f"{label}: ")
        except GetPassWarning:
            raise SystemExit("Use an interactive terminal with hidden input.") from None
    if not re.fullmatch(GENIFFY_KEY_PATTERN, value):
        raise SystemExit("Unexpected key format.")
    return value

def client_for(key):
    return httpx.Client(
        base_url=ORIGIN, timeout=TIMEOUT, follow_redirects=False, trust_env=False,
        headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
    )

def body(response, expected_status):
    if response.status_code != expected_status:
        raise SystemExit(f"Unexpected Geniffy HTTP status: {response.status_code}.")
    return json_object(response)

def sources(client, project, expected_status):
    check_reservation(project)
    return body(client.get("/v1/sources", headers={"X-Geniffy-Space": spaces[project]},
                           params={"limit": 1}), expected_status)

def validate_key(label, key, allowed, denied, seen):
    check_reservation(allowed)
    check_reservation(denied)
    if key in seen:
        raise SystemExit("Each role must have a distinct key.")
    seen.add(key)
    with client_for(key) as client:
        identity = body(client.get("/v1/me"), 200)
        if (identity.get("limited") is not True
                or ("space" in identity and identity["space"] != spaces[allowed])):
            raise SystemExit(f"{label}: restricted identity check failed.")
        result = sources(client, allowed, 200)
        if (not isinstance(result.get("sources"), list)
                or len(result["sources"]) != 1
                or type(result.get("total")) is not int or result["total"] < 1):
            raise SystemExit(f"{label}: assigned-space read did not return a source.")
        error = sources(client, denied, 403).get("error")
        if not isinstance(error, dict) or error.get("code") != "out_of_scope":
            raise SystemExit(f"{label}: cross-space denial was not confirmed.")

def personal_key():
    expected_name = input("Verified Personal account display name: ").strip()
    key = prompt_key("Personal account-level key")
    with client_for(key) as client:
        identity = body(client.get("/v1/me"), 200)
        if (not expected_name or identity.get("name") != expected_name
                or identity.get("memory") not in (None, "personal")):
            raise SystemExit("Identity did not match the intended Personal account.")
        if "limited" in identity:
            if identity["limited"] is not False:
                raise SystemExit("Identity did not confirm an account-level key.")
        elif not isinstance(body(client.get("/v1/keys"), 200).get("keys"), list):
            raise SystemExit("Account-level permission could not be confirmed.")
    if input("Confirm key came from the verified Personal account [type PERSONAL]: ") != "PERSONAL":
        raise SystemExit("Account confirmation was not supplied.")
    return SecretStr(key)

def dpapi_handoff():
    if os.name != "nt":
        raise SystemExit("Restricted-key storage requires Windows DPAPI.")
    executable = Path(os.environ.get("MEMORA_HACKATHON_PWSH", ""))
    directory = db.parent.parent / "MEMORA-hackathon-credentials"
    if not executable.is_absolute() or executable.name.lower() != "pwsh.exe" or not executable.is_file():
        raise SystemExit("Use the trusted PowerShell 7 executable from the issuance commands.")
    if (not directory.is_dir() or directory.resolve() != directory
            or directory.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or any(directory.iterdir())):
        raise SystemExit("Use a real, empty credential directory prepared by the issuance commands.")

    protect_command = r"""
$ErrorActionPreference = 'Stop'
$raw = [Console]::In.ReadToEnd()
$secure = ConvertTo-SecureString -String $raw -AsPlainText -Force
try {
    [Console]::Out.Write((ConvertFrom-SecureString -SecureString $secure))
} finally {
    $secure.Dispose()
    Remove-Variable raw
}
"""

    def protect(value):
        result = subprocess.run(
            [str(executable), "-NoProfile", "-NonInteractive", "-Command", protect_command],
            input=value.encode("ascii"), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            check=True, timeout=30,
        )
        ciphertext = result.stdout.strip()
        if not re.fullmatch(rb"(?:[0-9a-fA-F]{2}){32,}", ciphertext):
            raise ValueError("Expected a Windows DPAPI blob from PowerShell.")
        return ciphertext

    # Verify that PowerShell can protect a non-secret value before requesting the Personal key.
    try:
        protect("MEMORA-DPAPI-preflight")
    except (OSError, ValueError, subprocess.SubprocessError):
        raise SystemExit("Windows DPAPI preflight failed. Run under your signed-in Windows user profile.") from None

    def save(label, key):
        filename = credential_files[label]
        ciphertext = protect(key)
        with (directory / filename).open("xb") as output:
            output.write(ciphertext)
            output.flush()
            os.fsync(output.fileno())
        return filename

    return save

def issue_keys():
    pair = "-".join(sorted((a.hex, b.hex)))
    journal_path = db.parent.parent / f"MEMORA-hackathon-issuance-{pair}.jsonl"
    if journal_path.exists():
        raise SystemExit(f"Issuance already attempted. Reconcile the existing receipt first: {journal_path}")
    save = dpapi_handoff()
    operator = personal_key()
    expires = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(hours=24)
    if input(f"Issue four keys expiring at {expires.isoformat()} [type ISSUE FOUR]: ") != "ISSUE FOUR":
        raise SystemExit("Issuance was cancelled.")

    with journal_path.open("x", encoding="utf-8") as journal, closing(GeniffyProvisioning(operator)) as provider:
        def record(event, **fields):
            journal.write(json.dumps({"event": event, **fields}) + "\n")
            journal.flush()
            os.fsync(journal.fileno())

        print(f"Non-secret issuance receipt: {journal_path}", flush=True)
        seen = set()
        for label, allowed, denied in assignments:
            check_reservation(allowed)
            check_reservation(denied)
            if datetime.now(timezone.utc) >= expires:
                raise SystemExit("Batch expiry passed. Reconcile the receipt before issuing again.")
            name = f"memora-{allowed}-{uuid4()}"
            attempt = {"label": label, "name": name, "space": spaces[allowed]}
            record("attempt", **attempt, requested_expiry=expires.isoformat())
            print(f"Issuing {label} as {name} in {spaces[allowed]}", flush=True)
            try:
                issued = provider.issue_key(spaces[allowed], name=name, expires_at=expires)
                metadata = issued.metadata
                record("response", **attempt, key_id=metadata.id, request_id=issued.request_id,
                       actual_expiry=metadata.expires_at.isoformat() if metadata.expires_at else None)
                if (type(metadata.id) is not int or metadata.id <= 0 or metadata.name != name
                        or metadata.space != spaces[allowed] or metadata.expires_at != expires
                        or metadata.expires_at <= datetime.now(timezone.utc)):
                    raise ValueError("Key metadata did not confirm the request.")
                key = issued.secret.get_secret_value()
                validate_key(label, key, allowed, denied, seen)
                filename = save(label, key)
                record("handed_off", **attempt, key_id=metadata.id, credential_file=filename)
                print(f"PASS {label}: validated and stored as {filename} using Windows DPAPI.")
            except (ProviderFailure, httpx.HTTPError, ValueError, OSError, sqlite3.Error,
                    subprocess.SubprocessError, SystemExit, KeyboardInterrupt):
                record("stopped", **attempt)
                try:
                    check_reservation(allowed)
                    matches = [item.id for item in provider.list_keys(spaces[allowed]) if item.name == name]
                    record("reconcile_candidates", **attempt, key_ids=matches)
                except (ProviderFailure, OSError, sqlite3.Error, SystemExit):
                    record("reconcile_unconfirmed", **attempt)
                raise SystemExit("Batch stopped. Reconcile the exact attempt in the receipt before retrying.") from None

try:
    for project in (a, b):
        check_reservation(project)

    if mode == "materialize":
        with closing(GeniffyProvisioning(personal_key())) as provider:
            for project in (a, b):
                check_reservation(project)
                provider.materialize_space(spaces[project], external_id=f"memora-bootstrap-{project}")
                print(f"Bootstrap accepted: {project} -> {spaces[project]}")
    elif mode == "validate":
        seen = set()
        for label, allowed, denied in assignments:
            validate_key(label, prompt_key(label), allowed, denied, seen)
            print(f"PASS {label}: assigned-space read succeeded and the other demo space was denied.")
    else:
        issue_keys()
except (httpx.HTTPError, ValueError, ProviderFailure, sqlite3.Error, OSError, subprocess.SubprocessError):
    raise SystemExit("Operator check failed. Verify the Personal account and reservations before retrying.") from None
'@
```

### Materialize or validate separately

Use `materialize` only when either approved space still needs the bootstrap note. Skip it if both spaces are already materialized.

```powershell
& $python -B -c $operator materialize $db $workspaceId $projectA $projectB
if ($LASTEXITCODE -ne 0) { throw 'Space preparation failed. Do not issue keys.' }
```

Use `validate` to recheck previously issued keys at private prompts. It makes no issuance requests and requires four passes. [Geniffy error contract](https://docs.geniffy.com/errors)

```powershell
& $python -B -c $operator validate $db $workspaceId $projectA $projectB
if ($LASTEXITCODE -ne 0) { throw 'Restricted key validation failed. Do not start the demo.' }
```

### Issue and hand off the four keys

Wait for separate approval to run `issue`. A successful run sends four sequential issuance requests with a fresh `memora-<project UUID>-<attempt UUID>` name per key and a common UTC expiry **24 hours** after batch preparation. The script checks the returned key ID, exact name and space, and confirmed expiry. Each key must then pass the same identity, assigned-space, and cross-space checks as `validate` before storage. Missing or mismatched expiry stops the batch. [Geniffy key issuance and expiry](https://docs.geniffy.com/api/keys)

| Role | Protected file | Assigned project | Negative scope test |
|---|---|---|---|
| Backend A | `backend-a.dpapi` | A | B |
| Backend B | `backend-b.dpapi` | B | A |
| Codex A | `codex-a.dpapi` | A | B |
| Claude Code A | `claude-code-a.dpapi` | A | B |

Run the following as your normal Windows user in the PowerShell 7 operator terminal. It creates `%LOCALAPPDATA%\MEMORA-hackathon-credentials` and gives the current Windows user the only explicit access rule, inherited by files it creates. If the directory already exists, review the previous batch and use the cleanup procedure before starting another one.

```powershell
$credentialDir = Join-Path $local 'MEMORA-hackathon-credentials'
if (Test-Path -LiteralPath $credentialDir) { throw 'Credential directory already exists. Reconcile any previous batch first.' }
New-Item -ItemType Directory -Path $credentialDir -ErrorAction Stop | Out-Null
$sid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User
$acl = [System.Security.AccessControl.DirectorySecurity]::new()
$acl.SetAccessRuleProtection($true, $false)
$rule = [System.Security.AccessControl.FileSystemAccessRule]::new(
    $sid, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow'
)
$acl.SetAccessRule($rule)
Set-Acl -LiteralPath $credentialDir -AclObject $acl -ErrorAction Stop
$env:MEMORA_HACKATHON_PWSH = (Resolve-Path -LiteralPath (Join-Path $PSHOME 'pwsh.exe') -ErrorAction Stop).ProviderPath
try {
    & $python -B -c $operator issue $db $workspaceId $projectA $projectB
    if ($LASTEXITCODE -ne 0) { throw 'Issuance did not complete. Reconcile the receipt before any retry.' }
} finally {
    Remove-Item Env:MEMORA_HACKATHON_PWSH -ErrorAction SilentlyContinue
}
```

The script checks that PowerShell can protect a synthetic value before asking for the Personal key. The Personal key goes only to the in-memory Geniffy client. The operator passes each validated restricted key over a private **stdin pipe** to PowerShell, which encrypts it with `ConvertFrom-SecureString` using Windows DPAPI. The child returns only ciphertext through a captured pipe. The script writes that ciphertext to a new file and refuses to overwrite an existing file. DPAPI protects these files for the current Windows user profile. Keep the files on the issuing machine and use the same Windows account to run the backend and agents. No credential values are displayed, copied to the clipboard, or passed in command-line arguments. Require four `PASS` lines before loading the files. [PowerShell DPAPI protection](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.security/convertfrom-securestring?view=powershell-7.5)

### Reconcile a stopped or interrupted batch

Before every issuance request the script flushes the label, exact attempt name, assigned space, and requested expiry to a **non-secret receipt** under `%LOCALAPPDATA%`, outside the repository and disposable database directory. The filename is `MEMORA-hackathon-issuance-<sorted project UUID hex pair>.jsonl`. Successful responses add the key ID, actual expiry, and request ID when available. A successful DPAPI write adds `handed_off` and the protected filename. The same project pair cannot launch another batch while that receipt exists.

If the script stops, use the receipt to inspect the exact named key in the verified Personal account and exact space. The script attempts a read-only listing on handled issuance or handoff errors, and records candidate IDs when available. If the response was lost, the process was interrupted, or the listing is empty or ambiguous, **do not retry issuance**. A successful listing cannot recover a one-time secret, and an empty listing can be inconclusive. Use the request ID or ask Geniffy support when needed. For any confirmed key that cannot be used, revoke its exact ID in that space and verify the result. Before starting a fresh four-key batch, account for all prior attempts, confirm any previously created keys from that batch are revoked, and archive the receipt under a different filename. Retain the evidence for cleanup. [Geniffy key listing and revocation](https://docs.geniffy.com/api/keys)

## 3. Start memory access and connect the agents

After all four handoffs pass, repeat the common path block and define this function in each backend or agent terminal. Run each terminal under the same Windows account on the issuing machine. The function returns a `SecureString`. The restricted keys briefly exist as plaintext in launcher memory during conversion and are passed in plaintext through process environment variables. FastAPI, Codex, and Claude Code can retain their loaded keys in process memory and environment variables for the life of their sessions. On normal exit, the launcher’s `finally` block clears its environment variables and disposes of its `SecureString` objects. Forced termination can prevent that cleanup from running.

```powershell
function Get-MemoraRestrictedKey {
    param([Parameter(Mandatory)][ValidateSet('backend-a','backend-b','codex-a','claude-code-a')][string]$Role)
    $directory = Get-Item -LiteralPath (Join-Path $local 'MEMORA-hackathon-credentials') -Force -ErrorAction Stop
    if (-not $directory.PSIsContainer -or ($directory.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'The credential directory must be a real directory.'
    }
    foreach ($name in 'backend-a','backend-b','codex-a','claude-code-a') {
        $entry = Get-Item -LiteralPath (Join-Path $directory.FullName "$name.dpapi") -Force -ErrorAction Stop
        if ($entry.PSIsContainer -or ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $entry.LinkType -eq 'HardLink') {
            throw 'Unexpected protected credential path.'
        }
    }
    $blob = Get-Content -LiteralPath (Join-Path $directory.FullName "$Role.dpapi") -Raw -ErrorAction Stop
    if ($blob -cnotmatch '\A(?:[0-9A-Fa-f]{2}){32,}\z') { throw 'Invalid DPAPI credential format.' }
    ConvertTo-SecureString -String $blob -ErrorAction Stop
}
```

Return to the backend terminal from section 1. FastAPI validates the server-side session and the exact workspace membership and project reservation before provider access, including cached reads. An archived project, missing membership, or mismatched reservation blocks access. The runtime uses only restricted project keys and refuses caller-controlled provider settings.

```powershell
$projectA = ([guid]'59c1bba22c3f4f80bde1e82f6b425bcb').ToString()
$projectB = ([guid]'6b4aceaf724540ec8707d0e8f44044c0').ToString()
if ($projectA -eq $projectB) { throw 'Project UUIDs must be distinct.' }
$aKey = $null
$bKey = $null
try {
    $aKey = Get-MemoraRestrictedKey -Role backend-a
    $bKey = Get-MemoraRestrictedKey -Role backend-b
    $keys = @{
        $projectA = ConvertFrom-SecureString $aKey -AsPlainText
        $projectB = ConvertFrom-SecureString $bKey -AsPlainText
    }
    $env:MEMORA_HACKATHON_PROJECT_KEYS_JSON = $keys | ConvertTo-Json -Compress
    Remove-Variable keys
    & $python -B -m uvicorn backend.app.main:app --host 127.0.0.1 --port 18081 --no-proxy-headers
} finally {
    Remove-Item Env:MEMORA_HACKATHON_PROJECT_KEYS_JSON -ErrorAction SilentlyContinue
    if ($aKey) { $aKey.Dispose() }
    if ($bKey) { $bKey.Dispose() }
}
```

For Codex, configure the remote server `https://api.geniffy.com/mcp` with `bearer_token_env_var = "MEMORA_CODEX_PROJECT_A_KEY"`. For Claude Code, use the same remote URL with `Authorization: Bearer ${MEMORA_CLAUDE_PROJECT_A_KEY}` in a private MCP config that expands environment variables. Use two dedicated terminals and keep existing team integrations disabled in both demo sessions. The config files hold variable names only. Use native `remember` and `search` explicitly. Automatic background behavior requires separately configured agent hooks. [Geniffy Codex setup](https://docs.geniffy.com/mcp/codex) · [Claude Code MCP configuration](https://code.claude.com/docs/en/mcp)

In the Codex terminal, after defining `Get-MemoraRestrictedKey`:

```powershell
$key = Get-MemoraRestrictedKey -Role codex-a
try {
    $env:MEMORA_CODEX_PROJECT_A_KEY = ConvertFrom-SecureString -SecureString $key -AsPlainText
    & codex
} finally {
    Remove-Item Env:MEMORA_CODEX_PROJECT_A_KEY -ErrorAction SilentlyContinue
    $key.Dispose()
}
```

In the Claude Code terminal, after defining the same function:

```powershell
$key = Get-MemoraRestrictedKey -Role claude-code-a
try {
    $env:MEMORA_CLAUDE_PROJECT_A_KEY = ConvertFrom-SecureString -SecureString $key -AsPlainText
    & claude
} finally {
    Remove-Item Env:MEMORA_CLAUDE_PROJECT_A_KEY -ErrorAction SilentlyContinue
    $key.Dispose()
}
```

Native MCP calls Geniffy directly and follows the key's scope. MEMORA membership removal does not revoke a native MCP key. Revoke an agent's exact key ID in Project A in the verified Personal account, close its session, and remove its environment variable and demo MCP entry.

Demo sequence:

1. Save a note in MEMORA and confirm Geniffy accepts it. The saved result shows its current learning status.
2. Have Codex save a synthetic handoff in Project A. In a fresh Claude Code session, use native search to retrieve its exact fact without supplying the fact in the prompt. Search for the same fact on Project A's MEMORA project page.
3. Search Project B for the same fact. It should be absent. Sign in as a user outside the workspace and verify Project A's memory routes deny access. If Geniffy is still learning, wait and retry recall. A successful save alone is not evidence of learned retrieval.

## 4. Offline verification

Use a fresh terminal with the common path block and the empty Vite directory. Install Chromium with `npx playwright install chromium` from `frontend/` if the browser is missing. The Playwright local backend uses a disposable database and a transport that rejects provider calls. The new workspace browser test exercises the panel using intercepted API responses. The Python integration tests exercise the real API and authorization with synthetic provider responses.

```powershell
Remove-Item Env:MEMORA_LIVE_UI,Env:GENIFFY_API_KEY,Env:MEMORA_HACKATHON_DEMO,Env:MEMORA_HACKATHON_PROJECT_KEYS_JSON,Env:MEMORA_GENIFFY_OPERATOR_KEY,Env:MEMORA_VAULT_WORKER_TOKEN,Env:MEMORA_WEB_DIST,Env:MEMORA_INVITATION_FROM,Env:MEMORA_RESEND_API_KEY -ErrorAction SilentlyContinue
$env:MEMORA_PROFILE = 'demo'
$env:DATABASE_URL = 'sqlite:///:memory:'
$env:MEMORA_VITE_EMPTY_ENV_DIR = (Resolve-Path -LiteralPath $viteEnv -ErrorAction Stop).ProviderPath
$env:MEMORA_TEST_LOCAL_BACKEND = '1'
$env:MEMORA_TEST_PYTHON = $python

& $python -B -m pytest backend/tests demo -q -p no:cacheprovider
if ($LASTEXITCODE -ne 0) { throw 'Python tests failed.' }
npm run check
if ($LASTEXITCODE -ne 0) { throw 'Node syntax check failed.' }
npm --prefix frontend run check
if ($LASTEXITCODE -ne 0) { throw 'TypeScript check failed.' }
npm --prefix frontend run build
if ($LASTEXITCODE -ne 0) { throw 'Production build failed.' }
npm --prefix frontend test
if ($LASTEXITCODE -ne 0) { throw 'Browser tests failed.' }
```

## 5. Revoke keys and reset the local database

Stop FastAPI, Vite, and the agent sessions. Revoke the two backend and two agent keys in the verified Personal account using the recorded IDs and assigned spaces. A new local database generates new project UUIDs. Resetting local files leaves the existing synthetic spaces in Geniffy.

After **confirmed revocation** and reconciliation of any uncertain attempts, repeat the common path block under the issuing Windows account. Delete the four protected files with the following command. It validates every existing entry before the first deletion, including after a partial batch. Keep the non-secret receipt separately for the revocation record.

```powershell
$credentialDir = Join-Path $local 'MEMORA-hackathon-credentials'
$directory = Get-Item -LiteralPath $credentialDir -Force -ErrorAction Stop
if (-not $directory.PSIsContainer -or ($directory.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
    throw 'The credential directory must be a real directory.'
}
$allowedNames = @('backend-a.dpapi', 'backend-b.dpapi', 'codex-a.dpapi', 'claude-code-a.dpapi')
$files = @(Get-ChildItem -LiteralPath $directory.FullName -Force -ErrorAction Stop)
foreach ($entry in $files) {
    if ($entry.Name -notin $allowedNames -or $entry.PSIsContainer -or
        ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $entry.LinkType -eq 'HardLink') {
        throw "Unexpected credential entry. Nothing was deleted: $($entry.FullName)"
    }
}
if ((Read-Host 'Confirm provider revocation and reconciliation [type REVOKED]') -cne 'REVOKED') {
    throw 'Credential cleanup cancelled.'
}
foreach ($entry in $files) { Remove-Item -LiteralPath $entry.FullName -ErrorAction Stop }
Remove-Item -LiteralPath $directory.FullName -ErrorAction Stop
Remove-Item Env:MEMORA_HACKATHON_PROJECT_KEYS_JSON,Env:MEMORA_CODEX_PROJECT_A_KEY,Env:MEMORA_CLAUDE_PROJECT_A_KEY -ErrorAction SilentlyContinue
```

The separate database reset below validates the whole disposable database directory before the first deletion and removes only recognized paths.

```powershell
$rootItem = Get-Item -LiteralPath $root -Force -ErrorAction Stop
if (-not $rootItem.PSIsContainer -or ($rootItem.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
    throw 'The demo root must be a real directory.'
}
$allowedFiles = @('workspace.sqlite3', 'workspace.sqlite3-wal', 'workspace.sqlite3-shm', 'workspace.sqlite3-journal')
$files = @()
$envDirectory = $null
foreach ($item in (Get-ChildItem -LiteralPath $root -Force -ErrorAction Stop)) {
    if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $item.LinkType -eq 'HardLink') {
        throw "Linked path found. Nothing was deleted: $($item.FullName)"
    }
    if ($item.PSIsContainer -and $item.Name -eq 'vite-env') {
        if (@(Get-ChildItem -LiteralPath $item.FullName -Force -ErrorAction Stop).Count) {
            throw 'The Vite environment directory is not empty. Nothing was deleted.'
        }
        $envDirectory = $item.FullName
    } elseif (-not $item.PSIsContainer -and $item.Name -in $allowedFiles) {
        $files += $item.FullName
    } else {
        throw "Unexpected reset target. Nothing was deleted: $($item.FullName)"
    }
}
foreach ($file in $files) { Remove-Item -LiteralPath $file -ErrorAction Stop }
if ($envDirectory) { Remove-Item -LiteralPath $envDirectory -ErrorAction Stop }
Remove-Item -LiteralPath $root -ErrorAction Stop
Remove-Item Env:DATABASE_URL,Env:MEMORA_HACKATHON_PROJECT_KEYS_JSON,Env:MEMORA_HACKATHON_DEMO,Env:MEMORA_CODEX_PROJECT_A_KEY,Env:MEMORA_CLAUDE_PROJECT_A_KEY -ErrorAction SilentlyContinue
```
