<#
.SYNOPSIS
  Re-runs Plex credits detection on every movie and TV episode that has no credits marker.

.DESCRIPTION
  Written 2026-11-25 to recover from a broken credits model (model_v1.pb was 0 bytes).
  Many items got flagged "failed too many times" and Plex won't retry them on its own.
  This script calls PUT /library/metadata/{id}/credits?force=1, which bypasses that flag.

  - Sends one job at a time and waits for Plex to finish it before sending the next.
  - Watched items go first: shows and movies sorted by most recent viewing, then the rest.
  - Resumable: finished items are written to done.tsv; delete that file to start over.
  - Stop it cleanly by creating a file named STOP in the script folder.
  - Writes status.json locally, and to -RemoteStatus (e.g. a NAS share) so progress can be checked remotely.

  Compatible with Windows PowerShell 5.1.
#>
param(
    [string]$Server = 'http://127.0.0.1:32400',
    [int[]]$MovieSections = @(7),   # your section ids: open http://SERVER:32400/library/sections
    [int[]]$ShowSections  = @(4),
    [string]$RemoteStatus = '',     # optional, e.g. '\\NAS\Media\_scripts\status.json'
    [int]$JobTimeoutMinutes = 20,
    [int]$MaxItems = 0          # testing: stop after this many items (0 = no limit)
)

$ErrorActionPreference = 'Stop'
$Dir      = Split-Path -Parent $MyInvocation.MyCommand.Path
$DoneFile = Join-Path $Dir 'done.tsv'
$LogFile  = Join-Path $Dir 'backfill.log'
$StopFile = Join-Path $Dir 'STOP'
$Status   = Join-Path $Dir 'status.json'

function Write-Log([string]$msg) {
    $line = '{0:yyyy-MM-dd HH:mm:ss} {1}' -f (Get-Date), $msg
    Add-Content -Path $LogFile -Value $line -Encoding UTF8
    Write-Host $line
}

# Only one copy at a time.
$mutex = New-Object System.Threading.Mutex($false, 'Global\PlexCreditsBackfill')
if (-not $mutex.WaitOne(0)) { Write-Host 'Another backfill instance is already running.'; exit 0 }

# The Plex token lives in the registry of the user running PMS.
$Token = (Get-ItemProperty 'HKCU:\Software\Plex, Inc.\Plex Media Server' -Name PlexOnlineToken -ErrorAction SilentlyContinue).PlexOnlineToken
if (-not $Token) { Write-Log 'WARNING: no PlexOnlineToken in registry; relying on allowedNetworks.' }

function Invoke-Plex([string]$path, [string]$method = 'GET') {
    # Retries forever when Plex is down (restart/update), so a long run survives it.
    $uri = $Server + $path
    $headers = @{ Accept = 'application/xml' }
    if ($Token) { $headers['X-Plex-Token'] = $Token }
    $wait = 15
    while ($true) {
        try {
            $r = Invoke-WebRequest -Uri $uri -Method $method -Headers $headers -UseBasicParsing -TimeoutSec 120
            if ($r.Content -and $r.Content.TrimStart().StartsWith('<')) { return [xml]$r.Content }
            return $null
        } catch {
            $code = $null
            if ($_.Exception.Response) { $code = [int]$_.Exception.Response.StatusCode }
            if ($code -eq 404) { return $null }           # item deleted since the queue was built
            Write-Log ("Plex request failed ({0}): {1} -- retrying in {2}s" -f $path, $_.Exception.Message, $wait)
            Start-Sleep -Seconds $wait
            $wait = [Math]::Min($wait * 2, 300)
        }
    }
}

function Get-SectionItems([int]$key, [int]$type) {
    $items = @(); $start = 0; $size = 1000
    do {
        $mc = (Invoke-Plex "/library/sections/$key/all?type=$type&X-Plex-Container-Start=$start&X-Plex-Container-Size=$size").MediaContainer
        $page = @($mc.Video)
        $items += $page
        $start += $size
    } while ($page.Count -eq $size)
    return $items
}

function Test-HasCredits([string]$ratingKey) {
    $x = Invoke-Plex "/library/metadata/${ratingKey}?includeMarkers=1"
    if (-not $x) { return $null }
    $v = $x.MediaContainer.Video
    foreach ($m in @($v.Marker)) { if ($m -and $m.type -eq 'credits') { return $true } }
    return $false
}

