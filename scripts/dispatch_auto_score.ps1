# Daily trigger and catch-up checks. Never treat a dispatch response as completion.
param([switch]$CheckOnly)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "score_status.ps1")
$repoRoot = Split-Path -Parent $PSScriptRoot
$logDir = Join-Path $repoRoot "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile = Join-Path $logDir "dispatch.log"
$stateFile = Join-Path $logDir "last_success_date.txt"

function Write-Log([string]$Message) {
    $line = "{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
    Add-Content -LiteralPath $logFile -Value $line -Encoding UTF8
    if ($CheckOnly) { Write-Output $line }
}

function Get-GitExe {
    $candidates = @(
        "C:\Program Files\Git\cmd\git.exe",
        "C:\Program Files (x86)\Git\cmd\git.exe"
    )
    foreach ($candidate in $candidates) {
        if (Test-Path $candidate) {
            return $candidate
        }
    }
    $cmd = Get-Command git -ErrorAction SilentlyContinue
    if ($cmd) {
        return $cmd.Source
    }
    throw "git.exe not found"
}

function Get-OriginSlug([string]$GitExe) {
    $url = (& $GitExe -C $repoRoot remote get-url origin).Trim()
    if ($url -match "github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?$") {
        return "$($Matches[1])/$($Matches[2])"
    }
    throw "Cannot parse GitHub repo from origin"
}

function Get-GitHubToken([string]$GitExe) {
    $env:GIT_TERMINAL_PROMPT = "0"
    $env:GCM_INTERACTIVE = "never"
    $cred = "protocol=https`nhost=github.com`n`n" | & $GitExe credential fill
    foreach ($line in $cred) {
        if ($line -like "password=*") {
            return $line.Substring(9).Trim()
        }
    }
    throw "git credential fill did not return a token"
}


$now = [DateTimeOffset]::UtcNow.ToOffset([TimeSpan]::FromHours(8))
$today = $now.ToString("yyyy-MM-dd")
if ($now.Hour -lt 1) {
    Write-Log "skip: before 01:00 Beijing time"
    exit 0
}
if (-not $CheckOnly -and (Test-Path $stateFile) -and (Get-Content -LiteralPath $stateFile -First 1) -eq $today) {
    exit 0
}

Write-Log "checking Auto Score for $today"
try {
    $git = Get-GitExe
    $slug = Get-OriginSlug $git
    $headers = @{
        Authorization = "Bearer $(Get-GitHubToken $git)"
        Accept        = "application/vnd.github+json"
        "User-Agent"  = "ncmp-dispatch"
    }
    $state = Get-ScoreState -Repository $slug -Headers $headers
    Write-Log "$slug $today state=$state"
    if ($CheckOnly) { exit 0 }
    if ($state -eq "done") {
        Set-Content -LiteralPath $stateFile -Value $today -Encoding ascii
    }
    if ($state -ne "due") { exit 0 }

    $uri = "https://api.github.com/repos/$slug/actions/workflows/auto_score.yml/dispatches"
    $response = Invoke-WebRequest -Method Post -Uri $uri -Headers $headers -TimeoutSec 30 `
        -Body '{"ref":"main"}' -ContentType "application/json" -UseBasicParsing
    Write-Log "accepted HTTP $([int]$response.StatusCode); checking result on next trigger"
}
catch {
    # Never print the request, headers or credential helper output.
    $status = if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { "none" }
    Write-Log "failed HTTP=$status type=$($_.Exception.GetType().Name) line=$($_.InvocationInfo.ScriptLineNumber)"
    exit 1
}
