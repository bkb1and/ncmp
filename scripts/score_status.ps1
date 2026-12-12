# Shared by Windows PowerShell and the serialized Auto Score workflow.
function Get-ScoreState {
    param(
        [string]$Repository,
        [hashtable]$Headers,
        [switch]$InWorkflow,
        [DateTimeOffset]$Now = [DateTimeOffset]::UtcNow
    )

    $beijing = $Now.ToOffset([TimeSpan]::FromHours(8))
    if ($beijing.Hour -lt 1) { return "early" }

    # Exclude early, no-op runs and yesterday's jobs that finished after midnight.
    $start = [DateTimeOffset]::new($beijing.Date.AddHours(1), $beijing.Offset)
    $since = $start.UtcDateTime.ToString("yyyy-MM-ddTHH:mm:ssZ")
    $uri = "https://api.github.com/repos/$Repository/actions/workflows/auto_score.yml/runs"
    $result = Invoke-RestMethod -Uri "${uri}?branch=main&created=%3E%3D$since&per_page=100" -Headers $Headers -TimeoutSec 20
    if ($null -eq $result.workflow_runs) { throw "Missing workflow run history" }

    $runs = @($result.workflow_runs)
    if ($runs.conclusion -contains "success") { return "done" }

    # The cloud job already holds the concurrency group. Waiting on a later
    # queued job here would let two triggers skip each other.
    if (-not $InWorkflow) {
        if ($runs | Where-Object { $_.status -ne "completed" }) { return "pending" }
        if (@($runs | Where-Object { $_.event -eq "workflow_dispatch" }).Count -ge 3) {
            return "limit"
        }
    }
    return "due"
}
