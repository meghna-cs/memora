param(
    [Parameter(Mandatory = $true)]
    [ValidateLength(1, 100)]
    [string]$TeammateName
)

$ErrorActionPreference = 'Stop'
$space = 'team_nova'
$expiry = '2026-12-25'
$envPath = Join-Path (Split-Path -Parent $PSScriptRoot) '.env'
$name = $TeammateName.Trim()

if (Test-Path -LiteralPath $envPath) {
    throw 'The root .env already exists. Move it to a private location before running provisioning.'
}
if (-not $name) {
    throw 'Enter a teammate name.'
}

$teamSecret = Read-Host 'Existing Geniffy Team provisioning key' -AsSecureString
$credential = [pscredential]::new('geniffy', $teamSecret)
$stage = 'request'

try {
    $body = @{ space = $space; name = $name; expires_at = $expiry } | ConvertTo-Json -Compress
    $limited = Invoke-RestMethod -Method Post -Uri 'https://api.geniffy.com/v1/keys' `
        -Headers @{ Authorization = 'Bearer ' + $credential.GetNetworkCredential().Password } `
        -ContentType 'application/json' -Body $body -MaximumRedirection 0 -TimeoutSec 30

    $stage = 'response'
    if ($limited.space -cne $space -or $limited.key -cnotmatch '\Agnf_live_[A-Za-z0-9_-]+\z') {
        throw 'Invalid key response.'
    }

    $stage = 'expiry'
    $expiryProperty = $limited.PSObject.Properties['expires_at']
    $expiryMessage = "Requested expiry $expiry was not independently verified because Geniffy omitted expires_at."
    if ($null -ne $expiryProperty) {
        $returnedExpiry = $expiryProperty.Value
        $culture = [Globalization.CultureInfo]::InvariantCulture
        # PowerShell may deserialize an ISO timestamp to a date object.
        if ($returnedExpiry -is [datetime] -or $returnedExpiry -is [datetimeoffset]) {
            $returnedExpiry = $returnedExpiry.ToString('o', $culture)
        }
        if ($returnedExpiry -isnot [string]) {
            throw 'Invalid returned expiry.'
        }
        if ($returnedExpiry -cne $expiry) {
            # A date-only request works through that date in UTC. A timestamp can
            # represent its last second or the exclusive start of the next day.
            $timestampPattern = '\A[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt ][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:[.,](?<fraction>[0-9]+))?)?(?:[Zz]|[+-][0-9]{2}(?::?[0-9]{2})?)?\z'
            $timestamp = [regex]::Match($returnedExpiry, $timestampPattern)
            $fraction = $timestamp.Groups['fraction']
            $wholeSecond = $returnedExpiry
            if ($fraction.Success) {
                # Check the fraction separately so parsing cannot round past midnight.
                $wholeSecond = $returnedExpiry.Remove($fraction.Index - 1, $fraction.Length + 1)
            }
            $parsedExpiry = [datetimeoffset]::MinValue
            $validTimestamp = $timestamp.Success -and [datetimeoffset]::TryParse(
                $wholeSecond, $culture, [Globalization.DateTimeStyles]::AssumeUniversal, [ref]$parsedExpiry
            )
            $requestedDate = [datetime]::ParseExact($expiry, 'yyyy-MM-dd', $culture)
            $cutoff = [datetimeoffset]::new($requestedDate.AddDays(1), [timespan]::Zero)
            $afterCutoff = $parsedExpiry -gt $cutoff -or ($parsedExpiry -eq $cutoff -and $fraction.Value -match '[1-9]')
            if (-not $validTimestamp -or $parsedExpiry -lt $cutoff.AddSeconds(-1) -or $afterCutoff) {
                throw 'Invalid or mismatched returned expiry.'
            }
        }
        $expiryMessage = "Geniffy returned an expiry through $expiry (UTC)."
    }

    $stage = 'save'
    $contents = [Text.Encoding]::UTF8.GetBytes("GENIFFY_API_KEY=$($limited.key)`nGENIFFY_SPACE_ID=$space`n")
    $file = [IO.File]::Open($envPath, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try {
        $file.Write($contents, 0, $contents.Length)
    } finally {
        $file.Dispose()
    }
} catch {
    if ($stage -eq 'request') {
        $status = $_.Exception.Response.StatusCode
        if ($null -ne $status) {
            throw "Geniffy key provisioning failed (HTTP $([int]$status)). Check the team's key list before retrying."
        }
        throw 'Geniffy key provisioning failed. Check the connection and the team key list before retrying.'
    }
    if ($stage -eq 'response') {
        throw 'Geniffy returned an unexpected key response. The key was not saved locally and may still exist in Geniffy. Check the team key list and revoke any unused key before retrying.'
    }
    if ($stage -eq 'expiry') {
        throw "Geniffy returned an expiry that could not be verified as working through $expiry (UTC). The key was not saved locally and may still exist in Geniffy. Check the team key list and revoke any unused key before retrying."
    }
    throw 'The key could not be saved to a new .env. Check the team key list and revoke the unused key before retrying.'
} finally {
    if ($null -ne $contents) {
        [Array]::Clear($contents, 0, $contents.Length)
    }
    $teamSecret.Dispose()
    Remove-Variable credential, limited, contents -ErrorAction SilentlyContinue
}

Write-Output "Saved the restricted $space key to the root .env. $expiryMessage"
