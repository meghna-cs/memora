#Requires -Version 7.4
[CmdletBinding()]
param(
    [ValidatePattern('^memora-tls-smoke-[a-f0-9]{10}$')]
    [string]$RunName = 'memora-tls-smoke-c15c80cdbe',
    [switch]$ImportWorkerEnvironment,
    [switch]$Activate,
    [switch]$RestartWeb,
    [switch]$ProtectSettings
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$repo = Split-Path -Parent $PSScriptRoot
$settings = Join-Path $repo '.env.local'
$names = @('GENIFFY_MASTER_API_KEY', 'MEMORA_GENIFFY_MASTER_KEY_SHA256', 'MEMORA_GENIFFY_ACCOUNT_PROBE_SPACE')
$allowed = $names + @('MEMORA_MANAGED_GENIFFY_BINDING', 'MEMORA_STAGING_DATABASE_ID')
$values = @{}
$clientOptions = @('--host', 'npipe:////./pipe/docker_engine')
$failure = 'Local worker settings could not be read from .env.local.'

try {
    if (@($ImportWorkerEnvironment, $Activate, $RestartWeb, $ProtectSettings).Where({ $_ }).Count -gt 1) {
        $failure = 'Choose one operation. Import the settings before activating the worker.'
        throw $failure
    }
    if ($RestartWeb) {
        $failure = 'The local web container could not restart with its protected project-store key.'
        $webName = "$RunName-web"
        $entry = docker @clientOptions inspect --format '{{json .Config.Cmd}}' $webName
        if ($LASTEXITCODE -or $entry -cnotmatch 'mkfifo' -or $entry -cnotmatch '/run/memora-key/bootstrap') {
            throw 'The existing web container does not support protected key reload.'
        }
        $path = Join-Path $env:LOCALAPPDATA "MEMORA\local-docker\$RunName\project-store-key.dpapi"
        $secret = ConvertTo-SecureString ([IO.File]::ReadAllText($path))
        $signingSecret = $null
        try {
            if ($entry -cmatch 'MEMORA_MCP_SIGNING_KEY') {
                $signingPath = Join-Path (Split-Path -Parent $path) 'mcp-signing-key.dpapi'
                $signingSecret = ConvertTo-SecureString ([IO.File]::ReadAllText($signingPath))
            }
            docker @clientOptions restart $webName | Out-Null
            if ($LASTEXITCODE) { throw 'Could not restart the local web container.' }
            foreach ($i in 1..20) {
                docker @clientOptions exec $webName test -p /run/memora-key/bootstrap 2>$null
                if (!$LASTEXITCODE) {
                    $payload = [Net.NetworkCredential]::new('', $secret).Password
                    if ($signingSecret) { $payload += "`n" + [Net.NetworkCredential]::new('', $signingSecret).Password }
                    $payload |
                        docker @clientOptions exec -i $webName sh -ec 'tr -d "\r" > /run/memora-key/bootstrap'
                    if ($LASTEXITCODE) { throw 'Web key reload failed.' }
                    Write-Host 'Local web container restarted and the protected project-store key was reloaded.'
                    return
                }
                Start-Sleep -Milliseconds 500
            }
            throw 'The web secret input pipe did not become available.'
        } finally {
            $payload = $null
            $secret.Dispose()
            if ($signingSecret) { $signingSecret.Dispose() }
        }
    }
    $file = Get-Item -LiteralPath $settings -Force
    if ($file.PSIsContainer -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Local settings must be a regular file.'
    }
    $lines = [IO.File]::ReadAllLines($file.FullName)
    foreach ($line in $lines) {
        if ($line -match '^([A-Z0-9_]+)=(.*)$' -and $Matches[1] -cin $allowed) {
            if ($values.ContainsKey($Matches[1])) {
                $failure = "Duplicate setting in .env.local: $($Matches[1])."
                throw $failure
            }
            $values[$Matches[1]] = $Matches[2]
        }
    }
    if ($ProtectSettings -or $Activate -or $ImportWorkerEnvironment) {
        $failure = 'Could not apply and verify restrictive Windows permissions on .env.local.'
        $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User
        $acl = [Security.AccessControl.FileSecurity]::new()
        $acl.SetOwner($sid)
        $acl.SetAccessRuleProtection($true, $false)
        $principals = @($sid, [Security.Principal.SecurityIdentifier]::new('S-1-5-18'),
                         [Security.Principal.SecurityIdentifier]::new('S-1-5-32-544'))
        foreach ($principal in $principals) {
            $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($principal, 'FullControl', 'Allow'))
        }
        $savedAcl = Get-Acl -LiteralPath $settings
        $sections = [Security.AccessControl.AccessControlSections]::Owner -bor
                    [Security.AccessControl.AccessControlSections]::Access
        $expectedAcl = $acl.GetSecurityDescriptorSddlForm($sections)
        if ($savedAcl.GetSecurityDescriptorSddlForm($sections) -cne $expectedAcl) {
            Set-Acl -LiteralPath $settings -AclObject $acl
            $savedAcl = Get-Acl -LiteralPath $settings
        }
        if ($savedAcl.GetSecurityDescriptorSddlForm($sections) -cne $expectedAcl) {
            throw $failure
        }
        if ($ProtectSettings) {
            Write-Host 'Local settings are protected for the current Windows user, System and administrators.'
            return
        }
    }
    if ($ImportWorkerEnvironment) {
        $missing = @($names | Where-Object { ![Environment]::GetEnvironmentVariable($_, 'Process') })
        if ($missing.Count) {
            $failure = "Missing process environment variables: $($missing -join ', '). Run this script in the original worker PowerShell terminal."
            throw $failure
        }
        foreach ($name in $names) {
            if (!$values.ContainsKey($name)) {
                $failure = "Missing $name assignment in .env.local. Add an empty assignment before importing."
                throw $failure
            }
            $configured = [Environment]::GetEnvironmentVariable($name, 'Process')
            if ($values[$name] -and $values[$name] -cne $configured) {
                $failure = "The existing $name assignment in .env.local differs from the process value. Import refused to overwrite it."
                throw $failure
            }
            $values[$name] = $configured
        }
    }
    $formats = [ordered]@{
        GENIFFY_MASTER_API_KEY = '\Agnf_live_[A-Za-z0-9_-]{1,240}\z'
        MEMORA_GENIFFY_MASTER_KEY_SHA256 = '\A[a-fA-F0-9]{64}\z'
        MEMORA_GENIFFY_ACCOUNT_PROBE_SPACE = '\Amemora-(wp|control)-[a-f0-9]{32}\z'
    }
    $validationNames = if ($Activate -and !$values[$names[1]] -and !$values[$names[2]]) { @($names[0]) } else { $names }
    foreach ($name in $validationNames) {
        if (!$values[$name]) {
            $failure = "Missing $name in .env.local. Import from the original worker PowerShell terminal first."
            throw $failure
        }
        if ($values[$name] -cnotmatch $formats[$name]) {
            $failure = "$name has an invalid format. Check the original approved value for quotes or whitespace."
            throw $failure
        }
    }
    if ($values[$names[1]]) {
        $failure = 'The master key does not match the independently approved SHA-256 fingerprint.'
        $keyBytes = [Text.Encoding]::ASCII.GetBytes($values['GENIFFY_MASTER_API_KEY'])
        try { $digest = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($keyBytes)) }
        finally { [Array]::Clear($keyBytes) }
        if ($digest -ine $values[$names[1]]) { throw $failure }
    }

    if ($ImportWorkerEnvironment) {
        $failure = 'Could not write the settings to the protected .env.local file.'
        $updated = foreach ($line in $lines) {
            if ($line -match '^([A-Z0-9_]+)=' -and $Matches[1] -cin $names) {
                $name = $Matches[1]
                "$name=$($values[$name])"
            } else { $line }
        }
        [IO.File]::WriteAllLines($file.FullName, [string[]]$updated)
        Write-Host 'Saved the worker-only settings in the private local configuration.'
    }
    if (!$Activate) { return }

    $failure = 'The local managed binding and database marker must be valid UUIDs.'
    $binding = ([guid]::Parse($values['MEMORA_MANAGED_GENIFFY_BINDING'])).ToString('D')
    $databaseId = ([guid]::Parse($values['MEMORA_STAGING_DATABASE_ID'])).ToString('D')
    $failure = 'The verified disposable PostgreSQL container is required.'
    $topology = docker @clientOptions inspect --format '{{.State.Running}}|{{.HostConfig.NetworkMode}}|{{json .HostConfig.Tmpfs}}|{{json .HostConfig.PortBindings}}' "$RunName-pg"
    if ($LASTEXITCODE -or $topology -cne "true|$RunName-net|{""/var/lib/postgresql/data"":""""}|{}") {
        throw 'The verified disposable PostgreSQL container is required.'
    }
    $failure = 'The local web enrollment and encrypted store must match.'
    $web = docker @clientOptions inspect --format '{{range .Config.Env}}{{if or (eq (index (split . "=") 0) "MEMORA_MANAGED_GENIFFY_BINDING") (eq (index (split . "=") 0) "MEMORA_WORKSPACE_MEMORY_STORE")}}{{println .}}{{end}}{{end}}' "$RunName-web"
    if ($LASTEXITCODE -or $web -cnotcontains "MEMORA_MANAGED_GENIFFY_BINDING=$binding" -or
        $web -cnotcontains 'MEMORA_WORKSPACE_MEMORY_STORE=postgres-encrypted') { throw 'The local web enrollment and store must match.' }
    $failure = 'The restricted worker certificate volume is missing.'
    $null = docker @clientOptions volume inspect --format '{{.Name}}' "$RunName-worker-tls"
    if ($LASTEXITCODE) { throw 'The restricted worker certificate volume is missing.' }

    $failure = 'Could not load the local project-store key using the current Windows profile.'
    foreach ($name in $names) {
        if (!$values.ContainsKey($name)) { $values[$name] = '' }
    }
    $dpapi = Join-Path $env:LOCALAPPDATA "MEMORA\local-docker\$RunName\project-store-key.dpapi"
    $protected = ConvertTo-SecureString ([IO.File]::ReadAllText($dpapi))
    try { $values['MEMORA_PROJECT_STORE_KEY'] = [Net.NetworkCredential]::new('', $protected).Password }
    finally { $protected.Dispose() }
    $bootstrap = @'
import json
import os
import sys
from backend.provision_geniffy_worker import main

try:
    configuration = json.load(sys.stdin)
    allowed = {"GENIFFY_MASTER_API_KEY", "MEMORA_GENIFFY_MASTER_KEY_SHA256",
               "MEMORA_GENIFFY_ACCOUNT_PROBE_SPACE", "MEMORA_MANAGED_GENIFFY_BINDING",
               "MEMORA_STAGING_DATABASE_ID", "MEMORA_PROJECT_STORE_KEY"}
    if set(configuration) != allowed:
        raise ValueError()
    env = {**os.environ, **configuration}
    print("Local Geniffy worker starting database and account checks.", flush=True)
except Exception:
    sys.exit("The local worker configuration could not be loaded.")
sys.exit(main(["run-local-queue", "--activate"], env))
'@
    $db = 'postgresql://memora_rollback_web@memora-smoke-pg/memora_smoke?sslmode=verify-full&sslrootcert=/worker-tls/ca.crt&sslcert=/worker-tls/client.crt&sslkey=/worker-tls/client.key'
    $container = @('run', '--rm', '-i', '--pull=never', '--name', "$RunName-geniffy-worker",
        '--network', "$RunName-net", '--mount', "type=volume,source=$RunName-worker-tls,target=/worker-tls,readonly",
        '-e', 'MEMORA_PROFILE=service', '-e', 'MEMORA_LOAD_DOTENV=0', '-e', 'MEMORA_PROVISIONING_ENV=staging',
        '-e', 'MEMORA_LOCAL_AUTO_PROVISION=1', '-e', 'MEMORA_SECRET_STORE=postgres-encrypted',
        '-e', 'MEMORA_STAGING_DATABASE_HOST=memora-smoke-pg', '-e', 'MEMORA_STAGING_DATABASE_NAME=memora_smoke',
        '-e', 'MEMORA_STAGING_DATABASE_ROLE=memora_rollback_web', '-e', "DATABASE_URL=$db",
        'memora-local-account:0012', 'python', '-B', '-c', ($bootstrap -replace '\r\n', "`n"))
    $failure = 'The local provisioning worker stopped. Check its sanitized output above.'
    $values | ConvertTo-Json -Compress | docker @clientOptions @container
    if ($LASTEXITCODE) { throw 'The provisioning worker stopped.' }
} catch {
    [Console]::Error.WriteLine("Local worker setup stopped. $failure")
    exit 1
} finally {
    $values.Clear()
    $configured = $lines = $updated = $null
}
