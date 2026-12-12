# Registers the daily 01:00 Beijing time task that dispatches Auto Score.
$ErrorActionPreference = "Stop"

$scriptPath = Join-Path $PSScriptRoot "dispatch_auto_score.ps1"
if (-not (Test-Path $scriptPath)) {
    throw "Missing $scriptPath"
}

$taskName = "ncmp Auto Score"
$arguments = "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$scriptPath`""
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $arguments -WorkingDirectory (Split-Path -Parent $PSScriptRoot)
$today = [DateTimeOffset]::UtcNow.ToOffset([TimeSpan]::FromHours(8)).ToString("yyyy-MM-dd")
$triggers = foreach ($time in "01:00", "01:10", "01:30", "02:30", "06:30", "10:30", "14:30", "18:30", "22:30") {
    $trigger = New-ScheduledTaskTrigger -Daily -At $time
    $trigger.StartBoundary = "${today}T${time}:00+08:00"
    $trigger
}
$triggers += New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -WakeToRun:$false -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 4) -RestartCount 2 -RestartInterval (New-TimeSpan -Minutes 2)
$settings.IdleSettings.StopOnIdleEnd = $false
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $triggers -Settings $settings -Principal $principal -Force | Out-Null

$task = Get-ScheduledTask -TaskName $taskName
$info = Get-ScheduledTaskInfo -TaskName $taskName
Write-Output "registered: $($task.TaskName)"
Write-Output "next: $($info.NextRunTime)"
Write-Output "user: $($task.Principal.UserId)"
