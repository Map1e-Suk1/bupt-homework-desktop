from __future__ import annotations

import ctypes
import subprocess
import sys
import threading
import webbrowser
import winreg
from ctypes import wintypes
from pathlib import Path
from typing import Callable

from winotify import Notification, audio

APP_ID = "BUPT 云邮作业看板"
RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_REG_NAME = "BUPTHomeworkDesktop"
UCLOUD_URL = "https://ucloud.bupt.edu.cn/"


def find_firefox_exe() -> str | None:
    candidates = [
        Path(r"C:\Program Files\Mozilla Firefox\firefox.exe"),
        Path(r"C:\Program Files (x86)\Mozilla Firefox\firefox.exe"),
    ]
    for p in candidates:
        if p.exists():
            return str(p)
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Mozilla\Mozilla Firefox") as key:
            ver, _ = winreg.QueryValueEx(key, "CurrentVersion")
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            rf"SOFTWARE\Mozilla\Mozilla Firefox\{ver}\Main",
        ) as key:
            exe, _ = winreg.QueryValueEx(key, "PathToExe")
            if exe and Path(exe).exists():
                return str(exe)
    except Exception:
        pass
    return None


def open_in_firefox(url: str = UCLOUD_URL) -> None:
    firefox = find_firefox_exe()
    if firefox:
        try:
            subprocess.Popen([firefox, url])
            return
        except Exception:
            pass
    webbrowser.open(url)


def send_windows_toast(
    title: str,
    message: str,
    *,
    icon_path: Path | None = None,
    launch_url: str | None = None,
    action_label: str | None = None,
) -> None:
    try:
        kwargs = {
            "app_id": APP_ID,
            "title": title,
            "msg": message,
            "duration": "short",
        }
        if icon_path and icon_path.exists():
            kwargs["icon"] = str(icon_path)
        if launch_url:
            kwargs["launch"] = launch_url

        toast = Notification(**kwargs)
        toast.set_audio(audio.Default, loop=False)
        if launch_url and action_label:
            toast.add_actions(label=action_label, launch=launch_url)
        toast.show()
    except Exception as exc:
        print(f"[warn] winotify failed: {exc}")


def is_autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, RUN_REG_NAME)
            return bool(val)
    except FileNotFoundError:
        return False
    except Exception:
        return False


def set_autostart(enabled: bool, project_dir: Path) -> None:
    if getattr(sys, "frozen", False):
        command = f'"{Path(sys.executable).resolve()}"'
    else:
        python_exe = Path(sys.executable)
        pythonw = python_exe.with_name("pythonw.exe")
        launcher = pythonw if pythonw.exists() else python_exe
        entry = project_dir / "main.py"
        command = f'"{launcher}" "{entry}"'

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH) as key:
        if enabled:
            winreg.SetValueEx(key, RUN_REG_NAME, 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(key, RUN_REG_NAME)
            except FileNotFoundError:
                pass


class GlobalHotkeyListener:
    """Listen for Ctrl+Alt+H on Windows to toggle the quick homework popup."""

    MOD_ALT = 0x0001
    MOD_CONTROL = 0x0002
    MOD_NOREPEAT = 0x4000
    WM_HOTKEY = 0x0312
    WM_QUIT = 0x0012
    VK_H = 0x48
    HOTKEY_ID = 1001

    def __init__(self, on_trigger: Callable[[], None]) -> None:
        self.on_trigger = on_trigger
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._stop = threading.Event()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread_id:
            try:
                ctypes.windll.user32.PostThreadMessageW(self._thread_id, self.WM_QUIT, 0, 0)
            except Exception:
                pass

    def _run(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()

        ok = user32.RegisterHotKey(
            None,
            self.HOTKEY_ID,
            self.MOD_CONTROL | self.MOD_ALT | self.MOD_NOREPEAT,
            self.VK_H,
        )
        if not ok:
            return

        try:
            msg = wintypes.MSG()
            while not self._stop.is_set():
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                if msg.message == self.WM_HOTKEY and msg.wParam == self.HOTKEY_ID:
                    try:
                        self.on_trigger()
                    except Exception:
                        pass
        finally:
            user32.UnregisterHotKey(None, self.HOTKEY_ID)


def acquire_single_instance_mutex(name: str = "Global\\BUPTHomeworkDesktopMutex") -> Any:
    """Prevent duplicate tray instances. Returns handle or None if already running."""
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, name)
    err = kernel32.GetLastError()
    if err == 183:  # ERROR_ALREADY_EXISTS
        if handle:
            kernel32.CloseHandle(handle)
        return None
    return handle
