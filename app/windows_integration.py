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

APP_ID = "BUPT作业看板"
RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_REG_NAME = "BUPTHomeworkDesktop"
UCLOUD_URL = "https://ucloud.bupt.edu.cn/"


def _find_running_firefox_exe() -> str | None:
    """Return the executable path of an already-running firefox.exe (e.g. Developer Edition)."""
    try:
        TH32CS_SNAPPROCESS = 0x00000002
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", wintypes.LONG),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260),
            ]

        kernel32 = ctypes.windll.kernel32
        snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snap == INVALID_HANDLE_VALUE or not snap:
            return None
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
            found: list[str] = []
            while ok:
                if entry.szExeFile.lower() == "firefox.exe":
                    hproc = kernel32.OpenProcess(
                        PROCESS_QUERY_LIMITED_INFORMATION, False, entry.th32ProcessID
                    )
                    if hproc:
                        try:
                            buf = ctypes.create_unicode_buffer(1024)
                            size = wintypes.DWORD(len(buf))
                            if kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size)):
                                exe_path = buf.value
                                if exe_path and Path(exe_path).exists():
                                    found.append(exe_path)
                        finally:
                            kernel32.CloseHandle(hproc)
                ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
            if found:
                # 优先返回进程数最多的安装目录（例如正在主用的 Developer Edition，避免被偶发弹窗进程干扰）
                counts: dict[str, int] = {}
                for item in found:
                    counts[item] = counts.get(item, 0) + 1
                return max(counts.items(), key=lambda kv: kv[1])[0]
        finally:
            kernel32.CloseHandle(snap)
    except Exception:
        pass
    return None


def _find_default_browser_firefox_exe() -> str | None:
    """If Windows default https handler is a Firefox variant, return its exe path."""
    # Win11 24H2+ 优先写入 UserChoiceLatest\ProgId，旧版系统回退到 UserChoice
    subkeys = (
        r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoiceLatest\ProgId",
        r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice",
    )
    for subkey in subkeys:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey) as key:
                prog_id, _ = winreg.QueryValueEx(key, "ProgId")
            if not prog_id:
                continue
            with winreg.OpenKey(
                winreg.HKEY_CLASSES_ROOT,
                rf"{prog_id}\shell\open\command",
            ) as key:
                cmd, _ = winreg.QueryValueEx(key, "")
            cmd = str(cmd or "").strip()
            if cmd.startswith('"'):
                exe = cmd[1:].split('"', 1)[0]
            else:
                exe = cmd.split(" ", 1)[0]
            if exe and Path(exe).name.lower() == "firefox.exe" and Path(exe).exists():
                return exe
        except Exception:
            continue
    return None


def _find_firefox_in_registry() -> str | None:
    reg_roots = (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE)
    subkeys = (
        r"SOFTWARE\Mozilla\Firefox Developer Edition",
        r"SOFTWARE\Mozilla\Mozilla Firefox",
        r"SOFTWARE\Mozilla\Nightly",
    )
    for root in reg_roots:
        for subkey in subkeys:
            try:
                with winreg.OpenKey(root, subkey) as key:
                    ver, _ = winreg.QueryValueEx(key, "CurrentVersion")
                with winreg.OpenKey(root, rf"{subkey}\{ver}\Main") as key:
                    exe, _ = winreg.QueryValueEx(key, "PathToExe")
                    if exe and Path(exe).exists():
                        return str(exe)
            except Exception:
                continue
    return None


def find_firefox_exe() -> str | None:
    # 1. 优先复用当前正在运行的 Firefox（如 Developer Edition），直接在新标签页打开
    running = _find_running_firefox_exe()
    if running:
        return running

    # 2. 其次尊重 Windows 默认浏览器（若默认浏览器本身就是某版 Firefox）
    default_fx = _find_default_browser_firefox_exe()
    if default_fx:
        return default_fx

    # 3. 检查注册表（覆盖 HKCU 与 HKLM，支持 Developer Edition / 正式版 / Nightly）
    reg_fx = _find_firefox_in_registry()
    if reg_fx:
        return reg_fx

    # 4. 常见安装路径兜底
    candidates = [
        Path(r"C:\Program Files\Firefox Developer Edition\firefox.exe"),
        Path(r"C:\Program Files (x86)\Firefox Developer Edition\firefox.exe"),
        Path(r"C:\Program Files\Mozilla Firefox\firefox.exe"),
        Path(r"C:\Program Files (x86)\Mozilla Firefox\firefox.exe"),
    ]
    for p in candidates:
        if p.exists():
            return str(p)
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
