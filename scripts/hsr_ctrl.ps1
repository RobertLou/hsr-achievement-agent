param(
    [Parameter(ValueFromRemainingArguments=$true)]
    [string[]]$Cmds
)

Add-Type -AssemblyName System.Drawing
Add-Type -ReferencedAssemblies System.Drawing -TypeDefinition @"
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

public class HsrInputV2 {
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int count);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint dwFlags, int dx, int dy, int dwData, UIntPtr dwExtraInfo);
    [DllImport("user32.dll")] public static extern void keybd_event(byte bVk, byte bScan, uint dwFlags, UIntPtr dwExtraInfo);
    [DllImport("user32.dll")] public static extern uint MapVirtualKey(uint uCode, uint uMapType);

    private const uint MOUSEEVENTF_MOVE = 0x0001;
    private const uint MOUSEEVENTF_LEFTDOWN = 0x0002;
    private const uint MOUSEEVENTF_LEFTUP = 0x0004;
    private const uint MOUSEEVENTF_RIGHTDOWN = 0x0008;
    private const uint MOUSEEVENTF_RIGHTUP = 0x0010;
    private const uint MOUSEEVENTF_WHEEL = 0x0800;
    private const uint KEYEVENTF_EXTENDEDKEY = 0x0001;
    private const uint KEYEVENTF_KEYUP = 0x0002;

    static HsrInputV2() {
        SetProcessDPIAware();
    }

    private static readonly Dictionary<string, byte> KeyMap = new Dictionary<string, byte>(StringComparer.OrdinalIgnoreCase) {
        {"w", 0x57}, {"a", 0x41}, {"s", 0x53}, {"d", 0x44},
        {"e", 0x45}, {"f", 0x46}, {"q", 0x51}, {"r", 0x52},
        {"m", 0x4D}, {"j", 0x4A}, {"b", 0x42}, {"c", 0x43},
        {"v", 0x56}, {"z", 0x5A}, {"t", 0x54}, {"u", 0x55},
        {"1", 0x31}, {"2", 0x32}, {"3", 0x33}, {"4", 0x34}, {"5", 0x35},
        {"space", 0x20}, {"esc", 0x1B}, {"enter", 0x0D}, {"tab", 0x09},
        {"shift", 0x10}, {"ctrl", 0x11}, {"alt", 0x12},
        {"up", 0x26}, {"down", 0x28}, {"left", 0x25}, {"right", 0x27}
    };

    private static bool IsExtended(byte vk) {
        return vk == 0x25 || vk == 0x26 || vk == 0x27 || vk == 0x28;
    }

    public static string ForegroundTitle() {
        IntPtr h = GetForegroundWindow();
        var sb = new StringBuilder(256);
        GetWindowText(h, sb, 256);
        return sb.ToString();
    }

    public static bool IsGameForeground() {
        string title = ForegroundTitle().Trim();
        return title == "\u5d29\u574f\uff1a\u661f\u7a79\u94c1\u9053" || title == "Honkai: Star Rail";
    }

    public static void EnsureGameForeground() {
        if (!IsGameForeground()) {
            throw new InvalidOperationException("ERR:NOT_FOREGROUND:" + ForegroundTitle());
        }
    }

    private static List<byte> ParseCombo(string combo) {
        string[] parts = combo.Split('+');
        var vks = new List<byte>();
        foreach (string p in parts) {
            byte vk;
            if (!KeyMap.TryGetValue(p.Trim(), out vk)) throw new ArgumentException("Unknown key: " + p);
            vks.Add(vk);
        }
        return vks;
    }

    private static void PressKeys(List<byte> vks) {
        foreach (byte vk in vks) {
            byte scan = (byte)MapVirtualKey(vk, 0);
            uint flags = IsExtended(vk) ? KEYEVENTF_EXTENDEDKEY : 0u;
            keybd_event(vk, scan, flags, UIntPtr.Zero);
        }
    }

    private static void ReleaseKeys(List<byte> vks) {
        for (int i = vks.Count - 1; i >= 0; i--) {
            byte vk = vks[i];
            byte scan = (byte)MapVirtualKey(vk, 0);
            uint flags = KEYEVENTF_KEYUP | (IsExtended(vk) ? KEYEVENTF_EXTENDEDKEY : 0u);
            keybd_event(vk, scan, flags, UIntPtr.Zero);
        }
    }

    public static void KeyHold(string combo, int holdMs) {
        var vks = ParseCombo(combo);
        PressKeys(vks);
        try {
            Thread.Sleep(holdMs);
        } finally {
            ReleaseKeys(vks);
        }
    }

    public static bool CheckFTemplate(int bx1, int by1, int bw, int bh, int[] ptsFlat, int tol, double threshold) {
        using (var bmp = new Bitmap(bw, bh, PixelFormat.Format24bppRgb))
        using (var g = Graphics.FromImage(bmp)) {
            g.CopyFromScreen(bx1, by1, 0, 0, new Size(bw, bh), CopyPixelOperation.SourceCopy);
            int count = ptsFlat.Length / 5;
            int hits = 0;
            for (int i = 0; i < count; i++) {
                int x = ptsFlat[i * 5] - bx1;
                int y = ptsFlat[i * 5 + 1] - by1;
                if (x < 0 || x >= bw || y < 0 || y >= bh) continue;
                Color c = bmp.GetPixel(x, y);
                if (Math.Abs(c.R - ptsFlat[i * 5 + 2]) <= tol &&
                    Math.Abs(c.G - ptsFlat[i * 5 + 3]) <= tol &&
                    Math.Abs(c.B - ptsFlat[i * 5 + 4]) <= tol) {
                    hits++;
                }
            }
            return ((double)hits / Math.Max(1, count)) >= threshold;
        }
    }

    public static string WalkUntilF(string combo, int maxMs, int pollMs, int bx1, int by1, int bw, int bh, int[] ptsFlat, int tol, double threshold) {
        var vks = ParseCombo(combo);
        // Immediate pre-check before moving
        if (CheckFTemplate(bx1, by1, bw, bh, ptsFlat, tol, threshold)) {
            return "STOPPED:F_PROMPT:0ms";
        }
        var sw = Stopwatch.StartNew();
        PressKeys(vks);
        try {
            while (sw.ElapsedMilliseconds < maxMs) {
                Thread.Sleep(pollMs);
                if (!IsGameForeground()) {
                    return "ERR:NOT_FOREGROUND:" + ForegroundTitle();
                }
                if (CheckFTemplate(bx1, by1, bw, bh, ptsFlat, tol, threshold)) {
                    return "STOPPED:F_PROMPT:" + sw.ElapsedMilliseconds + "ms";
                }
            }
            return "STOPPED:TIMEOUT:" + sw.ElapsedMilliseconds + "ms";
        } finally {
            ReleaseKeys(vks);
        }
    }

    public static void ClickAt(int x, int y, string btn, int holdMs) {
        SetCursorPos(x, y);
        Thread.Sleep(60);
        uint down = btn == "right" ? MOUSEEVENTF_RIGHTDOWN : MOUSEEVENTF_LEFTDOWN;
        uint up = btn == "right" ? MOUSEEVENTF_RIGHTUP : MOUSEEVENTF_LEFTUP;
        mouse_event(down, 0, 0, 0, UIntPtr.Zero);
        Thread.Sleep(holdMs);
        mouse_event(up, 0, 0, 0, UIntPtr.Zero);
    }

    public static void MoveTo(int x, int y) {
        SetCursorPos(x, y);
    }

    public static void Turn(int dx, int dy, int steps) {
        if (steps < 1) steps = 1;
        int accX = 0, accY = 0;
        for (int i = 1; i <= steps; i++) {
            int targetX = (int)Math.Round(dx * (double)i / steps);
            int targetY = (int)Math.Round(dy * (double)i / steps);
            int stepX = targetX - accX;
            int stepY = targetY - accY;
            if (stepX != 0 || stepY != 0) {
                mouse_event(MOUSEEVENTF_MOVE, stepX, stepY, 0, UIntPtr.Zero);
            }
            accX = targetX;
            accY = targetY;
            Thread.Sleep(15);
        }
    }

    public static void Drag(int x1, int y1, int x2, int y2, int durationMs) {
        SetCursorPos(x1, y1);
        Thread.Sleep(50);
        mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, UIntPtr.Zero);
        int steps = Math.Max(8, durationMs / 16);
        for (int i = 1; i <= steps; i++) {
            int x = (int)Math.Round(x1 + (x2 - x1) * (double)i / steps);
            int y = (int)Math.Round(y1 + (y2 - y1) * (double)i / steps);
            SetCursorPos(x, y);
            Thread.Sleep(Math.Max(10, durationMs / steps));
        }
        mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, UIntPtr.Zero);
    }

    public static void ScrollWheel(int delta) {
        mouse_event(MOUSEEVENTF_WHEEL, 0, 0, delta, UIntPtr.Zero);
    }
}
"@

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$calPath = Join-Path $scriptDir "calibration.json"
$fTplPath = Join-Path $scriptDir "f_template.json"

