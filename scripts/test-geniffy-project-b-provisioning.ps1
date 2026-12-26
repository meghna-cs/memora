#Requires -Version 7.5

# Share the exact scoped GETs and safe output fields used by the read-only probe.
. (Join-Path $PSScriptRoot 'check-geniffy-local-key-scope.ps1')

$testKeyName = 'MEMORA-Test-Project-B'
$keyPattern = '\Agnf_live_[A-Za-z0-9_-]{1,240}\z'

function Get-IssuanceShape($Data) {
    if ($Data -isnot [System.Collections.IDictionary]) { return 'no usable JSON object' }
    $fields = @('id', 'name', 'space', 'key', 'expires_at', 'starts_with', 'created_at', 'last_used_at', 'note', 'error')
    $shape = foreach ($field in $fields) {
        $type = if (!$Data.Contains($field)) { 'missing' }
        elseif ($null -eq $Data[$field]) { 'null' }
        elseif ($Data[$field] -is [string]) { 'string' }
        elseif ($Data[$field] -is [int] -or $Data[$field] -is [long]) { 'integer' }
        elseif ($Data[$field] -is [bool]) { 'boolean' }
        elseif ($Data[$field] -is [System.Collections.IDictionary]) { 'object' }
        elseif ($Data[$field] -is [array]) { 'array' }
        else { 'other' }
        "$field=$type"
    }
    $unknownCount = @($Data.Keys | Where-Object { $_ -cnotin $fields }).Count
    ($shape + "unrecognized_fields=$unknownCount") -join ', '
}

function Test-IssuanceResponse($Data, $RequestedExpiry, $Operator) {
    if ($Data -isnot [System.Collections.IDictionary]) { return $false }
    if (($Data.id -isnot [int] -and $Data.id -isnot [long]) -or $Data.id -le 0 -or
        $Data.name -isnot [string] -or $Data.name -cne $testKeyName -or
        $Data.space -isnot [string] -or $Data.space -cne $spaceB -or
        $Data.key -isnot [string] -or $Data.key -cnotmatch $keyPattern -or $Data.key -ceq $Operator) {
        return $false
    }
    # A date alone cannot establish the exact 24-hour cutoff for this test.
    if ($Data.expires_at -isnot [string] -or
        $Data.expires_at -cnotmatch '\A\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,7})?(?:Z|[+-]\d{2}:\d{2})\z') {
        return $false
    }
    $returnedExpiry = [DateTimeOffset]::MinValue
    [DateTimeOffset]::TryParse($Data.expires_at, [Globalization.CultureInfo]::InvariantCulture,
        [Globalization.DateTimeStyles]::None, [ref]$returnedExpiry) -and $returnedExpiry -eq $RequestedExpiry
}

