#Requires -Version 7.5

# Run in a dedicated PowerShell process. This pilot has no application or database dependencies.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$VerbosePreference = 'SilentlyContinue'
$DebugPreference = 'SilentlyContinue'
$keyPattern = '\Agnf_live_[A-Za-z0-9_-]{1,240}\z'
$culture = [Globalization.CultureInfo]::InvariantCulture
$pilots = foreach ($label in 'A', 'B') {
    $id = [guid]::NewGuid()
    @{
        Label = $label
        Space = 'memora-wp-' + $id.ToString('N')
        ExternalId = "memora-bootstrap-$id"
        KeyName = "memora-$id-$([guid]::NewGuid())"
        SourceAttempted = $false
        IssueAttempted = $false
        SourceId = $null
        KeyId = $null
        Key = $null
    }
}

function Invoke-PilotRequest($Step, $Method, $Path, $Key, $Space, $Body) {
    $request = $response = $null
    try {
        # Only the unscoped identity check may run without a generated pilot space.
        if (-not $Space -and ($Method -ne 'GET' -or $Path -ne '/v1/me')) { throw 'Scope required.' }
        if ($Space -and $Space -cnotin $pilots.Space) { throw 'Unexpected scope.' }
        $request = [Net.Http.HttpRequestMessage]::new(
            [Net.Http.HttpMethod]::new($Method), "https://api.geniffy.com$Path")
        $request.Headers.Authorization = [Net.Http.Headers.AuthenticationHeaderValue]::new('Bearer', $Key)
        $request.Headers.Accept.ParseAdd('application/json')
        if ($Space) { $request.Headers.Add('X-Geniffy-Space', $Space) }
        if ($null -ne $Body) {
            $request.Content = [Net.Http.StringContent]::new(
                ($Body | ConvertTo-Json -Compress -Depth 4), [Text.Encoding]::UTF8, 'application/json')
        }
        $response = $client.SendAsync($request).GetAwaiter().GetResult()
        $data = $null
        if ($response.Content.Headers.ContentType.MediaType -ceq 'application/json') {
            try {
                $parsed = $response.Content.ReadAsStringAsync().GetAwaiter().GetResult() |
                    ConvertFrom-Json -AsHashtable -DateKind String
                if ($parsed -is [System.Collections.IDictionary]) { $data = $parsed }
            } catch {
                # A malformed provider response may contain a one-time secret.
                # Do not print the body or the exception.
            }
        }
        $status = [int]$response.StatusCode
        $code = $null
        if ($data.error.code -cin @('bad_key', 'bad_space', 'out_of_scope', 'wrong_key', 'not_found',
                'no_such_route', 'wrong_method', 'rate_limited', 'saving_paused')) {
            $code = $data.error.code
        }
        $suffix = if ($code) { " ($code)" } else { '' }
        Write-Host "$Step - HTTP $status$suffix"
        return @{ Status = $status; Code = $code; Data = $data }
    } catch {
        Write-Host "$Step - no usable HTTP response"
        return @{ Status = 0; Code = $null; Data = $null }
    } finally {
        if ($response) { $response.Dispose() }
        if ($request) { $request.Dispose() }
    }
}

function Get-PilotKeys($Pilot) {
    $space = $Pilot.Space
    Invoke-PilotRequest "$($Pilot.Label) key metadata" GET "/v1/keys?space=$space" $operator $space
}

function Get-PilotSources($Pilot, $Key, $Step) {
    $space = $Pilot.Space
    Invoke-PilotRequest $Step GET "/v1/sources?space=$space&limit=2" $Key $space
}

function Test-CompleteKeys($Result, $Space) {
    if ($Result.Status -ne 200 -or $Result.Data.keys -isnot [array] -or $null -ne $Result.Data.next) {
        return $false
    }
    foreach ($item in $Result.Data.keys) {
        if ($item.space -cne $Space -or $item.id -isnot [long] -or $item.id -le 0 -or
            $item.name -isnot [string]) { return $false }
    }
    return $true
}

