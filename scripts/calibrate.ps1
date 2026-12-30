<#
Auto-calibrates horizontal mouse sensitivity (px_per_deg) in Honkai: Star Rail.
Must be run via elevated PowerShell while Honkai: Star Rail is in the foreground
in normal exploration mode (not in menu/dialogue/map).
#>
param(
    [int]$TestDx = 2400
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$rootDir = Split-Path -Parent $scriptDir
$venvPy = Join-Path $rootDir ".venv\Scripts\python.exe"
$py = if (Test-Path $venvPy) { $venvPy } else { "python" }
$ctrl = Join-Path $scriptDir "hsr_ctrl.ps1"
$obs = Join-Path $scriptDir "observe.py"
$calPath = Join-Path $scriptDir "calibration.json"

function Get-Obs {
    $raw = & $py $obs --json
    if ($LASTEXITCODE -ne 0) { throw "observe.py failed: $raw" }
    return ($raw | ConvertFrom-Json)
}

function Angle-Diff([double]$a, [double]$b) {
    # Signed shortest clockwise angle from a to b in (-180, 180]
    $d = ($b - $a + 540.0) % 360.0 - 180.0
    return $d
}

$s0 = Get-Obs
if (-not $s0.is_game) {
    throw "ERR:NOT_FOREGROUND:$($s0.foreground)"
}

# Align character arrow with camera direction via brief W tap
& $ctrl "key:w,90" "sleep:400" | Out-Null
$s1 = Get-Obs
if ($s1.heading_iou -lt 0.45) {
    throw "Minimap arrow not clearly visible (IoU=$($s1.heading_iou)). Enter exploration mode first."
}

# Rotate clockwise by TestDx, then tap W briefly to align character arrow with new camera direction
& $ctrl "turn:$TestDx,0" "sleep:250" "key:w,90" "sleep:400" | Out-Null
$s2 = Get-Obs
if ($s2.heading_iou -lt 0.45) {
    throw "Post-turn minimap arrow not clearly visible (IoU=$($s2.heading_iou))."
}

$delta1 = Angle-Diff $s1.heading_deg $s2.heading_deg
if ($delta1 -le 5) {
    throw "Rotation too small or wrapped unexpectedly: $($s1.heading_deg) -> $($s2.heading_deg) (delta=$delta1)"
}

# Rotate back counter-clockwise by -TestDx to return near original view & double-check
& $ctrl "turn:-$TestDx,0" "sleep:250" "key:w,90" "sleep:400" | Out-Null
$s3 = Get-Obs
$delta2 = -(Angle-Diff $s2.heading_deg $s3.heading_deg)

$avgDelta = if ($delta2 -gt 5) { ($delta1 + $delta2) / 2.0 } else { $delta1 }
$pxPerDeg = [Math]::Round($TestDx / $avgDelta, 2)

$cal = @{
    resolution = @(2560, 1440)
    px_per_deg = $pxPerDeg
    turn_step_px = 45
    calibrated_at = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ssK")
    notes = "Live calibrated with TestDx=${TestDx}: CW=$($s1.heading_deg)->$($s2.heading_deg) (${delta1} deg), CCW=$($s2.heading_deg)->$($s3.heading_deg) (${delta2} deg), avg=${avgDelta} deg => $pxPerDeg px/deg"
}
$cal | ConvertTo-Json -Depth 4 | Set-Content -Path $calPath -Encoding UTF8
Write-Output ("CALIBRATED: px_per_deg=$pxPerDeg (delta1=${delta1}deg, delta2=${delta2}deg)")
