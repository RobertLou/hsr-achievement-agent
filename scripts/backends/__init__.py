"""Backend selection factory for hsr-achievement-agent."""
from __future__ import annotations

import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import config_loader  # noqa: E402


def get_backend_name() -> str:
    """Return active backend name: 'win32' (default) or 'android_scrcpy'."""
    return config_loader.get_backend()


def is_android_backend() -> bool:
    return get_backend_name() == "android_scrcpy"