function Test-SourceCount($Result, $Count) {
    return ($Result.Status -eq 200 -and $Result.Data.total -is [long] -and
        $Result.Data.total -eq $Count -and $Result.Data.sources -is [array] -and
        $Result.Data.sources.Count -eq $Count -and $null -eq $Result.Data.next)
}

function Remove-PilotResources($Pilot) {
    $space = $Pilot.Space
    $keys = Get-PilotKeys $Pilot
    if (-not (Test-CompleteKeys $keys $space)) { return $false }
    if ($Pilot.IssueAttempted) {
        # Reconcile a lost issuance response by exact name. Never repeat POST /v1/keys.
        $matches = @($keys.Data.keys | Where-Object { $_.name -ceq $Pilot.KeyName })
        if ($matches.Count -gt 1) { return $false }
        if ($matches.Count -eq 1) {
            $id = $matches[0].id
            if ($Pilot.KeyId -and $Pilot.KeyId -ne $id) { return $false }
            Write-Host "$($Pilot.Label) revocation target ID $id"
            $revoke = Invoke-PilotRequest "$($Pilot.Label) revoke key" DELETE "/v1/keys/${id}?space=$space" $operator $space
            if ($revoke.Status -ne 200 -or $revoke.Data.id -ne $id -or
                $revoke.Data.space -cne $space -or $revoke.Data.revoked -isnot [bool] -or
                -not $revoke.Data.revoked) { return $false }
        } elseif ($Pilot.KeyId) {
            # A known issued key disappeared without a confirmed revocation.
            return $false
        }
        if ($Pilot.Key) {
            $denied = Get-PilotSources $Pilot $Pilot.Key "$($Pilot.Label) verify revoked key"
            if ($denied.Status -ne 401 -or $denied.Code -cne 'bad_key') { return $false }
        }
        $keys = Get-PilotKeys $Pilot
    }
    if (-not (Test-CompleteKeys $keys $space) -or $keys.Data.keys.Count -ne 0) { return $false }

    # Erase only a named space with the exact bootstrap marker and no other sources.
    # If materialization was ambiguous, require the same marker before deletion.
    $sources = Get-PilotSources $Pilot $operator "$($Pilot.Label) check deletion scope"
    if (-not (Test-SourceCount $sources 1)) { return $false }
    $marker = $sources.Data.sources[0]
    if ($marker.external_id -cne $Pilot.ExternalId -or $marker.id -isnot [string] -or
        $marker.id -cnotmatch '\A[A-Za-z0-9_-]{1,128}\z' -or
        ($Pilot.SourceId -and $marker.id -cne $Pilot.SourceId)) { return $false }
    $profile = Invoke-PilotRequest "$($Pilot.Label) confirm named space" GET "/v1/spaces/$space" $operator $space
    if ($profile.Status -ne 200 -or $profile.Data.space -cne $space -or
        $profile.Data.name -or $profile.Data.about) { return $false }
    $files = Invoke-PilotRequest "$($Pilot.Label) check for unexpected files" GET "/v1/files?space=$space&limit=1" $operator $space
    if ($files.Status -ne 200 -or $files.Data.total -isnot [long] -or $files.Data.total -ne 0 -or
        $files.Data.files -isnot [array] -or $files.Data.files.Count -ne 0 -or $null -ne $files.Data.next) { return $false }

    $deleted = Invoke-PilotRequest "$($Pilot.Label) delete pilot space" DELETE "/v1/spaces/$space" $operator $space
    if ($deleted.Status -lt 200 -or $deleted.Status -ge 300) { return $false }
    $profile = Invoke-PilotRequest "$($Pilot.Label) verify space removal" GET "/v1/spaces/$space" $operator $space
    $after = Get-PilotSources $Pilot $operator "$($Pilot.Label) verify source removal"
    return ($profile.Status -eq 404 -and $profile.Code -ceq 'not_found' -and
        ((Test-SourceCount $after 0) -or ($after.Status -eq 404 -and $after.Code -ceq 'not_found')))
}

