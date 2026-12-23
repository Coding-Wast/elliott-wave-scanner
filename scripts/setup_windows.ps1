# Schedules the daily run at 08:00 and 18:00 and the market brief at 08:30. The desktop shortcut comes from
# install_windows.ps1. Running it again is harmless, everything is replaced.

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$taskName = "Elliott Wave Scanner daily run"

# conhost --headless lets the run work without a visible window.
$action = New-ScheduledTaskAction -Execute "conhost.exe" -Argument "--headless `"$root\scripts\daily.cmd`"" -WorkingDirectory $root
$triggers = foreach ($time in "08:00", "18:00") {
    $trigger = New-ScheduledTaskTrigger -Daily -At $time
    # Without a time zone local time applies, so the run also follows daylight saving time.
    $trigger.StartBoundary = (Get-Date $time).ToString("yyyy-MM-ddTHH:mm:ss")
    $trigger
}
# StartWhenAvailable catches up on a missed run once the computer is on again.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 1) `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 10)
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $triggers -Settings $settings `
    -Principal $principal -Force | Out-Null

# A separate task, so the market brief does not coincide with the entries. The daily run takes about four minutes.
$marketAction = New-ScheduledTaskAction -Execute "conhost.exe" -Argument "--headless `"$root\scripts\market.cmd`"" -WorkingDirectory $root
$marketTrigger = New-ScheduledTaskTrigger -Daily -At "08:30"
$marketTrigger.StartBoundary = (Get-Date "08:30").ToString("yyyy-MM-ddTHH:mm:ss")
Register-ScheduledTask -TaskName "Elliott Wave Scanner market brief" -Action $marketAction -Trigger $marketTrigger -Settings $settings `
    -Principal $principal -Force | Out-Null
