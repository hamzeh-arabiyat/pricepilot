<#
.SYNOPSIS
  Windows version of the Makefile. Example: .\scripts\tasks.ps1 demo
#>
param(
    [Parameter(Position = 0)]
    [ValidateSet("help", "setup", "demo", "full", "run", "train", "optimize", "evaluate", "report",
        "snapshot", "test", "lint", "format", "screenshots", "docker", "clean")]
    [string]$Task = "help"
)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

function Invoke-Step {
    param([string]$Program, [string[]]$Arguments)
    # uv writes progress to stderr, which "Stop" would treat as a failure when output is redirected.
    $ErrorActionPreference = "Continue"
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
function Invoke-Project { Invoke-Step "uv" (@("run", "--no-sync") + $args) }

if ($Task -notin "help", "docker", "clean" -and -not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "uv is not installed. Install it with: winget install astral-sh.uv"
    Write-Host "Then open a new terminal and try again."
    exit 1
}

# Windows cannot load a library whose full path is longer than 260 characters.
$folder = (Get-Location).Path
if ($Task -eq "setup" -and $folder.Length -gt 120) {
    Write-Host "This folder's path is too long for some Windows libraries ($($folder.Length) characters)."
    Write-Host "Put the project in a short folder such as C:\dev\pricepilot and run setup there."
    exit 1
}

switch ($Task) {
    "help" { Write-Host "Tasks: setup demo full run train optimize evaluate report snapshot test lint format screenshots docker clean" }
    "setup" { Invoke-Step "uv" @("sync", "--frozen", "--extra", "embedded") }
    "demo" { Invoke-Project pricepilot demo }
    "full" {
        $previous = $env:PRICEPILOT_SCALE
        $env:PRICEPILOT_SCALE = "full"
        try { Invoke-Project pricepilot demo "--force" } finally { $env:PRICEPILOT_SCALE = $previous }
    }
    "run" { Invoke-Project python scripts/run_local.py }
    "test" { Invoke-Project pytest "--cov" "--cov-report=term-missing" }
    "lint" { Invoke-Project ruff check .; Invoke-Project ruff format "--check" . }
    "format" { Invoke-Project ruff check "--fix" .; Invoke-Project ruff format . }
    "screenshots" { Invoke-Project python scripts/screenshots.py }
    "docker" { Invoke-Step "docker" @("compose", "up", "--build") }
    "clean" {
        foreach ($folder in "data", "artifacts", ".pgdata") {
            if (Test-Path $folder) { Remove-Item -Recurse -Force $folder }
        }
    }
    default { Invoke-Project pricepilot $Task }
}
