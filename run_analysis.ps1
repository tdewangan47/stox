<#
.SYNOPSIS
    Interactive Multi-Agent Analysis, Update & Report Generation Runner for NSE Stock Predictor.
.DESCRIPTION
    1. Lets you choose the runtime environment: Windows, WSL, Linux, or macOS.
    2. Checks Python environment and Zerodha Kite Connect session (read-only advisory).
    3. Interactive Wizard: Choose Active DB Stocks (Incremental or Fresh), Specific Symbols, or Portfolio Only.
    4. Syncs split-adjusted historical data and runs the deterministic multi-agent analysis pipeline.
.PARAMETER Platform
    Target runtime environment: auto, windows, wsl, linux, or mac (default: auto).
.PARAMETER Force
    Force reset persistent queue and fresh re-analysis without using cache.
.PARAMETER Symbol
    Specific comma-separated symbol(s) to analyze (e.g. -Symbol "RELIANCE,TCS").
.PARAMETER Portfolio
    Evaluates portfolio holdings and generates Portfolio Holdings Action report.
.PARAMETER Limit
    Optional cap on number of active stocks to analyze (e.g. -Limit 50).
.PARAMETER NonInteractive
    Skip interactive prompts and run immediately with passed flags or defaults.
#>

[CmdletBinding()]
param(
    [ValidateSet("auto", "windows", "wsl", "linux", "mac")]
    [string]$Platform = "auto",
    [switch]$Force,
    [string]$Symbol = "",
    [switch]$Portfolio,
    [int]$Limit = 0,
    [switch]$NonInteractive
)

trap {
    if ($_ -match "PipelineStopped" -or $_ -match "ScriptCmdletBaseExecInterrupt" -or $_.Exception -is [System.Management.Automation.PipelineStoppedException]) {
        Write-Host "`n[STOP] Script stopped by user (Ctrl+C). Cleanup complete." -ForegroundColor Yellow
        exit 0
    }
}

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"

Write-Host "========================================================================" -ForegroundColor Cyan
Write-Host "  NSE MULTI-AGENT STOCK PREDICTOR - INTERACTIVE RUNNER" -ForegroundColor Cyan
Write-Host "========================================================================" -ForegroundColor Cyan

$isInteractive = (-not $NonInteractive) -and (-not $Force) -and ($Symbol -eq "") -and (-not $Portfolio) -and ($Limit -eq 0)

# -----------------------------------------------------------------------------
# STEP 1: Select Runtime Environment (Windows / WSL / Linux / macOS)
# -----------------------------------------------------------------------------
$isUnixHost = ($PSVersionTable.Platform -eq "Unix") -or ($IsLinux -eq $true) -or ($IsMacOS -eq $true)
if ($Platform -eq "auto") {
    if ($isInteractive) {
        Write-Host ""
        Write-Host "   Select Runtime Environment:" -ForegroundColor White
        Write-Host "   [1] Windows (local .venv)" -ForegroundColor Cyan
        Write-Host "   [2] WSL (Ubuntu/Linux via start_wsl_analysis.sh)" -ForegroundColor Green
        Write-Host "   [3] Linux (native .venv / python3)" -ForegroundColor White
        Write-Host "   [4] macOS (native .venv / python3)" -ForegroundColor White
        $defaultEnv = if ($IsMacOS) { "4" } elseif ($IsLinux) { "3" } else { "1" }
        $envChoice = Read-Host "`n   Enter environment [1-4] (Default: $defaultEnv)"
        switch ($envChoice.Trim()) {
            "2" { $Platform = "wsl" }
            "3" { $Platform = "linux" }
            "4" { $Platform = "mac" }
            "1" { $Platform = "windows" }
            default {
                if ($IsMacOS) { $Platform = "mac" }
                elseif ($IsLinux) { $Platform = "linux" }
                else { $Platform = "windows" }
            }
        }
    }
    else {
        if ($IsMacOS) { $Platform = "mac" }
        elseif ($IsLinux) { $Platform = "linux" }
        else { $Platform = "windows" }
    }
}

Write-Host "`n   Runtime Environment: $($Platform.ToUpper())" -ForegroundColor Cyan

# -----------------------------------------------------------------------------
# STEP 2: Interactive Parameter Configuration Wizard
# -----------------------------------------------------------------------------
$runSync = $true
$portfolioOnly = [bool]$Portfolio

