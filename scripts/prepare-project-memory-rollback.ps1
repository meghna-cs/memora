# Prepare a build context only. This script does not build, deploy, or connect to a database.
param([Parameter(Mandatory)][string]$OutputDirectory)

$ErrorActionPreference = 'Stop'
$repository = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$destination = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDirectory)
$release = 'd2d8a9c'
if (Test-Path -LiteralPath $destination) { throw 'Use a new directory for the rollback build context.' }

# Export only the tracked inputs used by the pinned release Dockerfile.
$null = New-Item -ItemType Directory -Path $destination
$archive = Join-Path $destination 'release-source.tar'
git -C $repository archive --format=tar -o $archive $release -- .dockerignore Dockerfile alembic.ini backend/app backend/migrations backend/requirements.txt backend/requirements-postgres.txt frontend/package.json frontend/package-lock.json frontend/index.html frontend/tsconfig.json frontend/vite.config.ts frontend/src
if ($LASTEXITCODE -ne 0) { throw 'The pinned release could not be exported.' }
tar -xf $archive -C $destination
if ($LASTEXITCODE -ne 0) { throw 'The release archive could not be unpacked.' }
Remove-Item -LiteralPath $archive

$revision = 'backend/migrations/versions/0008_project_memory_access.py'
Copy-Item -LiteralPath (Join-Path $repository $revision) -Destination (Join-Path $destination $revision)
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'rollback-app.py') -Destination (Join-Path $destination 'backend/app/rollback.py')

$dockerfile = Join-Path $destination 'Dockerfile'
$contents = [IO.File]::ReadAllText($dockerfile)
$workerCopy = 'COPY backend/provision_geniffy_worker.py ./backend/'
$originalApp = 'backend.app.main:app'
if (!$contents.Contains($workerCopy) -or !$contents.Contains($originalApp)) {
    throw 'The pinned Dockerfile no longer matches the rollback packaging assumptions.'
}
$contents = $contents.Replace($workerCopy, '# No standalone worker in the rollback image.')
$contents = $contents.Replace($originalApp, 'backend.app.rollback:app')
[IO.File]::WriteAllText($dockerfile, $contents)
Write-Output $destination
