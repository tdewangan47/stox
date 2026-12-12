<#
.SYNOPSIS
    One-click WSL Stock Analysis Launcher for Stox.
.DESCRIPTION
    Opens WSL, activates `.venv-wsl` (creating it if needed), and runs `main.py`
    with per-stock isolated fetching and analysis (`MAX_SYMBOL_WORKERS=1`).
.EXAMPLE
    .\start_wsl_analysis.ps1
    .\start_wsl_analysis.ps1 -Force
    .\start_wsl_analysis.ps1 -Midcap250 -Force
    .\start_wsl_analysis.ps1 -Symbol RELIANCE,TCS
#>

param(
    [switch]$Force,
    [switch]$Midcap250,
    [switch]$AllNse,
    [string]$Symbol = "",
    [int]$Limit = 0,
    [int]$Workers = 4,
    [string]$Distro = "",
    [switch]$NoPause
)

$ErrorActionPreference = "Stop"

# Resolve repository root and convert Windows path -> WSL /mnt/<drive>/... path
$WinRepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
if ($WinRepoRoot -match '^([A-Za-z]):\\(.*)$') {
    $DriveLetter = $Matches[1].ToLower()
    $RestPath = $Matches[2] -replace '\\', '/'
    $WslRepoRoot = "/mnt/$DriveLetter/$RestPath"
} else {
    throw "Could not convert Windows path '$WinRepoRoot' to WSL path."
}

# Build main.py arguments
$PyArgs = @()
if ($Force)     { $PyArgs += "--force" }
if ($Midcap250) { $PyArgs += "--midcap-250" }
if ($AllNse)    { $PyArgs += "--all-nse" }
if ($Symbol)    { $PyArgs += "--symbol"; $PyArgs += $Symbol }
if ($Limit -gt 0) { $PyArgs += "--limit"; $PyArgs += "$Limit" }
$PyArgStr = ($PyArgs -join " ")

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  Stox One-Click WSL Stock Analysis Launcher" -ForegroundColor Cyan
Write-Host "  Repo (WSL): $WslRepoRoot" -ForegroundColor DarkGray
Write-Host "  Args:       $PyArgStr" -ForegroundColor DarkGray
Write-Host "============================================================" -ForegroundColor Cyan

# Delegate to the shared Linux/WSL launcher (`start_wsl_analysis.sh`) so Linux & Windows stay in sync
$BashCmd = if ($PyArgStr) {
    "MAX_SYMBOL_WORKERS=$Workers bash '$WslRepoRoot/start_wsl_analysis.sh' $PyArgStr"
} else {
    "MAX_SYMBOL_WORKERS=$Workers bash '$WslRepoRoot/start_wsl_analysis.sh'"
}

$WslArgs = @()
if ($Distro) {
    $WslArgs += "-d"
    $WslArgs += $Distro
}
$WslArgs += "bash"
$WslArgs += "-c"
$WslArgs += $BashCmd

& wsl.exe @WslArgs
$ExitCode = $LASTEXITCODE

if (-not $NoPause) {
    Write-Host ""
    if ($ExitCode -eq 0) {
        Write-Host "Analysis completed successfully." -ForegroundColor Green
    } else {
        Write-Host "Analysis exited with code $ExitCode." -ForegroundColor Red
    }
    Read-Host "Press Enter to close"
}

exit $ExitCode
