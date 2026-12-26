function Read-MemoraNeonSettings {
    param([string[]]$Names)

    try {
        $file = Get-Item -LiteralPath (Join-Path (Split-Path -Parent $PSScriptRoot) '.env.local') -Force -ErrorAction Stop
        if ($file.PSIsContainer -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Invalid settings file.' }
        $lines = [IO.File]::ReadAllLines($file.FullName)
    } catch {
        throw 'Could not read the protected .env.local file.'
    }
    $settings = @{}
    foreach ($name in $Names) {
        $entries = @($lines.Where({ $_.StartsWith("$name=", [StringComparison]::Ordinal) }))
        if ($entries.Count -ne 1 -or $entries[0].Length -le $name.Length + 1) {
            throw "Set exactly one nonempty $name entry in .env.local."
        }
        $settings[$name] = $entries[0].Substring($name.Length + 1)
    }
    return $settings
}

function Assert-MemoraNeonUrl {
    param([string]$Url, [string]$ApprovedHost, [string]$DatabaseName, [string]$Role)

    $uri = $null
    if ($DatabaseName -cnotmatch '^[a-z_][a-z0-9_]*$' -or
        $ApprovedHost -cnotmatch '^ep-[a-z0-9-]+(?:\.[a-z0-9-]+)+\.neon\.tech$' -or $ApprovedHost -match '-pooler\.' -or
        $Url -match '\s' -or ![uri]::TryCreate($Url, [UriKind]::Absolute, [ref]$uri) -or
        $uri.Scheme -cnotin @('postgresql', 'postgresql+psycopg') -or $uri.Host -cne $ApprovedHost -or
        $uri.AbsolutePath -cne "/$DatabaseName" -or $uri.Fragment -or $uri.Port -notin @(-1, 5432) -or
        $uri.UserInfo -cnotmatch '^[^:]+:.+$' -or ($Role -and ($uri.UserInfo -csplit ':', 2)[0] -cne $Role)) {
        throw 'The database URL must match the approved direct Neon endpoint, database and login.'
    }
    $options = @($uri.Query.TrimStart('?') -csplit '&')
    if ($options.Count -ne 3 -or $options -cnotcontains 'sslmode=verify-full' -or
        $options -cnotcontains 'sslrootcert=system' -or $options -cnotcontains 'channel_binding=require') {
        throw 'Set sslmode=verify-full, sslrootcert=system and channel_binding=require in the database URL.'
    }
    foreach ($name in @('PGSERVICE', 'PGHOSTADDR', 'PGOPTIONS')) {
        if ([Environment]::GetEnvironmentVariable($name, 'Process')) { throw "Unset $name before connecting to Neon." }
    }
}

function Read-MemoraProtectedKey {
    param([string]$RunName, [ValidateSet('project-store-key', 'mcp-signing-key')] [string]$Name)

    try {
        $path = Join-Path $env:LOCALAPPDATA "MEMORA\local-docker\$RunName\$Name.dpapi"
        $secret = ConvertTo-SecureString ([IO.File]::ReadAllText($path)) -ErrorAction Stop
        try { return [Net.NetworkCredential]::new('', $secret).Password }
        finally { $secret.Dispose() }
    } catch {
        throw "Could not load the existing protected $Name."
    }
}