function Test-CreditsActivity {
    $a = (Invoke-Plex '/activities').MediaContainer.Activity
    foreach ($x in @($a)) { if ($x -and $x.type -match 'credits') { return $true } }
    return $false
}

function Wait-CreditsIdle([int]$timeoutMin) {
    $deadline = (Get-Date).AddMinutes($timeoutMin)
    while ((Test-CreditsActivity) -and (Get-Date) -lt $deadline) { Start-Sleep -Seconds 3 }
}

function Write-Status($o) {
    $json = $o | ConvertTo-Json
    Set-Content -Path $Status -Value $json -Encoding UTF8
    if ($RemoteStatus) { try { Set-Content -Path $RemoteStatus -Value $json -Encoding UTF8 } catch { } }
}

function Test-ServerIdle {
    $sessions = [int](Invoke-Plex '/status/sessions').MediaContainer.size
    $acts = @((Invoke-Plex '/activities').MediaContainer.Activity | Where-Object { $_ -and $_.type })
    return ($sessions -eq 0 -and $acts.Count -eq 0)
}

function Wait-AllActivitiesDone([int]$timeoutMin) {
    $deadline = (Get-Date).AddMinutes($timeoutMin)
    Start-Sleep -Seconds 20
    while ((Get-Date) -lt $deadline) {
        $acts = @((Invoke-Plex '/activities').MediaContainer.Activity | Where-Object { $_ -and $_.type })
        if ($acts.Count -eq 0) { return }
        Start-Sleep -Seconds 30
    }
}

function Invoke-IdleMaintenance {
    # Runs once, after the backfill completes: Optimize Database, then Clean Bundles.
    # Waits until nobody is streaming and Plex has no other activity, checked twice 10 minutes apart.
    $flag = Join-Path $Dir 'maintenance-done.txt'
    if (Test-Path $flag) { Write-Log 'Maintenance already done earlier; skipping.'; return }
    while ($true) {
        if (Test-Path $StopFile) { Write-Log 'STOP file found while waiting for idle; maintenance not run.'; return }
        if (Test-ServerIdle) { Start-Sleep -Seconds 600; if (Test-ServerIdle) { break } }
        else { Start-Sleep -Seconds 600 }
    }
    Write-Log 'Server idle: starting Optimize Database.'
    Invoke-Plex '/library/optimize?async=1' 'PUT' | Out-Null
    Wait-AllActivitiesDone 240
    Write-Log 'Optimize finished: starting Clean Bundles.'
    Invoke-Plex '/library/clean/bundles' 'PUT' | Out-Null
    Wait-AllActivitiesDone 240
    Set-Content -Path $flag -Value (Get-Date).ToString('s')
    Write-Status ([ordered]@{ updated = (Get-Date).ToString('s'); finished = $true; maintenance = 'done' })
    Write-Log 'Maintenance complete (Optimize Database + Clean Bundles).'
}

# ---------------- build queue ----------------
Write-Log "Backfill starting (server $Server)."
$done = @{}
if (Test-Path $DoneFile) {
    foreach ($l in Get-Content $DoneFile) { $k = ($l -split "`t")[0]; if ($k) { $done[$k] = $true } }
}
Write-Log ("{0} items already finished in done.tsv." -f $done.Count)

$rows = New-Object System.Collections.Generic.List[object]
foreach ($s in $MovieSections) {
    foreach ($v in Get-SectionItems $s 1) {
        $rows.Add([pscustomobject]@{ key = [string]$v.ratingKey; label = $v.title; group = 'm' + $v.ratingKey
            score = [int64]("0" + $v.lastViewedAt); added = [int64]("0" + $v.addedAt); season = 0; ep = 0 })
    }
}
foreach ($s in $ShowSections) {
    $eps = Get-SectionItems $s 4
    $showScore = @{}; $showAdded = @{}
    foreach ($v in $eps) {
        $g = [string]$v.grandparentRatingKey
        $lv = [int64]("0" + $v.lastViewedAt); $ad = [int64]("0" + $v.addedAt)
        if (-not $showScore.ContainsKey($g) -or $lv -gt $showScore[$g]) { $showScore[$g] = $lv }
        if (-not $showAdded.ContainsKey($g) -or $ad -gt $showAdded[$g]) { $showAdded[$g] = $ad }
    }
    foreach ($v in $eps) {
        $g = [string]$v.grandparentRatingKey
        $rows.Add([pscustomobject]@{ key = [string]$v.ratingKey
            label = ('{0} S{1:00}E{2:00} {3}' -f $v.grandparentTitle, [int]("0" + $v.parentIndex), [int]("0" + $v.index), $v.title)
            group = 's' + $g; score = $showScore[$g]; added = $showAdded[$g]
            season = [int]("0" + $v.parentIndex); ep = [int]("0" + $v.index) })
    }
}
$queue = @($rows | Where-Object { -not $done.ContainsKey($_.key) } |
    Sort-Object @{e = 'score'; Descending = $true }, @{e = 'added'; Descending = $true }, group, season, ep)
