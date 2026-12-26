#Requires -Version 7.4
[CmdletBinding(DefaultParameterSetName = 'Status')]
param(
    [Parameter(ParameterSetName = 'Status', Mandatory)] [switch]$Status,
    [Parameter(ParameterSetName = 'Activate', Mandatory)] [switch]$Activate,
    [Parameter(ParameterSetName = 'Activate')] [switch]$Once,
    [ValidatePattern('^memora-tls-smoke-[a-f0-9]{10}$')]
    [string]$RunName = 'memora-tls-smoke-c15c80cdbe'
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'neon-local-config.ps1')
$repo = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repo '.venv\Scripts\python.exe'
$required = @('MEMORA_WORKER_DATABASE_URL', 'MEMORA_AUTO_DATABASE_ID', 'MEMORA_AUTO_DATABASE_HOST',
              'MEMORA_AUTO_DATABASE_NAME', 'MEMORA_AUTO_DATABASE_ROLE', 'MEMORA_MANAGED_GENIFFY_BINDING')
if ($Activate) {
    $required += @('GENIFFY_MASTER_API_KEY', 'MEMORA_GENIFFY_MASTER_KEY_SHA256', 'MEMORA_GENIFFY_ACCOUNT_PROBE_SPACE')
}
$configuration = Read-MemoraNeonSettings $required
if ($configuration.MEMORA_AUTO_DATABASE_ROLE -cne 'memora_worker') {
    throw 'The remote worker requires the memora_worker login.'
}
Assert-MemoraNeonUrl $configuration.MEMORA_WORKER_DATABASE_URL $configuration.MEMORA_AUTO_DATABASE_HOST `
    $configuration.MEMORA_AUTO_DATABASE_NAME $configuration.MEMORA_AUTO_DATABASE_ROLE
if (!(Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Install the worker requirements in the repository .venv first.' }

$configuration['DATABASE_URL'] = $configuration.MEMORA_WORKER_DATABASE_URL
$configuration.Remove('MEMORA_WORKER_DATABASE_URL')
$configuration += @{
    MEMORA_PROFILE = 'service'
    MEMORA_LOAD_DOTENV = '0'
    MEMORA_PROVISIONING_ENV = 'production'
    MEMORA_AUTO_PROVISION = '1'
    MEMORA_SECRET_STORE = 'postgres-encrypted'
}
$previous = @{}
try {
    if ($Activate) { $configuration['MEMORA_PROJECT_STORE_KEY'] = Read-MemoraProtectedKey $RunName 'project-store-key' }
    foreach ($name in $configuration.Keys) {
        $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        [Environment]::SetEnvironmentVariable($name, $configuration[$name], 'Process')
    }
    [string[]]$workerArguments = if ($Activate) { 'run-queue', '--activate' } else { 'remote-status' }
    if ($Once) { $workerArguments += '--once' }
    Push-Location -LiteralPath $repo
    try {
        & $python -B -m backend.provision_geniffy_worker @workerArguments
        if ($LASTEXITCODE) { throw 'Remote worker command failed. Review the sanitized worker output.' }
    } finally {
        Pop-Location
    }
} finally {
    foreach ($name in $previous.Keys) { [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process') }
    $configuration.Clear()
}
