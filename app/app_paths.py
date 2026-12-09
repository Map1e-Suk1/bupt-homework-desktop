from __future__ import annotations

import os
import sys
from pathlib import Path

APP_STORAGE_NAME = "BUPTHomeworkDesktop"


def is_frozen() -> bool:
    """Return True when running from a packaged executable (PyInstaller)."""
    return bool(getattr(sys, "frozen", False))


def get_resource_dir() -> Path:
    """Return directory holding read-only bundled resources (`app/web`, `assets`)."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass).resolve()
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_data_base_dir() -> Path:
    """Return writable base directory whose `data/` holds user config, auth, and caches."""
    if not is_frozen():
        return get_resource_dir()
    exe_dir = Path(sys.executable).resolve().parent
    if (exe_dir / ".portable").exists():
        return exe_dir
    local_app_data = os.environ.get("LOCALAPPDATA")
    base = Path(local_app_data) if local_app_data else (Path.home() / "AppData" / "Local")
    target = (base / APP_STORAGE_NAME).resolve()
    target.mkdir(parents=True, exist_ok=True)
    return target
