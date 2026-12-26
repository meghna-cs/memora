#Requires -Version 7.5

$space = 'memora-wp-6a37d6526ad44b15a456b345a5010db1'
$marker = 'memora-bootstrap-6a37d652-6ad4-4b15-a456-b345a5010db1'
$keyName = 'memora-6a37d652-6ad4-4b15-a456-b345a5010db1-4e760439-0f3e-4125-a58b-f6a413af23d2'
$title = 'MEMORA space initialization'
$newKey = $null

function Invoke-CoreGeniffy($Method, $Path, $Token, $ExpectedStatus, $Body = $null) {
    $headers = @{ Accept = 'application/json' }
    if ($Path -cne '/v1/me') { $headers['X-Geniffy-Space'] = $space }

    $request = @{
        Uri = "https://api.geniffy.com$Path"
        Method = $Method
        Headers = $headers
        Authentication = 'Bearer'
        Token = $Token
        MaximumRedirection = 0
        MaximumRetryCount = 0
        NoProxy = $true
        ConnectionTimeoutSeconds = 5
        OperationTimeoutSeconds = 15
        SkipHttpErrorCheck = $true
        ErrorAction = 'Stop'
    }
    if ($null -ne $Body) {
        $request.ContentType = 'application/json'
        $request.Body = $Body | ConvertTo-Json -Compress -Depth 4
    }

    try { $response = Invoke-WebRequest @request }
    catch { throw "$Method $Path returned no usable response. Reconcile any write before retrying." }

    if ([int]$response.StatusCode -ne $ExpectedStatus) {
        throw "$Method $Path returned HTTP $([int]$response.StatusCode)."
    }
    try { $response.Content | ConvertFrom-Json -AsHashtable -DateKind String -ErrorAction Stop }
    catch { throw "$Method $Path returned invalid JSON. Reconcile any write before retrying." }
}

$operator = Read-Host 'Geniffy Team operator key' -AsSecureString
try {
    $me = Invoke-CoreGeniffy GET '/v1/me' $operator 200
    if ($me.memory -cne 'team' -or $me.limited -eq $true) { throw 'Team operator identity unconfirmed.' }

    $route = Invoke-CoreGeniffy GET "/v1/timezone?space=$space" $operator 200
    if ($route.space -cne $space) { throw 'Named routing unconfirmed.' }

    $sourcePath = "/v1/sources?space=$space&limit=2"
    $sources = Invoke-CoreGeniffy GET $sourcePath $operator 200
    $files = Invoke-CoreGeniffy GET "/v1/files?space=$space&prefix=%2F&limit=1" $operator 200
    $keys = Invoke-CoreGeniffy GET "/v1/keys?space=$space" $operator 200

    if ($sources.sources -isnot [array] -or $sources.total -isnot [long] -or
        $sources.total -ne $sources.sources.Count -or $sources.total -gt 1 -or
        $null -ne $sources.next -or $files.files -isnot [array] -or
        $files.files.Count -ne 0 -or $files.total -ne 0 -or $null -ne $files.next -or
        $keys.keys -isnot [array] -or $keys.keys.Count -ne 0 -or $null -ne $keys.next) {
        throw 'Unexpected or incomplete inventory. Review before writing.'
    }

    if ($sources.total -eq 0) {
        $created = Invoke-CoreGeniffy POST '/v1/memories' $operator 201 @{
            space = $space
            external_id = $marker
            title = $title
            text = 'MEMORA initialized this project memory space.'
            labels = @{ memora_app = 'provisioning' }
        }
        if ($created.source.id -isnot [string] -or
            $created.source.id -cnotmatch '\A[A-Za-z0-9_-]{1,128}\z') {
            throw 'Bootstrap response unverified. Inspect the marker before retrying.'
        }
        $sources = Invoke-CoreGeniffy GET $sourcePath $operator 200
    }

    if ($sources.total -ne 1 -or $sources.sources.Count -ne 1 -or
        $null -ne $sources.next -or $sources.sources[0].external_id -cne $marker -or
        $sources.sources[0].title -cne $title) {
        throw 'Bootstrap marker unverified. No key issued.'
    }

    $expiresAt = [datetimeoffset]::UtcNow.AddHours(24).ToString("yyyy-MM-dd'T'HH:mm:ss'Z'")
    Write-Host "Issuing one key under attempt name $keyName"
    $issued = Invoke-CoreGeniffy POST '/v1/keys' $operator 201 @{
        space = $space; name = $keyName; expires_at = $expiresAt
    }

    if ($issued.id -isnot [long] -or $issued.id -le 0 -or
        $issued.space -cne $space -or $issued.name -cne $keyName -or
        $issued.key -isnot [string] -or $issued.key -cnotmatch '\Agnf_live_[A-Za-z0-9_-]{1,240}\z' -or
        $issued.expires_at -isnot [string] -or
        $issued.expires_at -cnotmatch 'T.*(?:Z|[+-]\d{2}:\d{2})$' -or
        [datetimeoffset]::Parse($issued.expires_at) -ne [datetimeoffset]::Parse($expiresAt)) {
        throw 'Issuance metadata or expiry unverified. Reconcile the exact attempt before retrying.'
    }

    $candidate = ConvertTo-SecureString $issued.key -AsPlainText -Force
    try {
        $identity = Invoke-CoreGeniffy GET "/v1/me?space=$space" $candidate 200
        $read = Invoke-CoreGeniffy GET $sourcePath $candidate 200
        if ($identity.limited -isnot [bool] -or -not $identity.limited -or
            $read.total -ne 1 -or $read.sources.Count -ne 1 -or
            $read.sources[0].external_id -cne $marker) {
            throw 'Restricted key verification failed. Reconcile the exact attempt before retrying.'
        }

        $keyId = $issued.id
        $cutoff = $expiresAt
        $newKey = $candidate
        $candidate = $null
        Write-Host "Verified key ID $keyId for $space. UTC cutoff $cutoff."
    } finally {
        if ($null -ne $candidate) { $candidate.Dispose() }
    }
} catch {
    Write-Host "Stopped. Attempt name: $keyName"
    throw
} finally {
    $issued = $null
    $operator.Dispose()
}
