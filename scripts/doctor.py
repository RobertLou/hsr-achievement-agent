#!/usr/bin/env python3
"""One-shot environment self-check, auto-discovery, and sanitized bug-report tool.

Usage:
  python scripts/doctor.py                  # Full environment & game readiness check (JSON)
  python scripts/doctor.py --auto-config    # Auto-detect StarRail.exe & initialize config.local.json
  python scripts/doctor.py --report         # Print sanitized markdown diagnostics for GitHub Issues
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import pathlib
import platform
import shutil
import subprocess
import sys
from typing import Any

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
ROOT_DIR = SCRIPT_DIR.parent
TOOLS_DIR = SCRIPT_DIR / "tools"

for p in (str(SCRIPT_DIR), str(TOOLS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import config_loader  # noqa: E402
import ui_coords  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

REQUIRED_PY_PACKAGES = [
    ("numpy", "numpy"),
    ("cv2", "opencv-python"),
    ("PIL", "Pillow"),
    ("rapidocr_onnxruntime", "rapidocr-onnxruntime"),
]


def detect_starrail_exe() -> str:
    """Best-effort auto-discovery of local StarRail.exe via common paths & registry."""
    configured = config_loader.get_game_exe_path()
    if configured and os.path.exists(configured):
        return configured

    candidates: list[str] = []
    # 1. Check Windows Uninstall / HoYoPlay registry keys if on Windows
    if sys.platform == "win32":
        try:
            import winreg

            reg_paths = [
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Star Rail"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\崩坏：星穹铁道"),
                (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Cognosphere\Star Rail"),
                (winreg.HKEY_CURRENT_USER, r"SOFTWARE\miHoYo\崩坏：星穹铁道"),
            ]
            for hive, subkey in reg_paths:
                try:
                    with winreg.OpenKey(hive, subkey) as k:
                        for val_name in ("InstallPath", "InstallLocation", "GameInstallPath"):
                            try:
                                val, _ = winreg.QueryValueEx(k, val_name)
                                if isinstance(val, str) and val.strip():
                                    base = pathlib.Path(val.strip())
                                    candidates.extend([
                                        str(base / "StarRail.exe"),
                                        str(base / "Games" / "StarRail.exe"),
                                        str(base / "Game" / "StarRail.exe"),
                                    ])
                            except OSError:
                                pass
                except OSError:
                    pass
        except Exception:
            pass

    # 2. Check common install roots across drives C..G
    common_rels = [
        r"Star Rail\Game\StarRail.exe",
        r"Star Rail\Games\StarRail.exe",
        r"Honkai Star Rail\Game\StarRail.exe",
        r"HoYoPlay\games\Star Rail Game\StarRail.exe",
        r"miHoYo Launcher\games\Star Rail Game\StarRail.exe",
        r"Program Files\Star Rail\Game\StarRail.exe",
        r"Program Files\HoYoPlay\games\Star Rail Game\StarRail.exe",
        r"Games\Star Rail\Game\StarRail.exe",
        r"Game\Star Rail\Game\StarRail.exe",
        r"Game\StarRail\Game\StarRail.exe",
    ]
    for drive in ("C", "D", "E", "F", "G"):
        root = pathlib.Path(f"{drive}:\\")
        if not root.exists():
            continue
        for rel in common_rels:
            candidates.append(str(root / rel))

    for c in candidates:
        if os.path.isfile(c):
            return os.path.normpath(c)
    return ""


def check_node() -> dict[str, Any]:
    node_bin = shutil.which("node")
    if not node_bin:
        return {"installed": False, "version": None, "ok": False}
    try:
        out = subprocess.check_output([node_bin, "-v"], text=True, timeout=5).strip()
        major = int(out.lstrip("v").split(".")[0])
        return {"installed": True, "version": out, "ok": major >= 20}
    except Exception:
        return {"installed": True, "version": "unknown", "ok": False}


def check_python_deps() -> dict[str, Any]:
    installed: dict[str, bool] = {}
    missing_pkgs: list[str] = []
    for mod_name, pip_name in REQUIRED_PY_PACKAGES:
        try:
            importlib.import_module(mod_name)
            installed[mod_name] = True
        except Exception:
            if mod_name == "rapidocr_onnxruntime":
                try:
                    importlib.import_module("rapidocr")
                    installed[mod_name] = True
                    continue
                except Exception:
                    pass
            installed[mod_name] = False
            missing_pkgs.append(pip_name)
    return {
        "python_version": platform.python_version(),
        "python_ok": sys.version_info >= (3, 10),
        "modules": installed,
        "missing_pip_packages": missing_pkgs,
        "all_ok": (sys.version_info >= (3, 10)) and (len(missing_pkgs) == 0),
    }


def check_windows_runtime() -> dict[str, Any]:
    if sys.platform != "win32":
        return {"platform": sys.platform, "is_windows": False}
    from win_capture import (
        find_hsr_hwnd,
        get_foreground_title,
        get_hsr_client_rect,
        get_screen_size,
        is_admin,
        is_hsr_foreground,
    )

    sw, sh = get_screen_size()
    hwnd = find_hsr_hwnd()
    gx, gy, gw, gh = get_hsr_client_rect()
    ok_16_9, aspect = ui_coords.check_aspect_16_9(gw, gh)
    is_windowed = bool(hwnd and (gx != 0 or gy != 0 or gw != sw or gh != sh))
    return {
        "platform": sys.platform,
        "is_windows": True,
        "is_admin": is_admin(),
        "desktop_resolution": f"{sw}x{sh}",
        "game_running": hwnd != 0,
        "game_foreground": is_hsr_foreground(),
        "foreground_title": get_foreground_title() if is_hsr_foreground() else "(non-game window)",
        "game_client_rect": [gx, gy, gw, gh],
        "game_resolution": f"{gw}x{gh}",
        "game_aspect_ratio": aspect,
        "is_16_9": ok_16_9,
        "is_windowed": is_windowed,
    }


def auto_init_local_config(detected_exe: str) -> dict[str, Any]:
    actions: list[str] = []
    local_cfg_p = pathlib.Path(config_loader.LOCAL_CONFIG_PATH)
    if not local_cfg_p.exists():
        cfg = config_loader.load_config()
        if detected_exe:
            cfg["game_exe_path"] = detected_exe
        if sys.platform == "win32":
            _, _, gw, gh = ui_coords.get_game_rect()
            cfg["resolution"] = [gw, gh]
        local_cfg_p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        actions.append("created config.local.json")
    elif detected_exe:
        try:
            cur = json.loads(local_cfg_p.read_text(encoding="utf-8"))
            if not cur.get("game_exe_path"):
                cur["game_exe_path"] = detected_exe
                local_cfg_p.write_text(json.dumps(cur, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                actions.append("filled game_exe_path in config.local.json")
        except Exception:
            pass

    profile_local = ROOT_DIR / "profile.local.json"
    profile_example = ROOT_DIR / "profile.example.json"
    if not profile_local.exists() and profile_example.exists():
        shutil.copyfile(profile_example, profile_local)
        actions.append("created profile.local.json from profile.example.json")

    return {"actions": actions}


def check_android_runtime() -> dict[str, Any]:
    """Check ADB, ffmpeg, scrcpy-server jar, device connectivity, and daemon status."""
    from backends import android_scrcpy as and_b

    adb_bin = shutil.which("adb")
    ffmpeg_bin = shutil.which("ffmpeg")
    jar_path = and_b.resolve_scrcpy_jar()
    serial = and_b.resolve_adb_serial()
    display_spec = config_loader.get_android_display_spec()
    daemon_ok, daemon_status = and_b.is_daemon_alive()
    cal_exists = and_b.ANDROID_CAL_PATH.exists()
    a_tpl_exists = (SCRIPT_DIR / "f_template_android_a.json").exists()
    layout_exists = (ROOT_DIR / "config" / "ui_layout_android_gamepad.json").exists()
    device_online = False
    if adb_bin and serial:
        try:
            r = subprocess.run([adb_bin, "-s", serial, "get-state"], capture_output=True, text=True, timeout=5)
            device_online = r.returncode == 0 and "device" in (r.stdout or "")
        except Exception:
            device_online = False
    return {
        "adb_installed": bool(adb_bin),
        "ffmpeg_installed": bool(ffmpeg_bin),
        "scrcpy_jar_found": bool(jar_path),
        "display_spec": display_spec,
        "serial_configured": bool(serial),
        "device_online": device_online,
        "daemon_running": daemon_ok,
        "daemon_res": daemon_status.get("res") if daemon_ok else None,
        "daemon_vd_id": daemon_status.get("vd_id") if daemon_ok else None,
        "calibration_android_exists": cal_exists,
        "f_template_android_exists": a_tpl_exists,
        "android_layout_exists": layout_exists,
    }


def run_diagnostics(auto_config: bool = False) -> dict[str, Any]:
    backend = config_loader.get_backend()
    detected_exe = detect_starrail_exe()
    init_res = auto_init_local_config(detected_exe) if auto_config else {"actions": []}

    py_info = check_python_deps()
    node_info = check_node()
    win_info = check_windows_runtime()
    and_info = check_android_runtime() if backend == "android_scrcpy" else None
    cal_exists = (SCRIPT_DIR / "calibration.json").exists()
    cfg_exists = pathlib.Path(config_loader.LOCAL_CONFIG_PATH).exists()
    profile_info = config_loader.load_profile()
    status_p = ROOT_DIR / "progress" / "status.md"
    status_ready = False
    if status_p.exists():
        st_txt = status_p.read_text(encoding="utf-8", errors="ignore")
        status_ready = ("<你的UID>" not in st_txt) and ("<已完成>" not in st_txt)

    issues: list[str] = []
    if not py_info["all_ok"]:
        issues.append(f"Missing Python packages: {py_info['missing_pip_packages']} (run: pip install -r requirements.txt)")
    if not node_info["ok"]:
        issues.append("Node.js 20+ not detected (needed for bili-guide.mjs & sync_achievements.mjs)")
    if backend == "android_scrcpy" and and_info is not None:
        if not and_info["adb_installed"]:
            issues.append("adb not found in PATH")
        if not and_info["ffmpeg_installed"]:
            issues.append("ffmpeg not found in PATH (needed for H.264 snapshot decoding)")
        if not and_info["scrcpy_jar_found"]:
            issues.append("scrcpy-server-v3.1.jar not found (set android_scrcpy_jar or place in cache/android/)")
        if not and_info["device_online"]:
            issues.append("Android ADB device not online (check adb devices / android_adb_serial)")
        if not and_info["android_layout_exists"]:
            issues.append("config/ui_layout_android_gamepad.json missing")
        if not and_info["calibration_android_exists"]:
            issues.append("scripts/calibration.android.json missing (run: python3 scripts/backends/android_scrcpy.py calibrate)")
        if not and_info["f_template_android_exists"]:
            issues.append("scripts/f_template_android_a.json missing")
        if not and_info["daemon_running"]:
            issues.append("android_scrcpy daemon not running (start: python3 scripts/backends/android_scrcpy.py daemon)")
    else:
        if win_info.get("is_windows") and not win_info.get("is_admin"):
            issues.append("Terminal is not running as Administrator (Win32 input will be blocked by UIPI on elevated StarRail.exe)")
        if not cfg_exists:
            issues.append("config.local.json missing (run: python scripts/doctor.py --auto-config)")
        if not detected_exe:
            issues.append("StarRail.exe path not found automatically (set game_exe_path in config.local.json)")
        if win_info.get("game_running") and not win_info.get("is_16_9"):
            issues.append(f"Game aspect ratio {win_info.get('game_resolution')} is not 16:9; set game to a 16:9 fullscreen or windowed resolution (e.g. 1920x1080 or 2560x1440)")
        if not cal_exists:
            issues.append("scripts/calibration.json missing (switch to game world and run .\\scripts\\calibrate.ps1)")

    return {
        "ok": len(issues) == 0,
        "backend": backend,
        "init_actions": init_res["actions"],
        "python": py_info,
        "node": node_info,
        "windows": win_info,
        "android": and_info,
        "files": {
            "config_local_exists": cfg_exists,
            "game_exe_found": bool(detected_exe),
            "calibration_exists": cal_exists,
            "profile_local_exists": (ROOT_DIR / "profile.local.json").exists(),
            "achievement_status_ready": status_ready,
            "ui_layout_exists": ui_coords.UI_LAYOUT_PATH.exists(),
        },
        "profile_summary": {
            "chest_finder_mode": config_loader.get_chest_finder_mode(profile_info),
            "owned_helpers": profile_info.get("owned_helpers", {}),
        },
        "safety": {
            "kill_switch": "F12 or top-left corner (0,0)" if backend == "win32" else "daemon SIGTERM / stop RPC (resets UHID neutral)",
            "hard_block_terms_count": len(ui_coords.get_hard_block_texts()),
        },
        "issues": issues,
    }


def format_sanitized_report(diag: dict[str, Any]) -> str:
    w = diag["windows"]
    f = diag["files"]
    lines = [
        "### HSR Agent Sanitized Diagnostics",
        f"- **OS / Python / Node**: `{platform.system()} {platform.release()}` | Python `{diag['python']['python_version']}` | Node `{diag['node']['version']}`",
        f"- **Admin / Game Running / Foreground**: admin=`{w.get('is_admin')}` | running=`{w.get('game_running')}` | fg=`{w.get('game_foreground')}`",
        f"- **Desktop / Game Resolution**: desktop=`{w.get('desktop_resolution')}` | game=`{w.get('game_resolution')}` (16:9=`{w.get('is_16_9')}`, windowed=`{w.get('is_windowed')}`)",
        f"- **Config / Calibration / Profile**: config=`{f['config_local_exists']}` | exe_found=`{f['game_exe_found']}` | calibrated=`{f['calibration_exists']}` | chest_mode=`{diag['profile_summary']['chest_finder_mode']}`",
        f"- **Safety Guardrails**: `{diag['safety']['kill_switch']}` | `{diag['safety']['hard_block_terms_count']}` blocked terms",
        f"- **Issues ({len(diag['issues'])})**:",
    ]
    if not diag["issues"]:
        lines.append("  - None (all checks passed)")
    else:
        for item in diag["issues"]:
            lines.append(f"  - {item}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="HSR Agent environment doctor & auto-config.")
    parser.add_argument("--auto-config", action="store_true", help="Auto-detect StarRail.exe and initialize local config/profile.")
    parser.add_argument("--report", action="store_true", help="Print sanitized markdown diagnostics suitable for GitHub Issues.")
    args = parser.parse_args()

    diag = run_diagnostics(auto_config=args.auto_config)
    if args.report:
        print(format_sanitized_report(diag))
    else:
        print(json.dumps(diag, ensure_ascii=False, indent=2))
    return 0 if diag["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
