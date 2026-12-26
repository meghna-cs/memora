#Requires -Version 7.0

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$VerbosePreference = 'SilentlyContinue'
$DebugPreference = 'SilentlyContinue'

$spaceA = 'memora-wp-d1f56592a61340cdb1f47a5d1037cf6a'
$spaceB = 'memora-wp-0fb56211bbc4497d93705413979aa039'

function Get-SafeResult($Status, $Path, $Data) {
    $code = 'unreported'
    $limited = 'unreported'
    $space = 'unreported'
    $sources = $false
    if ($Data -is [System.Collections.IDictionary]) {
        if ($Data.error -is [System.Collections.IDictionary] -and
            $Data.error.code -cin @('allowance_used', 'bad_key', 'bad_space', 'invalid_request',
                'no_such_route', 'not_found', 'out_of_scope', 'rate_limited', 'wrong_key', 'wrong_method')) {
            $code = $Data.error.code
        }
        if ($Status -eq 200 -and $Path -ceq '/v1/me') {
            if ($Data.limited -is [bool]) { $limited = $Data.limited.ToString().ToLowerInvariant() }
            elseif ($Data.Contains('limited')) { $limited = 'invalid' }
            if ($Data.space -cin @($spaceA, $spaceB)) { $space = $Data.space }
            elseif ($Data.Contains('space') -and $null -ne $Data.space) { $space = 'unexpected (withheld)' }
        }
        if ($Status -eq 200 -and $Path -ceq '/v1/sources?limit=1') {
            $sources = $Data.sources -is [System.Array]
        }
    }
    [pscustomobject]@{ Status = $Status; Code = $code; Limited = $limited; Space = $space; HasSources = $sources }
}

function Invoke-ScopeRead($Client, $Key, $Space, $Path) {
    if ($Space -cnotin @($spaceA, $spaceB) -or $Path -cnotin @('/v1/me', '/v1/sources?limit=1')) {
        throw 'Unexpected space or path.'
    }
    $request = $response = $null
    $status = 0
    try {
        $request = [Net.Http.HttpRequestMessage]::new([Net.Http.HttpMethod]::Get, "https://api.geniffy.com$Path")
        $request.Headers.Authorization = [Net.Http.Headers.AuthenticationHeaderValue]::new('Bearer', $Key)
        $request.Headers.Accept.ParseAdd('application/json')
        $request.Headers.Add('X-Geniffy-Space', $Space)
        $response = $Client.SendAsync($request).GetAwaiter().GetResult()
        $status = [int]$response.StatusCode
        $data = $null
        if ($response.Content.Headers.ContentType.MediaType -ceq 'application/json') {
            $data = $response.Content.ReadAsStringAsync().GetAwaiter().GetResult() |
                ConvertFrom-Json -AsHashtable
        }
        Get-SafeResult $status $Path $data
    } catch {
        # Retain an available HTTP status while withholding all body and exception text.
        Get-SafeResult $status $Path $null
    } finally {
        if ($response) { $response.Dispose() }
        if ($request) { $request.Dispose() }
    }
}

function Test-Restriction($Intended, $Other, $ExpectedSpace) {
    $scope = $Intended.Identity
    $cross = $Other.Sources
    if ($scope.Limited -ceq 'false' -or $cross.Status -eq 200) { return 'No' }
    if ($scope.Status -eq 200 -and $scope.Limited -ceq 'true' -and
        $scope.Space -cin @($ExpectedSpace, 'unreported') -and
        $Intended.Sources.HasSources -and $cross.Status -eq 403 -and $cross.Code -ceq 'out_of_scope') {
        return 'Yes'
    }
    'Unverified'
}

function Format-Probe($Probe) {
    $me = $Probe.Identity
    $sources = $Probe.Sources
    $meStatus = if ($me.Status) { "$($me.Status)" } else { 'no HTTP response' }
    $sourcesStatus = if ($sources.Status) { "$($sources.Status)" } else { 'no HTTP response' }
    "/me $meStatus (limited=$($me.Limited), space=$($me.Space), code=$($me.Code)); /sources $sourcesStatus (list=$($sources.HasSources), code=$($sources.Code))"
}

function Read-KeyResults($Client, $Name, $AssignedSpace) {
    $secure = $key = $null
    $pointer = [IntPtr]::Zero
    try {
        $secure = Read-Host "Enter existing key $Name" -AsSecureString
        if (!$secure.Length) { throw 'Empty input.' }
        $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
        $key = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
        $pointer = [IntPtr]::Zero
        $results = @{}
        foreach ($target in @($spaceA, $spaceB)) {
            $results[$target] = @{
                Identity = Invoke-ScopeRead $Client $key $target '/v1/me'
                Sources = Invoke-ScopeRead $Client $key $target '/v1/sources?limit=1'
            }
        }
        $other = if ($AssignedSpace -ceq $spaceA) { $spaceB } else { $spaceA }
        [pscustomobject]@{
            Name = $Name
            A = Format-Probe $results[$spaceA]
            B = Format-Probe $results[$spaceB]
            Confirmed = Test-Restriction $results[$AssignedSpace] $results[$other] $AssignedSpace
        }
    } finally {
        $key = $null
        if ($pointer -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer) }
        if ($secure) { $secure.Dispose() }
    }
}

if ($MyInvocation.InvocationName -eq '.') { return }

$handler = [Net.Http.HttpClientHandler]::new()
$handler.AllowAutoRedirect = $false
$handler.UseCookies = $false
$handler.UseProxy = $false
$client = [Net.Http.HttpClient]::new($handler)
$client.Timeout = [TimeSpan]::FromSeconds(15)
$client.MaxResponseContentBufferSize = 2MB
try {
    # A dedicated process keeps the temporary managed bearer strings out of the parent shell.
    Write-Host '| Key name | Project A space | Project B space | Restriction confirmed? |'
    Write-Host '| -------- | --------------- | --------------- | ---------------------- |'
    foreach ($pair in @(@{ Name = 'MEMORA-Local-Project-A'; Space = $spaceA },
                         @{ Name = 'MEMORA-Local-Project-B'; Space = $spaceB })) {
        $row = Read-KeyResults $client $pair.Name $pair.Space
        Write-Host "| $($row.Name) | $($row.A) | $($row.B) | $($row.Confirmed) |"
    }
} catch {
    Write-Host 'Probe stopped before all results were available. No exception details were printed.'
    exit 1
} finally {
    $client.Dispose()
}
