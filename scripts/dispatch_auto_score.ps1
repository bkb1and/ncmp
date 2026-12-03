# Triggers the Auto Score workflow at a wall-clock time.
# GitHub's own schedule queue often starts this workflow hours late.
# A Windows scheduled task runs this script every day at 01:00 Beijing time.
$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$logDir = Join-Path $repoRoot "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile = Join-Path $logDir "dispatch.log"
$stateFile = Join-Path $logDir "last_dispatch_date.txt"

function Write-Log([string]$Message) {
    $line = "{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
    Add-Content -Path $logFile -Value $line -Encoding UTF8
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
    throw "Cannot parse GitHub repo from origin: $url"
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

$today = Get-Date -Format "yyyy-MM-dd"
if (Test-Path $stateFile) {
    $last = (Get-Content -Path $stateFile -Raw).Trim()
    if ($last -eq $today) {
        Write-Log "skip: already dispatched on $today"
        exit 0
    }
}

$git = Get-GitExe
$slug = Get-OriginSlug $git
$uri = "https://api.github.com/repos/$slug/actions/workflows/auto_score.yml/dispatches"
$dispatched = $false

for ($attempt = 1; $attempt -le 3; $attempt++) {
    $token = $null
    try {
        $token = Get-GitHubToken $git
        $response = Invoke-WebRequest -Method Post -Uri $uri -Headers @{
            Authorization = "Bearer $token"
            Accept        = "application/vnd.github+json"
            "User-Agent"  = "ncmp-dispatch"
        } -Body '{"ref":"main"}' -UseBasicParsing
        if ([int]$response.StatusCode -eq 204) {
            Set-Content -Path $stateFile -Value $today -Encoding ascii
            Write-Log "dispatched $slug auto_score.yml ref=main"
            $dispatched = $true
            break
        }
        Write-Log "unexpected status $([int]$response.StatusCode) on attempt $attempt"
    }
    catch {
        $status = $null
        if ($_.Exception.Response) {
            $status = [int]$_.Exception.Response.StatusCode
        }
        Write-Log "attempt $attempt failed status=$status"
    }
    finally {
        $token = $null
    }

    if ($attempt -lt 3) {
        Start-Sleep -Seconds 20
    }
}

if (-not $dispatched) {
    Write-Log "gave up dispatching $slug"
    exit 1
}