$secure = $operator = $client = $null
$passed = $false
$cleanupVerified = $true
$failure = 'Pilot was interrupted.'
try {
    Write-Host 'Use only the operator key created in the team_nova Team dashboard.'
    $secure = Read-Host 'Team operator key' -AsSecureString
    $operator = [pscredential]::new('geniffy', $secure).GetNetworkCredential().Password
    $failure = 'The input did not match the Geniffy key format.'
    if ($operator -cnotmatch $keyPattern) { throw 'Invalid key format.' }

    $handler = [Net.Http.SocketsHttpHandler]::new()
    $handler.AllowAutoRedirect = $false
    $handler.UseProxy = $false
    $handler.UseCookies = $false
    $handler.ConnectTimeout = [timespan]::FromSeconds(4)
    $client = [Net.Http.HttpClient]::new($handler)
    $client.Timeout = [timespan]::FromSeconds(15)
    $client.MaxResponseContentBufferSize = 1MB

    $failure = 'Geniffy did not confirm a Team key eligible for the pilot.'
    $identity = Invoke-PilotRequest 'Operator identity' GET '/v1/me' $operator
    if ($identity.Status -ne 200 -or $identity.Data.memory -cne 'team' -or
        ($identity.Data.Contains('limited') -and ($identity.Data.limited -isnot [bool] -or $identity.Data.limited))) {
        throw 'Identity refused.'
    }
    foreach ($pilot in $pilots) {
        $space = $pilot.Space
        Write-Host "$($pilot.Label) space $space, attempt $($pilot.KeyName), marker $($pilot.ExternalId)"
        $failure = 'Geniffy did not confirm the Team key can manage keys in the requested pilot space. No writes attempted.'
        $keys = Get-PilotKeys $pilot
        if (-not (Test-CompleteKeys $keys $space) -or $keys.Data.keys.Count -ne 0) { throw 'Preflight refused.' }
        $failure = 'Geniffy did not confirm named routing and empty pilot sources. No writes attempted.'
        $route = Invoke-PilotRequest "$($pilot.Label) verify named routing" GET "/v1/timezone?space=$space" $operator $space
        if ($route.Status -ne 200 -or $route.Data.space -cne $space -or
            -not (Test-SourceCount (Get-PilotSources $pilot $operator "$($pilot.Label) check unused space") 0)) {
            throw 'Preflight refused.'
        }
    }

    foreach ($pilot in $pilots) {
        $space = $pilot.Space
        $failure = "Space $($pilot.Label) materialization could not be verified."
        $pilot.SourceAttempted = $true
        $created = Invoke-PilotRequest "$($pilot.Label) materialize space" POST '/v1/memories' $operator $space @{
            space = $space; external_id = $pilot.ExternalId; labels = @{ memora_app = 'team-pilot' }
            title = 'MEMORA disposable Team pilot'; text = 'This is a synthetic MEMORA pilot marker.'
        }
        if ($created.Status -ne 201 -or $created.Data.source.id -isnot [string] -or
            $created.Data.source.id -cnotmatch '\A[A-Za-z0-9_-]{1,128}\z') {
            throw 'Materialization unconfirmed.'
        }
        $pilot.SourceId = $created.Data.source.id
    }
    foreach ($pilot in $pilots) {
        $failure = "Space $($pilot.Label) did not contain only its own marker after materialization."
        $marker = Get-PilotSources $pilot $operator "$($pilot.Label) verify materialization"
        if (-not (Test-SourceCount $marker 1) -or $marker.Data.sources[0].id -cne $pilot.SourceId -or
            $marker.Data.sources[0].external_id -cne $pilot.ExternalId) { throw 'Wrong pilot marker.' }
    }

    $expiresText = [datetimeoffset]::UtcNow.AddHours(1).ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", $culture)
    Write-Host "Requested expiry $expiresText"
    foreach ($pilot in $pilots) {
        $space = $pilot.Space
        $failure = "Space $($pilot.Label) restricted key issuance or metadata validation failed."
        $pilot.IssueAttempted = $true
        $issued = Invoke-PilotRequest "$($pilot.Label) issue restricted key" POST '/v1/keys' $operator $space @{
            name = $pilot.KeyName; space = $space; expires_at = $expiresText
        }
        $metadata = $issued.Data
        if ($issued.Status -ne 201 -or $metadata.space -cne $space -or $metadata.name -cne $pilot.KeyName -or
            $metadata.id -isnot [long] -or $metadata.id -le 0) { throw 'Unexpected key metadata.' }
        $pilot.KeyId = $metadata.id
        Write-Host "$($pilot.Label) received matching key metadata, ID $($pilot.KeyId)"
        if ($metadata.key -isnot [string] -or $metadata.key -cnotmatch $keyPattern -or $metadata.key -ceq $operator -or
            $metadata.key -cin @($pilots.Key) -or $metadata.id -in @(
                ($pilots | Where-Object { $_.Space -cne $space }).KeyId)) { throw 'Unexpected key.' }
        $pilot.Key = $metadata.key
        $actualExpiry = [datetimeoffset]::MinValue
        if ($metadata.expires_at -isnot [string] -or
            $metadata.expires_at -cnotmatch '\A\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,7})?(?:Z|[+-]\d{2}:\d{2})\z' -or
            -not [datetimeoffset]::TryParse($metadata.expires_at, $culture,
                [Globalization.DateTimeStyles]::None, [ref]$actualExpiry) -or
            $actualExpiry -ne [datetimeoffset]::Parse($expiresText, $culture)) { throw 'Expiry unconfirmed.' }
        Write-Host "$($pilot.Label) expiry verified"
    }

    foreach ($pilot in $pilots) {
        $space = $pilot.Space
        $other = $pilots | Where-Object { $_.Space -cne $space }
        $failure = "Space $($pilot.Label) key did not pass all isolation checks."
        $me = Invoke-PilotRequest "$($pilot.Label) restricted identity" GET "/v1/me?space=$space" $pilot.Key $space
        if ($me.Status -ne 200 -or $me.Data.limited -isnot [bool] -or -not $me.Data.limited -or
            ($me.Data.Contains('space') -and $me.Data.space -cne $space)) { throw 'Limited identity unconfirmed.' }
        $assigned = Get-PilotSources $pilot $pilot.Key "$($pilot.Label) assigned-space read"
        if (-not (Test-SourceCount $assigned 1) -or $assigned.Data.sources[0].id -cne $pilot.SourceId -or
            $assigned.Data.sources[0].external_id -cne $pilot.ExternalId) { throw 'Wrong assigned-space source.' }
        $cross = Get-PilotSources $other $pilot.Key "$($pilot.Label) key against $($other.Label) space"
        if ($cross.Status -ne 403 -or $cross.Code -cne 'out_of_scope') { throw 'Cross-space denial unconfirmed.' }
        Write-Host "$($pilot.Label) restricted identity, assigned marker, and cross-space denial verified"
    }
    $passed = $true
} catch {
    Write-Host "FAIL - $failure"
} finally {
    foreach ($pilot in $pilots | Where-Object SourceAttempted) {
        $clean = $false
        try { $clean = Remove-PilotResources $pilot } catch { }
        if ($clean) {
            Write-Host "$($pilot.Label) cleanup verified"
        } else {
            $cleanupVerified = $false
            Write-Host "$($pilot.Label) cleanup unverified. Review the printed space, marker, and attempt name in Geniffy before rerunning."
        }
        $pilot.Key = $null
    }
    if ($client) { $client.Dispose() }
    if ($secure) { $secure.Dispose() }
    $operator = $issued = $metadata = $null
}

if ($passed -and $cleanupVerified) {
    Write-Host 'PASS - two independent Team credentials and cleanup verified.'
    exit 0
}
if ($passed) { Write-Host 'Scope test passed, but cleanup requires operator review.' }
exit 1