$total = $rows.Count
Write-Log ("Queue: {0} items to check ({1} total in library)." -f $queue.Count, $total)

# ---------------- process ----------------
$stats = @{ checked = 0; alreadyHad = 0; added = 0; noneFound = 0; jobs = 0 }
$jobSeconds = New-Object System.Collections.Generic.List[double]
$started = Get-Date

foreach ($it in $queue) {
    if (Test-Path $StopFile) { Write-Log 'STOP file found; exiting.'; break }
    if ($MaxItems -gt 0 -and $stats.checked -ge $MaxItems) { Write-Log "MaxItems ($MaxItems) reached; exiting."; break }

    $has = Test-HasCredits $it.key
    $result = $null
    if ($null -eq $has) {
        $result = 'gone'
    } elseif ($has) {
        $result = 'had'; $stats.alreadyHad++
    } else {
        Wait-CreditsIdle $JobTimeoutMinutes          # don't pile onto Plex's own nightly jobs
        $t0 = Get-Date
        Invoke-Plex "/library/metadata/$($it.key)/credits?force=1&manual=1" 'PUT' | Out-Null
        # Wait for the job to appear (up to 60s), then for it to finish.
        $appear = (Get-Date).AddSeconds(60)
        while (-not (Test-CreditsActivity) -and (Get-Date) -lt $appear) { Start-Sleep -Seconds 2 }
        Wait-CreditsIdle $JobTimeoutMinutes
        Start-Sleep -Seconds 3                         # let Plex finish writing the marker
        $secs = ((Get-Date) - $t0).TotalSeconds
        $jobSeconds.Add($secs); $stats.jobs++
        if (Test-HasCredits $it.key) { $result = 'added'; $stats.added++ } else { $result = 'none'; $stats.noneFound++ }
        Write-Log ("{0,-5} {1,6:N0}s  [{2}] {3}" -f $result, $secs, $it.key, $it.label)
    }
    $stats.checked++
    Add-Content -Path $DoneFile -Value ("{0}`t{1}`t{2:s}" -f $it.key, $result, (Get-Date)) -Encoding UTF8

    if ($stats.checked % 10 -eq 0 -or $result -eq 'added' -or $result -eq 'none') {
        $remaining = $queue.Count - $stats.checked
        $avgJob = 0; if ($jobSeconds.Count) { $avgJob = ($jobSeconds | Measure-Object -Average).Average }
        $jobRatio = 1; if ($stats.checked) { $jobRatio = $stats.jobs / $stats.checked }
        $etaHours = [Math]::Round($remaining * $jobRatio * $avgJob / 3600, 1)
        Write-Status ([ordered]@{
            updated = (Get-Date).ToString('s'); startedRun = $started.ToString('s')
            libraryTotal = $total; finishedBeforeRun = $done.Count; queueThisRun = $queue.Count
            checked = $stats.checked; alreadyHadCredits = $stats.alreadyHad; creditsAdded = $stats.added
            jobsNoCreditsFound = $stats.noneFound; avgJobSeconds = [Math]::Round($avgJob, 1)
            remaining = $remaining; etaHours = $etaHours; current = $it.label })
    }
}

Write-Log ("Run ended. checked={0} had={1} added={2} none={3}" -f $stats.checked, $stats.alreadyHad, $stats.added, $stats.noneFound)
if ($stats.checked -eq $queue.Count) {
    Write-Status ([ordered]@{ updated = (Get-Date).ToString('s'); finished = $true; libraryTotal = $total
        creditsAdded = $stats.added; jobsNoCreditsFound = $stats.noneFound; maintenance = 'waiting for idle' })
    Write-Log 'All items processed. Waiting for the server to go idle to run database maintenance.'
    Invoke-IdleMaintenance
    Write-Log 'Done. You can unregister the scheduled task.'
}
$mutex.ReleaseMutex()