$pxPerDeg = 35.5
$turnStepPx = 45.0
if (Test-Path $calPath) {
    $cal = Get-Content $calPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($cal.px_per_deg) { $pxPerDeg = [double]$cal.px_per_deg }
    if ($cal.turn_step_px) { $turnStepPx = [double]$cal.turn_step_px }
}

$fTplLoaded = $null
function Load-FTemplate {
    if ($script:fTplLoaded) { return $script:fTplLoaded }
    if (-not (Test-Path $fTplPath)) { throw "Missing f_template.json at $fTplPath" }
    $j = Get-Content $fTplPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $flat = New-Object System.Collections.Generic.List[int]
    foreach ($pt in $j.points) {
        $flat.Add([int]$pt[0]); $flat.Add([int]$pt[1])
        $flat.Add([int]$pt[2]); $flat.Add([int]$pt[3]); $flat.Add([int]$pt[4])
    }
    $bx1 = [int]$j.bbox[0]; $by1 = [int]$j.bbox[1]
    $bw = [int]$j.bbox[2] - $bx1; $bh = [int]$j.bbox[3] - $by1
    $script:fTplLoaded = @{
        bx1 = $bx1; by1 = $by1; bw = $bw; bh = $bh
        pts = $flat.ToArray(); tol = [int]$j.color_tol; threshold = [double]$j.threshold
    }
    return $script:fTplLoaded
}