function Invoke-SingleIssuance($Client, $Operator, $RequestedExpiry) {
    $request = $response = $document = $data = $null
    $status = 0
    $schema = 'no usable JSON object'
    try {
        $request = [Net.Http.HttpRequestMessage]::new([Net.Http.HttpMethod]::Post, 'https://api.geniffy.com/v1/keys')
        $request.Headers.Authorization = [Net.Http.Headers.AuthenticationHeaderValue]::new('Bearer', $Operator)
        $request.Headers.Add('X-Geniffy-Space', $spaceB)
        $request.Headers.Accept.ParseAdd('application/json')
        $body = @{
            name = $testKeyName
            space = $spaceB
            expires_at = $RequestedExpiry.UtcDateTime.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", [Globalization.CultureInfo]::InvariantCulture)
        } | ConvertTo-Json -Compress
        $request.Content = [Net.Http.StringContent]::new($body, [Text.Encoding]::UTF8, 'application/json')
        $response = $Client.SendAsync($request).GetAwaiter().GetResult()
        $status = [int]$response.StatusCode
        if ($response.Content.Headers.ContentType.MediaType -ceq 'application/json') {
            $json = $response.Content.ReadAsStringAsync().GetAwaiter().GetResult()
            $document = [System.Text.Json.JsonDocument]::Parse($json)
            if ($document.RootElement.ValueKind -eq [System.Text.Json.JsonValueKind]::Object) {
                $names = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
                foreach ($property in $document.RootElement.EnumerateObject()) {
                    if (!$names.Add($property.Name)) {
                        $schema = 'JSON object with duplicate or case-conflicting fields'
                        throw 'Ambiguous issuance response.'
                    }
                }
                $data = ConvertFrom-Json -InputObject $json -AsHashtable -DateKind String
                $schema = Get-IssuanceShape $data
            }
        }
        $safe = Get-SafeResult $status '/v1/keys' $data
        Write-Host "POST /v1/keys HTTP $status (code=$($safe.Code))"
        if ($status -ne 201 -or !(Test-IssuanceResponse $data $RequestedExpiry $Operator)) {
            Write-Host "Issuance response not verified. Response structure: $schema."
            return
        }
        Write-Host 'Issued key metadata matched Project B and the requested UTC expiry.'
        # This function returns the secret only to the caller's assignment.
        [Security.SecureString] (ConvertTo-SecureString -String $data.key -AsPlainText -Force)
    } catch {
        $http = if ($status) { "HTTP $status" } else { 'no usable HTTP response' }
        Write-Host "POST /v1/keys $http. Response structure: $schema."
    } finally {
        if ($document) { $document.Dispose() }
        if ($response) { $response.Dispose() }
        if ($request) { $request.Dispose() }
    }
}

function Read-ProvisioningOperator {
    $secure = Read-Host 'Enter the dedicated test Geniffy account-level key' -AsSecureString
    try { [Net.NetworkCredential]::new('', $secure).Password }
    finally { if ($secure) { $secure.Dispose() } }
}

if ($MyInvocation.InvocationName -eq '.') { return }

$handler = [Net.Http.HttpClientHandler]::new()
$handler.AllowAutoRedirect = $false
$handler.UseCookies = $false
$handler.UseProxy = $false
$client = [Net.Http.HttpClient]::new($handler)
$client.Timeout = [TimeSpan]::FromSeconds(15)
$client.MaxResponseContentBufferSize = 2MB
$operator = $issued = $restricted = $null
try {
    $operator = Read-ProvisioningOperator
    if ($operator -cnotmatch $keyPattern) {
        Write-Host 'The input did not match the Geniffy key format. No request was made.'
        exit 1
    }
    $cutoff = [DateTimeOffset]::FromUnixTimeSeconds([DateTimeOffset]::UtcNow.ToUnixTimeSeconds()).AddHours(24)
    $issued = Invoke-SingleIssuance $client $operator $cutoff
    $operator = $null
    if (!$issued) {
        Write-Host 'Check the dedicated Geniffy account for MEMORA-Test-Project-B in Project B before retrying. A key may already exist.'
        exit 1
    }
    $restricted = [Net.NetworkCredential]::new('', $issued).Password
    $a = @{
        Identity = Invoke-ScopeRead $client $restricted $spaceA '/v1/me'
        Sources = Invoke-ScopeRead $client $restricted $spaceA '/v1/sources?limit=1'
    }
    $b = @{
        Identity = Invoke-ScopeRead $client $restricted $spaceB '/v1/me'
        Sources = Invoke-ScopeRead $client $restricted $spaceB '/v1/sources?limit=1'
    }
    Write-Host "Project A - $(Format-Probe $a)"
    Write-Host "Project B - $(Format-Probe $b)"
    $confirmed = Test-Restriction $b $a $spaceB
    Write-Host "Cross-space isolation confirmed: $confirmed"
    if ($confirmed -cne 'Yes') { exit 1 }
} catch {
    Write-Host 'The test stopped. If issuance may have been attempted, check Project B in Geniffy before rerunning.'
    exit 1
} finally {
    $operator = $restricted = $null
    if ($issued) { $issued.Dispose() }
    $client.Dispose()
}
