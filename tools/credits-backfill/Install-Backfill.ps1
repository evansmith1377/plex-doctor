<#
  Run once on the Plex server, logged in as the user that runs Plex:
    powershell -ExecutionPolicy Bypass -File "<folder with these scripts>\Install-Backfill.ps1"

  It copies the backfill script to %USERPROFILE%\PlexCreditsBackfill, registers a
  scheduled task that starts it at logon (so it resumes after reboots), and starts it now.

  To stop:      New-Item "$env:USERPROFILE\PlexCreditsBackfill\STOP"
  To remove:    Unregister-ScheduledTask -TaskName 'Plex Credits Backfill' -Confirm:$false
  Progress:     Get-Content "$env:USERPROFILE\PlexCreditsBackfill\backfill.log" -Tail 20 -Wait
#>
$ErrorActionPreference = 'Stop'
$src = Split-Path -Parent $MyInvocation.MyCommand.Path
$dst = Join-Path $env:USERPROFILE 'PlexCreditsBackfill'
New-Item -ItemType Directory -Force $dst | Out-Null

# If a run is in progress, ask it to stop after its current item and wait for it to exit.
$task = Get-ScheduledTask -TaskName 'Plex Credits Backfill' -ErrorAction SilentlyContinue
if ($task -and $task.State -eq 'Running') {
    Write-Host 'Stopping the current run after its current item (usually under a minute)...'
    New-Item -ItemType File -Force (Join-Path $dst 'STOP') | Out-Null
    $deadline = (Get-Date).AddMinutes(25)
    while ((Get-ScheduledTask -TaskName 'Plex Credits Backfill').State -eq 'Running' -and (Get-Date) -lt $deadline) { Start-Sleep -Seconds 5 }
}

Copy-Item (Join-Path $src 'Backfill-PlexCredits.ps1') $dst -Force
Remove-Item (Join-Path $dst 'STOP') -ErrorAction SilentlyContinue

if (-not (Get-ItemProperty 'HKCU:\Software\Plex, Inc.\Plex Media Server' -Name PlexOnlineToken -ErrorAction SilentlyContinue)) {
    Write-Warning 'No Plex token in this user''s registry. Is this the account that runs Plex? Continuing anyway.'
}

$script = Join-Path $dst 'Backfill-PlexCredits.ps1'
$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew `
    -RestartCount 99 -RestartInterval (New-TimeSpan -Minutes 5)
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName 'Plex Credits Backfill' -Action $action -Trigger $trigger `
    -Settings $settings -Principal $principal -Force | Out-Null
Start-ScheduledTask -TaskName 'Plex Credits Backfill'
Start-Sleep -Seconds 5
Get-ScheduledTask -TaskName 'Plex Credits Backfill' | Select-Object TaskName, State | Format-Table -AutoSize
Write-Host "Installed to $dst. The first few minutes are spent building the queue (66k items)."
Write-Host "Watch progress:  Get-Content `"$dst\backfill.log`" -Tail 20 -Wait"
