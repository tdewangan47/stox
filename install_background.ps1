<#
.SYNOPSIS
    Installs Stox dependencies, builds the production UI, and registers Windows
    Task Scheduler jobs so Stox runs automatically in the background.

.DESCRIPTION
    Creates two Windows Scheduled Tasks:
      1. StoxBackgroundServer - Starts dashboard_server.py (--no-browser) silently at
         Windows logon, serving both Backend API and Angular UI at http://127.0.0.1:8765.
      2. StoxDailyAnalysis    - Runs main.py Mon-Fri at 09:00 (pre-market),
         14:00 (BTST 2 PM), and 15:45 (post-close EOD).

.EXAMPLE
    .\install_background.ps1
    Full setup: install packages, build Angular UI, register tasks, and start server.

.EXAMPLE
    .\install_background.ps1 -SkipInstall
    Only register/update the scheduled tasks and start the server.

.EXAMPLE
    .\install_background.ps1 -Uninstall
    Remove both Stox scheduled tasks.
#>

param(
    [switch]$SkipInstall,
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

if ($Uninstall) {
    Write-Host "Removing Stox scheduled tasks..." -ForegroundColor Yellow
    Unregister-ScheduledTask -TaskName 'StoxBackgroundServer', 'StoxDailyAnalysis' -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Done. Scheduled tasks removed." -ForegroundColor Green
    exit 0
}

if (-not $SkipInstall) {
    Write-Host "[1/3] Installing Python & Angular dependencies (python stox.py --install)..." -ForegroundColor Cyan
    python stox.py --install
    if ($LASTEXITCODE -ne 0) { throw "stox.py --install failed with exit code $LASTEXITCODE" }

    Write-Host "[2/3] Building Angular production UI (frontend/dist/stox/browser)..." -ForegroundColor Cyan
    Push-Location (Join-Path $root 'frontend')
    try {
        npm run build
        if ($LASTEXITCODE -ne 0) { throw "npm run build failed with exit code $LASTEXITCODE" }
    } finally {
        Pop-Location
    }
}

$pyw = Join-Path $root '.venv\Scripts\pythonw.exe'
if (-not (Test-Path $pyw)) {
    throw "Could not find $pyw. Run without -SkipInstall first."
}

Write-Host "[3/3] Registering Windows Task Scheduler jobs..." -ForegroundColor Cyan

# 1. Always-on background server at Windows logon (windowless, auto-restart)
$srvAction   = New-ScheduledTaskAction -Execute $pyw -Argument 'dashboard_server.py --no-browser' -WorkingDirectory $root
$srvTrigger  = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$srvSettings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -StartWhenAvailable

Register-ScheduledTask `
    -TaskName 'StoxBackgroundServer' `
    -Action $srvAction `
    -Trigger $srvTrigger `
    -Settings $srvSettings `
    -Description 'Runs Stox Dashboard API & UI in background at http://127.0.0.1:8765' `
    -Force | Out-Null

# 2. Scheduled analysis cron (Mon-Fri at 09:00 pre-market, 14:00 BTST, 15:45 EOD)
$anaAction   = New-ScheduledTaskAction -Execute $pyw -Argument 'main.py' -WorkingDirectory $root
$days        = @('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday')
$anaTriggers = @(
    (New-ScheduledTaskTrigger -Weekly -DaysOfWeek $days -At '09:00'),
    (New-ScheduledTaskTrigger -Weekly -DaysOfWeek $days -At '14:00'),
    (New-ScheduledTaskTrigger -Weekly -DaysOfWeek $days -At '15:45')
)
$anaSettings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable

Register-ScheduledTask `
    -TaskName 'StoxDailyAnalysis' `
    -Action $anaAction `
    -Trigger $anaTriggers `
    -Settings $anaSettings `
    -Description 'Runs Stox quantitative analysis & candle sync Mon-Fri at 09:00, 14:00, and 15:45' `
    -Force | Out-Null

# Start the background server immediately if port 8765 is not already listening
$listening = Test-NetConnection -ComputerName 127.0.0.1 -Port 8765 -InformationLevel Quiet -WarningAction SilentlyContinue
if (-not $listening) {
    Start-ScheduledTask -TaskName 'StoxBackgroundServer'
    for ($i = 0; $i -lt 15; $i++) {
        Start-Sleep -Seconds 1
        $listening = Test-NetConnection -ComputerName 127.0.0.1 -Port 8765 -InformationLevel Quiet -WarningAction SilentlyContinue
        if ($listening) { break }
    }
}

Get-ScheduledTask -TaskName 'StoxBackgroundServer', 'StoxDailyAnalysis' | Format-Table TaskName, State -AutoSize
if ($listening) {
    Write-Host "Stox is running and ready at http://127.0.0.1:8765" -ForegroundColor Green
} else {
    Write-Host "ERROR: StoxBackgroundServer did not start listening on port 8765." -ForegroundColor Red
    $logFile = Join-Path $root 'storage\server.log'
    if (Test-Path $logFile) {
        Write-Host "--- Last 20 lines of storage\server.log ---" -ForegroundColor Yellow
        Get-Content $logFile -Tail 20
    }
    exit 1
}
