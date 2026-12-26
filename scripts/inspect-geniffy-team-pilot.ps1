#Requires -Version 7.5

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$VerbosePreference = 'SilentlyContinue'
$DebugPreference = 'SilentlyContinue'

$spaces = @(
    'memora-wp-dbbd83c0bb5546408a921a9acc25431c'
    'memora-wp-c46f6f8a66e54186ab0525eaa6a9cb8e'
)

function Read-GeniffyPilot {
    param(
        [ValidateSet('Identity', 'Profile', 'Sources', 'Marker', 'Files', 'Keys')]
        [string]$Resource,
        [string]$Space,
        [string]$Marker
    )

    $headers = @{ Accept = 'application/json' }
    if ($Resource -ne 'Identity') {
        if ($Space -cnotin $spaces) { throw 'Unexpected space.' }
        $headers['X-Geniffy-Space'] = $Space
    }
    $path = switch ($Resource) {
        Identity { '/v1/me' }
        Profile  { "/v1/spaces/$Space" }
        Sources  { "/v1/sources?space=$Space&limit=2" }
        Marker   { "/v1/sources?space=$Space&limit=2&external_id=$([uri]::EscapeDataString($Marker))" }
        Files    { "/v1/files?space=$Space&limit=1" }
        Keys     { "/v1/keys?space=$Space" }
    }

    try {
        $response = Invoke-WebRequest -Uri "https://api.geniffy.com$path" -Method Get `
            -Headers $headers -Authentication Bearer -Token $token -NoProxy -MaximumRedirection 0 `
            -ConnectionTimeoutSeconds 5 -OperationTimeoutSeconds 15 -SkipHttpErrorCheck
        $data = $null
        try {
            $parsed = $response.Content | ConvertFrom-Json -AsHashtable -DateKind String
            if ($parsed -is [System.Collections.IDictionary]) { $data = $parsed }
        } catch {
            # Never display a raw response or parser exception.
        }
        $code = $data.error.code
        if ($code -cnotin @('bad_key', 'bad_space', 'out_of_scope', 'wrong_key', 'not_found',
                'no_such_route', 'wrong_method', 'rate_limited')) { $code = $null }
        return @{ Status = [int]$response.StatusCode; Code = $code; Data = $data }
    } catch {
        return @{ Status = 0; Code = $null; Data = $null }
    }
}

function Show-ReadStatus($Resource, $Result) {
    $status = if ($Result.Status) { "HTTP $($Result.Status)" } else { 'No usable HTTP response' }
    if ($Result.Code) { $status += " ($($Result.Code))" }
    Write-Output "  $Resource - $status"
}

function Test-NotFound($Result) {
    return ($Result.Status -eq 404 -and $Result.Code -ceq 'not_found')
}

function Get-InventoryCount($Result, $Field) {
    if (Test-NotFound $Result) { return 0L }
    if ($Result.Status -ne 200 -or $Result.Data.total -isnot [long] -or
        $Result.Data[$Field] -isnot [array] -or $Result.Data.total -lt $Result.Data[$Field].Count) {
        return $null
    }
    return $Result.Data.total
}

$token = $null
$allConclusive = $true
try {
    Write-Host 'Use the same operator key created in the team_nova Team dashboard.'
    $token = Read-Host 'Team operator key' -AsSecureString
    if ($token.Length -eq 0) { throw 'Missing key.' }

    $identity = Read-GeniffyPilot Identity
    Show-ReadStatus 'Team identity' $identity
    if ($identity.Status -ne 200 -or $identity.Data.memory -cne 'team' -or
        ($identity.Data.Contains('limited') -and ($identity.Data.limited -isnot [bool] -or $identity.Data.limited))) {
        Write-Output 'Stopped because Geniffy did not confirm an unrestricted Team key.'
        exit 1
    }

    foreach ($space in $spaces) {
        $uuid = [guid]::ParseExact($space.Substring(10), 'N')
        $expectedMarker = "memora-bootstrap-$uuid"
        Write-Output "`n$space"

        $profile = Read-GeniffyPilot Profile $space
        $sources = Read-GeniffyPilot Sources $space
        $marker = Read-GeniffyPilot Marker $space $expectedMarker
        $files = Read-GeniffyPilot Files $space
        $keys = Read-GeniffyPilot Keys $space
        Show-ReadStatus 'Profile' $profile
        Show-ReadStatus 'Sources' $sources
        Show-ReadStatus 'Bootstrap marker lookup' $marker
        Show-ReadStatus 'Files' $files
        Show-ReadStatus 'Key metadata' $keys

        $sourceCount = Get-InventoryCount $sources 'sources'
        $fileCount = Get-InventoryCount $files 'files'
        $markerCount = Get-InventoryCount $marker 'sources'
        $markerState = if ($markerCount -eq 0) {
            'missing'
        } elseif ($markerCount -eq 1 -and $marker.Data.sources.Count -eq 1 -and $null -eq $marker.Data.next -and
            $marker.Data.sources[0].external_id -ceq $expectedMarker -and
            $marker.Data.sources[0].title -ceq 'MEMORA disposable Team pilot') {
            'verified'
        } elseif ($null -ne $markerCount) {
            'unexpected response or marker mismatch'
        } else {
            'unknown'
        }

        $keyRows = @()
        $keysKnown = Test-NotFound $keys
        if ($keys.Status -eq 200 -and $keys.Data.keys -is [array] -and $null -eq $keys.Data.next) {
            $keyRows = @($keys.Data.keys | Where-Object { $_.space -ceq $space -and $_.id -is [long] -and $_.id -gt 0 })
            $keysKnown = $keyRows.Count -eq $keys.Data.keys.Count
        }
        $keySummary = if (-not $keysKnown) { 'unknown or incomplete' } elseif ($keyRows.Count -eq 0) {
            'none listed'
        } else {
            'IDs ' + ($keyRows.id -join ', ') + ' (listing alone does not establish active or revoked status)'
        }

        $hasProfile = $profile.Status -eq 200 -and $profile.Data.space -ceq $space -and
            ($profile.Data.name -or $profile.Data.about -or $profile.Data.timezone -or $profile.Data.date_order)
        # A blank profile response may be a default for a name with no stored data.
        # Key metadata alone can outlive use of the key and does not prove memory exists.
        $state = if ($markerState -eq 'verified' -or $sourceCount -gt 0 -or $fileCount -gt 0 -or $hasProfile) {
            'present (stored data found)'
        } elseif ((Test-NotFound $profile) -and $sourceCount -eq 0 -and $fileCount -eq 0 -and
            $markerState -eq 'missing' -and $keysKnown -and $keyRows.Count -eq 0) {
            'absent (profile not found and scoped inventories empty)'
        } else {
            $allConclusive = $false
            'unconfirmed (inspect the exact ID in the Geniffy Spaces view)'
        }
        if ($null -eq $sourceCount -or $null -eq $fileCount -or -not $keysKnown -or
            $markerState -notin @('verified', 'missing')) { $allConclusive = $false }

        Write-Output "  Space:  $state"
        Write-Output "  Marker: $markerState ($expectedMarker)"
        Write-Output "  Sources: $($sourceCount ?? 'unknown')"
        Write-Output "  Files:   $($fileCount ?? 'unknown')"
        Write-Output "  Keys:    $keySummary"
    }
} catch {
    Write-Output 'Diagnostic stopped. Review the status lines above.'
    exit 1
} finally {
    if ($token) { $token.Dispose() }
}

if (-not $allConclusive) { exit 1 }
exit 0
