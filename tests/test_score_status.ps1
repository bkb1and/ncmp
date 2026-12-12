# Offline test for both the Windows trigger and the Actions gate.
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "../scripts/score_status.ps1")

function Invoke-RestMethod {
    param($Uri, $Headers, $TimeoutSec)
    if ($Uri -notlike "*branch=main&created=%3E%3D2026-12-31T17:00:00Z&per_page=*") {
        throw "Unexpected Beijing date filter: $Uri"
    }
    if ($script:offline) { throw "offline" }
    return [pscustomobject]@{ workflow_runs = $script:history }
}

function Assert-ScoreState {
    param([string]$Expected, [switch]$InWorkflow, [string]$At = "2026-12-31T17:00:00Z")
    $result = Get-ScoreState -Repository "owner/ncmp" -Headers @{} -Now $At -InWorkflow:$InWorkflow
    if ($result -ne $Expected) { throw "Expected $Expected, got $result" }
    Write-Output "OK $At workflow=$InWorkflow state=$result"
}

$script:history = @()
Assert-ScoreState early -At "2027-01-01T00:59:59+08:00"
Assert-ScoreState due
Assert-ScoreState due -At "2027-01-01T23:59:00+08:00" -InWorkflow

$failed = [pscustomobject]@{ event = "workflow_dispatch"; status = "completed"; conclusion = "failure" }
$script:history = @($failed)
Assert-ScoreState due
$script:history = @($failed, $failed, $failed)
Assert-ScoreState limit
Assert-ScoreState due -InWorkflow

foreach ($state in "queued", "in_progress", "pending") {
    $script:history = @([pscustomobject]@{ status = $state; event = "schedule" })
    Assert-ScoreState pending
    Assert-ScoreState due -InWorkflow
}

$script:history += [pscustomobject]@{ status = "completed"; conclusion = "success"; event = "schedule" }
$script:history += $failed
Assert-ScoreState done
Assert-ScoreState done -InWorkflow

$script:offline = $true
try {
    Assert-ScoreState due
    throw "Lost history must never be treated as permission to dispatch"
} catch {
    if ($_.Exception.Message -ne "offline") { throw }
    Write-Output "OK history unavailable"
}
