"""Local configuration loader for HSR Agent.

Resolution order (highest priority first):
  1. Environment variables: HSR_GAME_EXE, HSR_TRACKER_DIR, BILI_COOKIE_FILE
  2. config.local.json (gitignored, machine-specific)
  3. config.example.json (fallback template)
  4. Built-in defaults

Usage:
  python scripts/config_loader.py
"""
from __future__ import annotations

import json
import os
import sys
from typing import Any

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
LOCAL_CONFIG_PATH = os.path.join(ROOT_DIR, "config.local.json")
EXAMPLE_CONFIG_PATH = os.path.join(ROOT_DIR, "config.example.json")
LOCAL_PROFILE_PATH = os.path.join(ROOT_DIR, "profile.local.json")
EXAMPLE_PROFILE_PATH = os.path.join(ROOT_DIR, "profile.example.json")

PROFILE_DEFAULTS: dict[str, Any] = {
    "owned_helpers": {
        "the_herta": False,
        "topaz": False,
        "acheron": False,
        "zero_dmg_healer": True,
    },
    "chest_finder_preference": "auto",
    "zero_import_tasks_enabled": True,
}

DEFAULTS: dict[str, Any] = {
    "backend": "win32",
    "game_exe_path": "",
    "external_tracker_dir": "",
    "bili_cookie_file": "",
    "resolution": [2560, 1440],
    "android_adb_serial": "",
    "android_display_spec": "1280x720/240",
    "android_scrcpy_jar": "",
    "android_cmd_port": 27190,
}


def _read_json(path: str) -> dict[str, Any]:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_config() -> dict[str, Any]:
    cfg = dict(DEFAULTS)
    cfg.update(_read_json(EXAMPLE_CONFIG_PATH))
    cfg.update(_read_json(LOCAL_CONFIG_PATH))

    env_map = {
        "HSR_BACKEND": "backend",
        "HSR_GAME_EXE": "game_exe_path",
        "HSR_TRACKER_DIR": "external_tracker_dir",
        "BILI_COOKIE_FILE": "bili_cookie_file",
        "HSR_ANDROID_SERIAL": "android_adb_serial",
        "HSR_ANDROID_DISPLAY": "android_display_spec",
        "HSR_ANDROID_SCRCPY_JAR": "android_scrcpy_jar",
        "HSR_ANDROID_CMD_PORT": "android_cmd_port",
    }
    for env_key, cfg_key in env_map.items():
        val = os.environ.get(env_key, "").strip()
        if val:
            cfg[cfg_key] = int(val) if cfg_key == "android_cmd_port" and val.isdigit() else val
    return cfg


def get_config(key: str, default: Any = None) -> Any:
    return load_config().get(key, default)


def _resolve_optional_path(raw: str) -> str:
    raw = str(raw or "").strip()
    if not raw:
        return ""
    if os.path.isabs(raw):
        return raw
    return os.path.normpath(os.path.join(ROOT_DIR, raw))


def get_game_exe_path() -> str:
    return _resolve_optional_path(get_config("game_exe_path", ""))


def get_external_tracker_dir() -> str:
    return _resolve_optional_path(get_config("external_tracker_dir", ""))


def get_bili_cookie_file() -> str:
    return _resolve_optional_path(get_config("bili_cookie_file", ""))


def get_backend() -> str:
    val = str(get_config("backend", "win32") or "win32").strip().lower()
    return val if val in ("win32", "android_scrcpy") else "win32"


def get_android_adb_serial() -> str:
    return str(get_config("android_adb_serial", "") or "").strip()


def get_android_display_spec() -> str:
    return str(get_config("android_display_spec", "1280x720/240") or "1280x720/240").strip()


def get_android_scrcpy_jar() -> str:
    return _resolve_optional_path(get_config("android_scrcpy_jar", ""))


def get_android_cmd_port() -> int:
    try:
        return int(get_config("android_cmd_port", 27190))
    except Exception:
        return 27190


def get_resolution() -> tuple[int, int]:
    res = get_config("resolution", [2560, 1440])
    if isinstance(res, (list, tuple)) and len(res) >= 2:
        try:
            return int(res[0]), int(res[1])
        except Exception:
            pass
    return 2560, 1440


def load_profile() -> dict[str, Any]:
    prof = json.loads(json.dumps(PROFILE_DEFAULTS))
    for path in (EXAMPLE_PROFILE_PATH, LOCAL_PROFILE_PATH):
        raw = _read_json(path)
        if not raw:
            continue
        for k, v in raw.items():
            if k == "owned_helpers" and isinstance(v, dict):
                prof["owned_helpers"].update(v)
            elif not k.startswith("_"):
                prof[k] = v
    return prof


def get_chest_finder_mode(profile: dict[str, Any] | None = None) -> str:
    """Resolve best chest-finding strategy for the user's character box.

    Returns one of:
      - 'herta_radar'    : Own The Herta -> cast technique E to mark chests on minimap/big-map
      - 'topaz_numby'    : Own Topaz & Numby -> Numby passively guides to nearby chests
      - 'gadget_or_guide': No radar character -> use regional Treasure-Seeking Gadget + guides/chests/
    """
    prof = profile if profile is not None else load_profile()
    pref = str(prof.get("chest_finder_preference", "auto")).strip().lower()
    if pref in ("herta_radar", "topaz_numby", "gadget_or_guide"):
        return pref
    helpers = prof.get("owned_helpers") or {}
    if helpers.get("the_herta"):
        return "herta_radar"
    if helpers.get("topaz"):
        return "topaz_numby"
    return "gadget_or_guide"


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    cfg = load_config()
    summary = {
        "config_source": "config.local.json" if os.path.exists(LOCAL_CONFIG_PATH) else "config.example.json",
        "backend": get_backend(),
        "game_exe_exists": bool(get_game_exe_path() and os.path.exists(get_game_exe_path())),
        "external_tracker_exists": bool(get_external_tracker_dir() and os.path.exists(get_external_tracker_dir())),
        "bili_cookie_exists": bool(get_bili_cookie_file() and os.path.exists(get_bili_cookie_file())),
        "android_serial_configured": bool(get_android_adb_serial()),
        "android_display_spec": get_android_display_spec(),
        "android_scrcpy_jar_exists": bool(get_android_scrcpy_jar() and os.path.exists(get_android_scrcpy_jar())),
        "resolution": list(get_resolution()),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