function Test-IsAdmin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $p = New-Object Security.Principal.WindowsPrincipal($id)
    return $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Test-GameNeedsAdmin {
    if (Test-IsAdmin) { return $false }
    $sr = Get-Process -Name StarRail -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $sr) { return $false }
    try {
        return [string]::IsNullOrEmpty($sr.Path)
    } catch {
        return $true
    }
}

foreach ($cmd in $Cmds) {
    $parts = $cmd.Split(':', 2)
    $op = $parts[0].ToLower()
    $arg = if ($parts.Length -gt 1) { $parts[1] } else { "" }
    if ($op -ne "sleep" -and $op -ne "fg" -and $op -ne "preflight" -and $op -ne "focus") {
        [HsrInputV2]::EnsureGameForeground()
        if (Test-GameNeedsAdmin) {
            throw "ERR:NOT_ADMIN_FOR_ELEVATED_GAME (StarRail.exe is elevated; restart Antigravity / windows-mcp as Administrator)"
        }
    }
    switch ($op) {
        "fg" {
            Write-Output ("FG:" + [HsrInputV2]::ForegroundTitle())
        }
        "preflight" {
            $sr = Get-Process -Name StarRail -ErrorAction SilentlyContinue | Select-Object -First 1
            $info = [ordered]@{
                is_admin = (Test-IsAdmin)
                starrail_running = [bool]$sr
                starrail_needs_admin = (Test-GameNeedsAdmin)
                foreground = [HsrInputV2]::ForegroundTitle()
                is_game_foreground = [HsrInputV2]::IsGameForeground()
                px_per_deg = $pxPerDeg
            }
            Write-Output ($info | ConvertTo-Json -Compress)
        }
        "focus" {
            $sr = Get-Process -Name StarRail -ErrorAction Stop | Select-Object -First 1
            [HsrInputV2]::ShowWindow($sr.MainWindowHandle, 9) | Out-Null
            [HsrInputV2]::SetForegroundWindow($sr.MainWindowHandle) | Out-Null
            Start-Sleep -Milliseconds 300
            Write-Output ("FG:" + [HsrInputV2]::ForegroundTitle())
        }
        "key" {
            $a = $arg.Split(',')
            $k = $a[0]
            $ms = if ($a.Length -gt 1) { [int]$a[1] } else { 80 }
            [HsrInputV2]::KeyHold($k, $ms)
        }
        "click" {
            $a = $arg.Split(',')
            $x = [int]$a[0]; $y = [int]$a[1]
            $btn = if ($a.Length -gt 2) { $a[2] } else { "left" }
            $ms = if ($a.Length -gt 3) { [int]$a[3] } else { 60 }
            [HsrInputV2]::ClickAt($x, $y, $btn, $ms)
        }
        "move" {
            $a = $arg.Split(',')
            [HsrInputV2]::MoveTo([int]$a[0], [int]$a[1])
        }
        "turn" {
            $a = $arg.Split(',')
            $dx = [int]$a[0]
            $dy = if ($a.Length -gt 1) { [int]$a[1] } else { 0 }
            $steps = if ($a.Length -gt 2) { [int]$a[2] } else { [Math]::Max(1, [Math]::Ceiling([Math]::Max([Math]::Abs($dx), [Math]::Abs($dy)) / $turnStepPx)) }
            [HsrInputV2]::Turn($dx, $dy, $steps)
        }
        "turn_deg" {
            $a = $arg.Split(',')
            $deg = [double]$a[0]
            $dy = if ($a.Length -gt 1) { [int]$a[1] } else { 0 }
            $dx = [int][Math]::Round($deg * $pxPerDeg)
            $steps = [Math]::Max(1, [Math]::Ceiling([Math]::Max([Math]::Abs($dx), [Math]::Abs($dy)) / $turnStepPx))
            [HsrInputV2]::Turn($dx, $dy, $steps)
        }
        "walk_until" {
            $a = $arg.Split(',')
            $k = if ($a.Length -gt 0 -and $a[0]) { $a[0] } else { "w" }
            $maxMs = if ($a.Length -gt 1) { [int]$a[1] } else { 4000 }
            $pollMs = if ($a.Length -gt 2) { [int]$a[2] } else { 100 }
            $tpl = Load-FTemplate
            $res = [HsrInputV2]::WalkUntilF($k, $maxMs, $pollMs, $tpl.bx1, $tpl.by1, $tpl.bw, $tpl.bh, $tpl.pts, $tpl.tol, $tpl.threshold)
            Write-Output $res
            if ($res.StartsWith("ERR:")) { throw $res }
        }
        "skip" {
            [HsrInputV2]::ClickAt(1940, 82, "left", 60)
            Start-Sleep -Milliseconds 900
            [HsrInputV2]::EnsureGameForeground()
            [HsrInputV2]::ClickAt(1560, 895, "left", 60)
            Start-Sleep -Milliseconds 1500
        }
        "teleport_btn" {
            [HsrInputV2]::ClickAt(2200, 1295, "left", 60)
            Start-Sleep -Milliseconds 3500
        }
        "drag" {
            $a = $arg.Split(',')
            $dur = if ($a.Length -gt 4) { [int]$a[4] } else { 350 }
            [HsrInputV2]::Drag([int]$a[0], [int]$a[1], [int]$a[2], [int]$a[3], $dur)
        }
        "scroll" {
            [HsrInputV2]::ScrollWheel([int]$arg)
        }
        "sleep" {
            Start-Sleep -Milliseconds ([int]$arg)
        }
        default {
            throw "Unknown op: $op"
        }
    }
}
Write-Output "OK"
