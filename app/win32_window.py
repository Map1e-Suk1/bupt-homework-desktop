from __future__ import annotations

import ctypes
from ctypes import wintypes
from pathlib import Path
from typing import Any, Callable


def get_monitor_work_rect(x: int, y: int) -> tuple[int, int, int, int]:
    """Return (left, top, right, bottom) work-area rect for the monitor nearest to (x, y)."""
    try:
        user32 = ctypes.windll.user32

        class _RECT(ctypes.Structure):
            _fields_ = [
                ("left", wintypes.LONG),
                ("top", wintypes.LONG),
                ("right", wintypes.LONG),
                ("bottom", wintypes.LONG),
            ]

        class _MONITORINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", _RECT),
                ("rcWork", _RECT),
                ("dwFlags", wintypes.DWORD),
            ]

        user32.MonitorFromRect.argtypes = [ctypes.POINTER(_RECT), wintypes.DWORD]
        user32.MonitorFromRect.restype = wintypes.HMONITOR
        user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
        user32.GetMonitorInfoW.restype = wintypes.BOOL

        probe = _RECT(int(x), int(y), int(x) + 1, int(y) + 1)
        hmon = user32.MonitorFromRect(ctypes.byref(probe), 2)  # MONITOR_DEFAULTTONEAREST
        if hmon:
            mi = _MONITORINFO()
            mi.cbSize = ctypes.sizeof(_MONITORINFO)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                w = mi.rcWork
                if w.right > w.left and w.bottom > w.top:
                    return (int(w.left), int(w.top), int(w.right), int(w.bottom))
    except Exception:
        pass
    try:
        sw = int(ctypes.windll.user32.GetSystemMetrics(0)) or 1920
        sh = int(ctypes.windll.user32.GetSystemMetrics(1)) or 1080
    except Exception:
        sw, sh = 1920, 1080
    return (0, 0, sw, max(600, sh - 48))


def clamp_window_to_monitors(x: int, y: int, width: int, _height: int) -> tuple[int, int]:
    """Clamp window coordinates against the nearest monitor across multi-monitor setups."""
    probe_x = int(x) + max(40, int(width) // 2)
    probe_y = int(y) + 24
    left, top, right, bottom = get_monitor_work_rect(probe_x, probe_y)
    cx = max(left - int(width) + 80, min(right - 80, int(x)))
    cy = max(top, min(bottom - 80, int(y)))
    return cx, cy


def parse_hex_to_colorref(hex_color: str) -> int:
    c = (hex_color or "#000000").lstrip("#")
    if len(c) < 6:
        return 0
    r = int(c[0:2], 16)
    g = int(c[2:4], 16)
    b = int(c[4:6], 16)
    return (b << 16) | (g << 8) | r

GWL_STYLE = -16
GWL_EXSTYLE = -20
GWLP_HWNDPARENT = -8
WS_THICKFRAME = 0x00040000
WS_MAXIMIZEBOX = 0x00010000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WM_SETICON = 0x0080
ICON_SMALL = 0
ICON_BIG = 1

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020

WM_GETMINMAXINFO = 0x0024
WM_STYLECHANGING = 0x007C
WM_NCCALCSIZE = 0x0083
WM_NCLBUTTONDOWN = 0x00A1
WM_SYSCOMMAND = 0x0112
WM_EXITSIZEMOVE = 0x0232

HTCAPTION = 2
HTLEFT = 10
HTRIGHT = 11
HTTOP = 12
HTTOPLEFT = 13
HTTOPRIGHT = 14
HTBOTTOM = 15
HTBOTTOMLEFT = 16
HTBOTTOMRIGHT = 17

EDGE_TO_HT = {
    "left": HTLEFT,
    "right": HTRIGHT,
    "top": HTTOP,
    "top-left": HTTOPLEFT,
    "top-right": HTTOPRIGHT,
    "bottom": HTBOTTOM,
    "bottom-left": HTBOTTOMLEFT,
    "bottom-right": HTBOTTOMRIGHT,
}

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_BORDER_COLOR = 34
DWMWCP_ROUND = 2


class _STYLESTRUCT(ctypes.Structure):
    _fields_ = [("styleOld", wintypes.DWORD), ("styleNew", wintypes.DWORD)]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _MINMAXINFO(ctypes.Structure):
    _fields_ = [
        ("ptReserved", _POINT),
        ("ptMaxSize", _POINT),
        ("ptMaxPosition", _POINT),
        ("ptMinTrackSize", _POINT),
        ("ptMaxTrackSize", _POINT),
    ]


_SUBCLASSPROC = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t,
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
    ctypes.c_size_t,
    ctypes.c_size_t,
)