if ($isInteractive) {
    Write-Host ""
    Write-Host "------------------------------------------------------------------------" -ForegroundColor DarkCyan
    Write-Host "  ANALYSIS CONFIGURATION WIZARD" -ForegroundColor Cyan
    Write-Host "------------------------------------------------------------------------" -ForegroundColor DarkCyan
    Write-Host "   All 2,400+ NSE stocks live linearly in SQLite (storage/cache.db)." -ForegroundColor DarkGray
    Write-Host "   Only ACTIVE stocks (enabled in Manage Stocks) are analyzed by default." -ForegroundColor DarkGray
    Write-Host ""
    Write-Host "   Select Execution Mode:" -ForegroundColor White
    Write-Host "   [1] All Active DB Stocks - Incremental Analysis (Default, 12h cache)" -ForegroundColor Cyan
    Write-Host "   [2] All Active DB Stocks - Complete Fresh Analysis (--force)" -ForegroundColor White
    Write-Host "   [3] Specific Target Symbol(s) (e.g. RELIANCE,TCS,BEL)" -ForegroundColor White
    Write-Host "   [4] Portfolio Holdings Only (diagnostics for your current holdings)" -ForegroundColor White

    $modeSelect = Read-Host "`n   Enter mode [1-4] (Default: 1)"

    switch ($modeSelect.Trim()) {
        "2" {
            $Force = $true
            Write-Host "   [!] Complete Fresh Analysis selected (--force)." -ForegroundColor Yellow
        }
        "3" {
            $customSyms = Read-Host "   Enter stock symbol(s) comma-separated (e.g. RELIANCE,TCS,BEL)"
            if ($customSyms.Trim()) {
                $Symbol = $customSyms.Trim()
                Write-Host "   Target symbol(s): $Symbol" -ForegroundColor Yellow
            }
        }
        "4" {
            $portfolioOnly = $true
            Write-Host "   Portfolio-Only mode selected." -ForegroundColor Yellow
        }
        default {
            Write-Host "   All Active DB Stocks Incremental Analysis selected." -ForegroundColor Green
        }
    }

    if (-not $portfolioOnly -and $Symbol -eq "") {
        $limInput = Read-Host "`n   Optional: Limit number of stocks to analyze (e.g. 50, or Enter for ALL active)"
        if ($limInput.Trim() -match "^\d+$") {
            $Limit = [int]$limInput.Trim()
            Write-Host "   Scan limit set to first $Limit active stocks." -ForegroundColor Yellow
        }
    }

    if (-not $portfolioOnly) {
        $syncPrompt = Read-Host "`n   Sync split-adjusted historical data before analysis? [Y/n] (Default: Y)"
        if ($syncPrompt -match "^[nN]") {
            $runSync = $false
            Write-Host "   Historical sync skipped." -ForegroundColor DarkGray
        }
    }
    Write-Host "------------------------------------------------------------------------" -ForegroundColor DarkCyan
}

# -----------------------------------------------------------------------------
# WSL Delegation Path
# -----------------------------------------------------------------------------
if ($Platform -eq "wsl") {
    $wslPath = ($ScriptDir -replace "\\", "/")
    if ($wslPath -match "^([A-Za-z]):/(.*)$") {
        $drive = $Matches[1].ToLower()
        $rest = $Matches[2]
        $wslPath = "/mnt/$drive/$rest"
    }

    $wslArgs = @()
    if ($Force) { $wslArgs += "--force" }
    if ($Symbol -and $Symbol.Trim() -ne "") { $wslArgs += "--symbol `"$($Symbol.Trim())`"" }
    if ($Limit -gt 0) { $wslArgs += "--limit $Limit" }
    $argStr = $wslArgs -join " "

    Write-Host "`n[WSL] Launching analysis inside WSL at $wslPath ..." -ForegroundColor Green
    if ($portfolioOnly) {
        wsl bash -lc "cd '$wslPath' && ./.venv-wsl/bin/python tools/kite_portfolio.py --report"
    }
    else {
        wsl bash -lc "cd '$wslPath' && chmod +x start_wsl_analysis.sh && ./start_wsl_analysis.sh $argStr"
    }
    exit $LASTEXITCODE
}

# -----------------------------------------------------------------------------
# Native Windows / Linux / macOS Python Resolution
# -----------------------------------------------------------------------------
if ($Platform -eq "windows" -and (-not $isUnixHost)) {
    $pyExe = Join-Path $ScriptDir ".venv\Scripts\python.exe"
    if (-not (Test-Path $pyExe)) { $pyExe = "python" }
}
else {
    $pyExe = Join-Path $ScriptDir ".venv/bin/python"
    if (-not (Test-Path $pyExe)) { $pyExe = "python3" }
}

Write-Host "`n[1/3] Using Python executable: $pyExe" -ForegroundColor Yellow

# -----------------------------------------------------------------------------
# Historical Data Sync (Optional)
# -----------------------------------------------------------------------------
if ($runSync -and (-not $portfolioOnly)) {
    Write-Host "`n[2/3] Syncing split-adjusted historical data for active DB stocks..." -ForegroundColor Yellow
    try {
        & $pyExe (Join-Path $ScriptDir "tools/historical_data_tools.py") --sync
    }
    catch {
        Write-Host "   Data sync notice: Continuing with existing historical dataset..." -ForegroundColor DarkYellow
    }
}

# -----------------------------------------------------------------------------
# Run Multi-Agent Analysis Pipeline
# -----------------------------------------------------------------------------
if (-not $portfolioOnly) {
    Write-Host "`n[3/3] Running Multi-Agent Analysis Pipeline (active DB stocks, rule-based)..." -ForegroundColor Green
    $mainArgs = @()
    if ($Force) { $mainArgs += "--force" }
    if ($Symbol -and $Symbol.Trim() -ne "") { $mainArgs += @("--symbol", $Symbol.Trim()) }
    if ($Limit -gt 0) { $mainArgs += @("--limit", "$Limit") }

    & $pyExe (Join-Path $ScriptDir "main.py") @mainArgs
}

# -----------------------------------------------------------------------------
# Portfolio Diagnostics Report
# -----------------------------------------------------------------------------
if ($Portfolio -or $portfolioOnly -or (Test-Path (Join-Path $ScriptDir "storage/my_holdings.json")) -or (Test-Path (Join-Path $ScriptDir "storage/kite_token.json"))) {
    Write-Host "`nGenerating Portfolio Diagnostics Report..." -ForegroundColor Green
    try {
        & $pyExe (Join-Path $ScriptDir "tools/kite_portfolio.py") --report
    }
    catch {
        Write-Host "   Notice: Portfolio report generation skipped." -ForegroundColor DarkGray
    }
}

Write-Host ""
Write-Host "========================================================================" -ForegroundColor Cyan
Write-Host "  RUN COMPLETE!" -ForegroundColor Cyan
Write-Host "========================================================================" -ForegroundColor Cyan
