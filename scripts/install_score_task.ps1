# Registers the daily 01:00 Beijing time task that dispatches Auto Score.
$ErrorActionPreference = "Stop"

$scriptPath = Join-Path $PSScriptRoot "dispatch_auto_score.ps1"
if (-not (Test-Path $scriptPath)) {
    throw "Missing $scriptPath"
}

$taskName = "ncmp Auto Score"
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$scriptPath`"" -WorkingDirectory (Split-Path -Parent $PSScriptRoot)
$trigger = New-ScheduledTaskTrigger -Daily -At 1:00am
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -WakeToRun:$false -ExecutionTimeLimit (New-TimeSpan -Minutes 10) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 5)
$settings.IdleSettings.StopOnIdleEnd = $false
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null

$task = Get-ScheduledTask -TaskName $taskName
$info = Get-ScheduledTaskInfo -TaskName $taskName
Write-Output "registered: $($task.TaskName)"
Write-Output "next: $($info.NextRunTime)"
Write-Output "user: $($task.Principal.UserId)"