_comctl32 = ctypes.windll.comctl32
_comctl32.SetWindowSubclass.argtypes = [
    wintypes.HWND,
    _SUBCLASSPROC,
    ctypes.c_size_t,
    ctypes.c_size_t,
]
_comctl32.SetWindowSubclass.restype = wintypes.BOOL
_comctl32.DefSubclassProc.argtypes = [
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
]
_comctl32.DefSubclassProc.restype = ctypes.c_ssize_t

_user32 = ctypes.windll.user32
try:
    _user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    _user32.SetWindowPos.restype = wintypes.BOOL
except Exception:
    pass
_dwmapi = ctypes.windll.dwmapi
try:
    _dwmapi.DwmSetWindowAttribute.argtypes = [
        wintypes.HWND,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
except Exception:
    pass

# Keep ctypes callback references and hidden owner alive for window lifetimes
_SUBCLASS_REFS: dict[int, Any] = {}
_SUBCLASS_UID_COUNTER = 9100
_HIDDEN_OWNER_FORM: Any = None
_HIDDEN_OWNER_HWND: int = 0


def set_app_user_model_id(app_id: str = "BUPT.HomeworkDesktop") -> None:
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(str(app_id))
    except Exception:
        pass


def attach_hidden_taskbar_owner(form: Any, *, ico_path: Path | None = None) -> None:
    """Attach a 0x0 hidden tool-window owner so Windows Taskbar never shows a Python icon button."""
    global _HIDDEN_OWNER_FORM, _HIDDEN_OWNER_HWND
    import System.Drawing as Drawing
    import System.Windows.Forms as WinForms

    if _HIDDEN_OWNER_FORM is None:
        owner = WinForms.Form()
        owner.FormBorderStyle = getattr(WinForms.FormBorderStyle, "None")
        owner.ShowInTaskbar = False
        owner.Size = Drawing.Size(0, 0)
        if ico_path is not None and ico_path.exists():
            try:
                owner.Icon = Drawing.Icon(str(ico_path))
            except Exception:
                pass
        _HIDDEN_OWNER_HWND = int(owner.Handle.ToInt32())
        ex_owner = _user32.GetWindowLongW(_HIDDEN_OWNER_HWND, GWL_EXSTYLE)
        _user32.SetWindowLongW(
            _HIDDEN_OWNER_HWND,
            GWL_EXSTYLE,
            (ex_owner | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW,
        )
        _HIDDEN_OWNER_FORM = owner

    hwnd = get_form_hwnd(form)
    set_long_ptr = getattr(_user32, "SetWindowLongPtrW", _user32.SetWindowLongW)
    try:
        set_long_ptr.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        set_long_ptr.restype = ctypes.c_ssize_t
    except Exception:
        pass
    set_long_ptr(hwnd, GWLP_HWNDPARENT, _HIDDEN_OWNER_HWND)

    ex_style = _user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    _user32.SetWindowLongW(hwnd, GWL_EXSTYLE, (ex_style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW)

    if ico_path is not None and ico_path.exists():
        try:
            ico = Drawing.Icon(str(ico_path))
            form.Icon = ico
            _user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, int(ico.Handle.ToInt64()))
            _user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, int(ico.Handle.ToInt64()))
        except Exception:
            pass


def enforce_no_taskbar_button(hwnd: int) -> None:
    ex_style = _user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    new_ex = (ex_style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
    if new_ex != ex_style:
        _user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_ex)


def enable_dpi_awareness() -> None:
    try:
        if _user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        _user32.SetProcessDPIAware()
    except Exception:
        pass


def get_cursor_pos() -> tuple[int, int]:
    pt = _POINT()
    if _user32.GetCursorPos(ctypes.byref(pt)):
        return int(pt.x), int(pt.y)
    return (0, 0)


def get_form_hwnd(form: Any) -> int:
    return int(form.Handle.ToInt32())


def get_window_dpi_scale(hwnd: int) -> float:
    try:
        dpi = int(_user32.GetDpiForWindow(hwnd))
        if dpi > 0:
            return dpi / 96.0
    except Exception:
        pass
    return 1.0


def get_window_bounds(form: Any) -> tuple[int, int, int, int]:
    hwnd = get_form_hwnd(form)
    rc = wintypes.RECT()
    if _user32.GetWindowRect(hwnd, ctypes.byref(rc)):
        return int(rc.left), int(rc.top), int(rc.right - rc.left), int(rc.bottom - rc.top)
    return int(form.Location.X), int(form.Location.Y), int(form.Width), int(form.Height)


def set_window_bounds(form: Any, x: int, y: int, width: int, height: int) -> None:
    hwnd = get_form_hwnd(form)
    _user32.SetWindowPos(
        hwnd,
        0,
        int(x),
        int(y),
        int(width),
        int(height),
        SWP_NOZORDER | SWP_NOACTIVATE,
    )


def force_foreground(hwnd: int) -> None:
    try:
        fg = _user32.GetForegroundWindow()
        cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
        fg_tid = _user32.GetWindowThreadProcessId(fg, None) if fg else 0
        if fg_tid and fg_tid != cur_tid:
            _user32.AttachThreadInput(fg_tid, cur_tid, True)
            _user32.SetForegroundWindow(hwnd)
            _user32.BringWindowToTop(hwnd)
            _user32.AttachThreadInput(fg_tid, cur_tid, False)
        else:
            _user32.SetForegroundWindow(hwnd)
            _user32.BringWindowToTop(hwnd)
    except Exception:
        pass


def apply_dwm_chrome(
    hwnd: int,
    *,
    is_dark: bool,
    border_color: str,
    corner_pref: int = DWMWCP_ROUND,
) -> None:
    try:
        dark_val = ctypes.c_int(1 if is_dark else 0)
        _dwmapi.DwmSetWindowAttribute(
            hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(dark_val), ctypes.sizeof(dark_val)
        )
    except Exception:
        pass
    try:
        pref = ctypes.c_int(int(corner_pref))
        _dwmapi.DwmSetWindowAttribute(
            hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(pref), ctypes.sizeof(pref)
        )
    except Exception:
        pass
    try:
        col = ctypes.c_uint32(parse_hex_to_colorref(border_color))
        _dwmapi.DwmSetWindowAttribute(
            hwnd, DWMWA_BORDER_COLOR, ctypes.byref(col), ctypes.sizeof(col)
        )
    except Exception:
        pass


def set_form_backgrounds(form: Any, bg_hex: str) -> None:
    import System.Drawing as Drawing

    col = Drawing.ColorTranslator.FromHtml(bg_hex)
    try:
        form.BackColor = col
    except Exception:
        pass
    try:
        if getattr(form, "browser", None) is not None and getattr(form.browser, "webview", None) is not None:
            form.browser.webview.DefaultBackgroundColor = col
    except Exception:
        pass


def attach_frameless_resize_subclass(
    form: Any,
    *,
    min_w: int = 360,
    min_h: int = 360,
    get_min_height: Callable[[], int] | None = None,
    max_w_limit: int = 1280,
    allow_resize: bool = True,
    on_bounds_commit: Callable[[int, int, int, int], None] | None = None,
) -> None:
    """Enable native Win32 borderless thickframe resizing and bounds tracking."""
    global _SUBCLASS_UID_COUNTER
    hwnd = get_form_hwnd(form)
    if hwnd in _SUBCLASS_REFS:
        return

    style = _user32.GetWindowLongW(hwnd, GWL_STYLE)
    if allow_resize:
        style = (style | WS_THICKFRAME) & ~WS_MAXIMIZEBOX
    else:
        style = style & ~WS_THICKFRAME & ~WS_MAXIMIZEBOX
    _user32.SetWindowLongW(hwnd, GWL_STYLE, style)

    # Hide from taskbar via Win32 extended style without triggering WinForms RecreateHandle
    ex_style = _user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    ex_style = (ex_style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
    _user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style)

    # Clear WinForms fixed MinimumSize/MaximumSize so multi-DPI MINMAXINFO governs smoothly
    try:
        import System.Drawing as Drawing

        form.MinimumSize = Drawing.Size(0, 0)
        form.MaximumSize = Drawing.Size(0, 0)
    except Exception:
        pass

    @_SUBCLASSPROC
    def _proc(h: int, msg: int, wp: int, lp: int, _uid: int, _ref: int) -> int:
        if msg == WM_NCCALCSIZE and wp:
            return 0
        if msg == WM_STYLECHANGING and wp == (GWL_EXSTYLE & 0xFFFFFFFF) or (msg == WM_STYLECHANGING and ctypes.c_int(wp).value == GWL_EXSTYLE):
            try:
                ss = ctypes.cast(lp, ctypes.POINTER(_STYLESTRUCT)).contents
                ss.styleNew = (ss.styleNew | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
            except Exception:
                pass
            return 0
        if msg == WM_GETMINMAXINFO and lp:
            try:
                info = ctypes.cast(lp, ctypes.POINTER(_MINMAXINFO)).contents
                rc = wintypes.RECT()
                if _user32.GetWindowRect(h, ctypes.byref(rc)):
                    cx = (rc.left + rc.right) // 2
                    cy = rc.top + 24
                else:
                    cx, cy = 100, 100
                mon_l, mon_top, mon_r, mon_bot = get_monitor_work_rect(cx, cy)
                max_h = max(480, (mon_bot - mon_top) - 20)
                max_w = max(min_w + 160, min(max_w_limit, (mon_r - mon_l) - 32))
                eff_min_h = int(get_min_height()) if get_min_height is not None else int(min_h)
                info.ptMinTrackSize.x = int(min_w)
                info.ptMinTrackSize.y = eff_min_h
                info.ptMaxTrackSize.x = int(max_w) if allow_resize else int(info.ptMaxTrackSize.x)
                info.ptMaxTrackSize.y = int(max_h) if allow_resize else int(info.ptMaxTrackSize.y)
            except Exception:
                pass
            return 0
        if msg == WM_EXITSIZEMOVE and on_bounds_commit is not None:
            try:
                rc = wintypes.RECT()
                if _user32.GetWindowRect(h, ctypes.byref(rc)):
                    bx, by = int(rc.left), int(rc.top)
                    bw, bh = int(rc.right - rc.left), int(rc.bottom - rc.top)
                    on_bounds_commit(bx, by, bw, bh)
            except Exception:
                pass
        return _comctl32.DefSubclassProc(h, msg, wp, lp)

    _SUBCLASS_UID_COUNTER += 1
    uid = _SUBCLASS_UID_COUNTER
    _SUBCLASS_REFS[hwnd] = _proc
    _comctl32.SetWindowSubclass(hwnd, _proc, uid, 0)
    _user32.SetWindowPos(
        hwnd,
        0,
        0,
        0,
        0,
        0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
    )


def begin_native_drag(form: Any) -> None:
    import System

    def _do() -> None:
        hwnd = get_form_hwnd(form)
        x, y = get_cursor_pos()
        lp = ((y & 0xFFFF) << 16) | (x & 0xFFFF)
        _user32.ReleaseCapture()
        _user32.SendMessageW(hwnd, WM_NCLBUTTONDOWN, HTCAPTION, lp)

    if form.InvokeRequired:
        form.BeginInvoke(System.Action(_do))
    else:
        _do()


def begin_native_resize(form: Any, edge: str) -> None:
    ht = EDGE_TO_HT.get(edge)
    if not ht:
        return
    import System

    def _do() -> None:
        hwnd = get_form_hwnd(form)
        x, y = get_cursor_pos()
        lp = ((y & 0xFFFF) << 16) | (x & 0xFFFF)
        _user32.ReleaseCapture()
        _user32.SendMessageW(hwnd, WM_NCLBUTTONDOWN, ht, lp)

    if form.InvokeRequired:
        form.BeginInvoke(System.Action(_do))
    else:
        _do()


def clamp_bounds_to_monitors(x: int, y: int, w: int, h: int) -> tuple[int, int, int, int]:
    cx = int(x) + max(1, int(w)) // 2
    cy = int(y) + 24
    mon_l, mon_top, mon_r, mon_bot = get_monitor_work_rect(cx, cy)
    max_w = max(560, min(1280, (mon_r - mon_l) - 32))
    max_h = max(480, (mon_bot - mon_top) - 20)
    cw = max(360, min(max_w, int(w)))
    ch = max(360, min(max_h, int(h)))
    nx, ny = clamp_window_to_monitors(int(x), int(y), cw, ch)
    return nx, ny, cw, ch


def trim_process_working_set() -> None:
    """Ask Windows to trim idle pages from the Python host process working set."""
    try:
        import gc

        gc.collect()
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetCurrentProcess()
        kernel32.SetProcessWorkingSetSize(handle, ctypes.c_size_t(-1), ctypes.c_size_t(-1))
    except Exception:
        pass


def get_core_webview2(form: Any) -> Any:
    """Return the CoreWebView2 instance hosted inside a pywebview WinForms Form, if ready."""
    if form is None:
        return None
    try:
        browser = getattr(form, "browser", None)
        wv = getattr(browser, "webview", None) if browser is not None else None
        if wv is not None and getattr(wv, "CoreWebView2", None) is not None:
            return wv.CoreWebView2
    except Exception:
        pass
    try:
        for ctrl in form.Controls:
            core = getattr(ctrl, "CoreWebView2", None)
            if core is not None:
                return core
    except Exception:
        pass
    return None


def configure_webview_low_memory(form: Any) -> bool:
    """Set WebView2 MemoryUsageTargetLevel to Low so Chromium reclaims idle heap aggressively."""
    core = get_core_webview2(form)
    if core is None:
        return False
    try:
        from Microsoft.Web.WebView2.Core import CoreWebView2MemoryUsageTargetLevel

        core.MemoryUsageTargetLevel = CoreWebView2MemoryUsageTargetLevel.Low
        return True
    except Exception:
        return False


def suspend_webview(form: Any) -> bool:
    """Suspend a hidden WebView2 renderer to release idle memory. Must run on UI thread."""
    core = get_core_webview2(form)
    if core is None:
        return False
    try:
        configure_webview_low_memory(form)
        core.TrySuspendAsync()
        return True
    except Exception:
        return False


def resume_webview(form: Any) -> bool:
    """Resume a previously suspended WebView2 renderer before showing. Must run on UI thread."""
    core = get_core_webview2(form)
    if core is None:
        return False
    try:
        core.Resume()
        return True
    except Exception:
        return False


def _get_webview_control(form: Any) -> Any:
    if form is None:
        return None
    try:
        browser = getattr(form, "browser", None)
        wv = getattr(browser, "webview", None) if browser is not None else None
        if wv is not None:
            return wv
    except Exception:
        pass
    try:
        for ctrl in form.Controls:
            if getattr(ctrl, "CoreWebView2", None) is not None:
                return ctrl
    except Exception:
        pass
    return None


def freeze_webview_layout(form: Any, width: int, height: int) -> bool:
    """Detach WebView2 Dock and hold a fixed size so parent Form resizes clip in DWM at 120Hz+ without reallocating Chromium swapchains."""
    wv = _get_webview_control(form)
    if wv is None:
        return False
    try:
        import System.Drawing as Drawing
        import System.Windows.Forms as WinForms

        dock_none = getattr(WinForms.DockStyle, "None")
        form.SuspendLayout()
        if wv.Dock != dock_none:
            wv.Dock = dock_none
        wv.Location = Drawing.Point(0, 0)
        target_w = max(1, int(width))
        target_h = max(1, int(height))
        if wv.Width != target_w or wv.Height != target_h:
            wv.Size = Drawing.Size(target_w, target_h)
        form.ResumeLayout(False)
        return True
    except Exception:
        try:
            form.ResumeLayout(False)
        except Exception:
            pass
        return False


def unfreeze_webview_layout(form: Any) -> bool:
    """Restore WebView2 DockStyle.Fill after a smooth DWM height animation."""
    wv = _get_webview_control(form)
    if wv is None:
        return False
    try:
        import System.Windows.Forms as WinForms

        if wv.Dock != WinForms.DockStyle.Fill:
            wv.Dock = WinForms.DockStyle.Fill
        form.PerformLayout()
        return True
    except Exception:
        return False
