<#
.SYNOPSIS
  One-click Windows setup & environment verification for HSR Achievement Agent.
.DESCRIPTION
  1. Verifies Administrator privileges, Python 3.10+, and Node.js 20+.
  2. Installs Python dependencies from requirements.txt.
  3. Initializes local gitignored progress/ templates, config.local.json (auto-detecting StarRail.exe),
     and profile.local.json (character box & chest-finder fallback preferences).
  4. Runs scripts/doctor.py to report readiness and next steps.
#>
param(
    [switch]$SkipPip
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $RepoRoot

Write-Host "=== HSR Agent One-Click Setup ===" -ForegroundColor Cyan

# 1. Check Administrator privilege
$isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)
if (-not $isAdmin) {
    Write-Warning "Current shell is NOT elevated (Administrator). StarRail.exe runs elevated, so Win32 automation requires an Administrator terminal."
}

# 2. Check Python & Node
$pyCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $pyCmd) {
    Write-Error "Python 3.10+ not found in PATH. Please install Python 3.10+ first."
    exit 1
}
$nodeCmd = Get-Command node -ErrorAction SilentlyContinue
if (-not $nodeCmd) {
    Write-Warning "Node.js 20+ not found in PATH (needed for Bilibili guide fetching and achievement sync)."
}

# 3. Install Python requirements
if (-not $SkipPip) {
    Write-Host "[1/3] Installing Python dependencies..." -ForegroundColor Yellow
    python -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) {
        Write-Error "pip install failed. Please check your Python environment."
        exit $LASTEXITCODE
    }
} else {
    Write-Host "[1/3] Skipping pip install (-SkipPip)." -ForegroundColor DarkGray
}

# 4. Initialize gitignored progress/ templates (never overwrite existing personal progress)
Write-Host "[2/3] Initializing local progress/ templates..." -ForegroundColor Yellow
New-Item -ItemType Directory -Path (Join-Path $RepoRoot "progress\sessions") -Force | Out-Null
$tplPairs = @(
    @("templates\status.md", "progress\status.md"),
    @("templates\daily-plan.md", "progress\daily-plan.md"),
    @("templates\retrospectives.md", "progress\retrospectives.md")
)
foreach ($pair in $tplPairs) {
    $src = Join-Path $RepoRoot $pair[0]
    $dst = Join-Path $RepoRoot $pair[1]
    if ((Test-Path $src) -and (-not (Test-Path $dst))) {
        Copy-Item $src $dst
        Write-Host "  Created $($pair[1])"
    }
}

# 5. Auto-detect StarRail.exe, initialize config.local.json & profile.local.json, and run full doctor check
Write-Host "[3/3] Running auto-config & environment doctor..." -ForegroundColor Yellow
python scripts/doctor.py --auto-config
$docExit = $LASTEXITCODE

Write-Host ""
Write-Host "Next steps:" -ForegroundColor Cyan
Write-Host "  1. (Optional) Edit profile.local.json to mark owned helper characters (e.g. The Herta / Topaz / Acheron)."
Write-Host "  2. Launch Star Rail (16:9 fullscreen or windowed), enter the overworld, and run: .\scripts\calibrate.ps1"
Write-Host "  3. Safety kill switch is always active: press F12 or slam mouse to top-left corner (0,0) to abort immediately."
exit $docExit
