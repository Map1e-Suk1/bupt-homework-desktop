from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import math
import time
import tkinter as tk
from tkinter import font as tkfont
from typing import Any, Callable, Sequence

from PIL import Image, ImageDraw, ImageTk

from app.ui_theme import FONT_FAMILY

CORNER_RADIUS = 8
TAG_RADIUS = 8

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_BORDER_COLOR = 34
DWMWCP_ROUND = 2


class _DEVMODEW(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", ctypes.c_wchar * 32),
        ("dmSpecVersion", ctypes.c_ushort),
        ("dmDriverVersion", ctypes.c_ushort),
        ("dmSize", ctypes.c_ushort),
        ("dmDriverExtra", ctypes.c_ushort),
        ("dmFields", ctypes.c_uint),
        ("dmPositionX", ctypes.c_long),
        ("dmPositionY", ctypes.c_long),
        ("dmDisplayOrientation", ctypes.c_uint),
        ("dmDisplayFixedOutput", ctypes.c_uint),
        ("dmColor", ctypes.c_short),
        ("dmDuplex", ctypes.c_short),
        ("dmYResolution", ctypes.c_short),
        ("dmTTOption", ctypes.c_short),
        ("dmCollate", ctypes.c_short),
        ("dmFormName", ctypes.c_wchar * 32),
        ("dmLogPixels", ctypes.c_ushort),
        ("dmBitsPerPel", ctypes.c_uint),
        ("dmPelsWidth", ctypes.c_uint),
        ("dmPelsHeight", ctypes.c_uint),
        ("dmDisplayFlags", ctypes.c_uint),
        ("dmDisplayFrequency", ctypes.c_uint),
    ]


_CACHED_HZ: int | None = None
_TIMER_REFCOUNT = 0


def get_display_refresh_hz() -> int:
    """Detect the primary Windows monitor refresh rate (e.g., 60, 120, 144, 200, 240 Hz)."""
    global _CACHED_HZ
    if _CACHED_HZ is not None:
        return _CACHED_HZ
    hz = 60
    try:
        dm = _DEVMODEW()
        dm.dmSize = ctypes.sizeof(_DEVMODEW)
        if ctypes.windll.user32.EnumDisplaySettingsW(None, -1, ctypes.byref(dm)):
            val = int(dm.dmDisplayFrequency)
            if 30 <= val <= 500:
                hz = val
    except Exception:
        pass
    _CACHED_HZ = hz
    return hz


def get_frame_interval_ms() -> int:
    """Return frame interval in ms matching native display Hz without artificial cap."""
    hz = get_display_refresh_hz()
    return max(2, int(round(1000.0 / hz)))


def acquire_high_res_timer() -> None:
    """Request 1ms Windows timer precision while animations or drags are active."""
    global _TIMER_REFCOUNT
    if _TIMER_REFCOUNT == 0:
        try:
            ctypes.windll.winmm.timeBeginPeriod(1)
        except Exception:
            pass
    _TIMER_REFCOUNT += 1


def release_high_res_timer() -> None:
    global _TIMER_REFCOUNT
    if _TIMER_REFCOUNT <= 0:
        _TIMER_REFCOUNT = 0
        return
    _TIMER_REFCOUNT -= 1
    if _TIMER_REFCOUNT == 0:
        try:
            ctypes.windll.winmm.timeEndPeriod(1)
        except Exception:
            pass


def _hex_to_rgba(color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    c = color.strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), alpha)


def _hex_to_colorref(color: str) -> int:
    r, g, b, _ = _hex_to_rgba(color)
    return (b << 16) | (g << 8) | r


def get_monitor_work_rect(x: int, y: int) -> tuple[int, int, int, int]:
    """Return (left, top, right, bottom) work-area rect for the monitor nearest to (x, y)."""
    try:
        user32 = ctypes.windll.user32

        class _RECT(ctypes.Structure):
            _fields_ = [
                ("left", wt.LONG),
                ("top", wt.LONG),
                ("right", wt.LONG),
                ("bottom", wt.LONG),
            ]

        class _MONITORINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wt.DWORD),
                ("rcMonitor", _RECT),
                ("rcWork", _RECT),
                ("dwFlags", wt.DWORD),
            ]

        user32.MonitorFromRect.argtypes = [ctypes.POINTER(_RECT), wt.DWORD]
        user32.MonitorFromRect.restype = wt.HMONITOR
        user32.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.POINTER(_MONITORINFO)]
        user32.GetMonitorInfoW.restype = wt.BOOL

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


def flush_window_paint(window: tk.Misc) -> None:
    """Synchronously dispatch pending Win32 WM_PAINT messages and Tk canvas redraws."""
    try:
        hwnd = get_hwnd(window)
        if hwnd:
            # RDW_UPDATENOW | RDW_ALLCHILDREN (without RDW_INVALIDATE) paints dirty child HWNDs synchronously.
            ctypes.windll.user32.RedrawWindow(hwnd, None, None, 0x0180)
    except Exception:
        pass
    try:
        window.update_idletasks()
    except Exception:
        pass


def get_hwnd(window: tk.Misc) -> int:
    """Return the top-level Win32 HWND for a Tk/Toplevel window."""
    window.update_idletasks()
    wid = window.winfo_id()
    try:
        parent = ctypes.windll.user32.GetParent(wid)
        if parent:
            return int(parent)
    except Exception:
        pass
    return int(wid)


def apply_dwm_rounded_window(
    window: tk.Misc,
    *,
    border_color: str,
    is_dark: bool = False,
) -> bool:
    """Enable Windows 11 DWM hardware-antialiased rounded corners (~8px) and crisp 1px border."""
    try:
        hwnd = get_hwnd(window)
        if not hwnd:
            return False
        dwmapi = ctypes.windll.dwmapi
        dark_val = ctypes.c_int(1 if is_dark else 0)
        dwmapi.DwmSetWindowAttribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(dark_val), 4)

        pref = ctypes.c_int(DWMWCP_ROUND)
        res = dwmapi.DwmSetWindowAttribute(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(pref), 4)

        cref = ctypes.c_int(_hex_to_colorref(border_color))
        dwmapi.DwmSetWindowAttribute(hwnd, DWMWA_BORDER_COLOR, ctypes.byref(cref), 4)
        return res == 0
    except Exception:
        return False


def force_window_foreground(window: tk.Misc) -> None:
    """Ensure a Toplevel receives Win32 foreground focus (useful for tray menus)."""
    try:
        hwnd = get_hwnd(window)
        if hwnd:
            ctypes.windll.user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


def render_rounded_rect_image(
    width: int,
    height: int,
    *,
    fill: str,
    outer_bg: str,
    radius: int = CORNER_RADIUS,
    border_color: str | None = None,
    border_width: int = 1,
    scale: int = 4,
) -> ImageTk.PhotoImage:
    """Render an antialiased 8px-rounded rectangle composited cleanly onto outer_bg."""
    w = max(4, int(width))
    h = max(4, int(height))
    sw, sh = w * scale, h * scale
    r = min(radius, max(2, min(w, h) // 2)) * scale

    img = Image.new("RGBA", (sw, sh), _hex_to_rgba(outer_bg, 255))
    draw = ImageDraw.Draw(img)

    outline = _hex_to_rgba(border_color, 255) if border_color else None
    bw = max(1, border_width) * scale if outline else 0
    draw.rounded_rectangle(
        (0, 0, sw - 1, sh - 1),
        radius=r,
        fill=_hex_to_rgba(fill, 255),
        outline=outline,
        width=bw,
    )
    resized = img.resize((w, h), Image.Resampling.LANCZOS)
    return ImageTk.PhotoImage(resized)


class RoundedCard(tk.Frame):
    """Container card/box with crisp antialiased 8px rounded corners and 1px border."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        bg: str,
        parent_bg: str,
        border_color: str | None = None,
        radius: int = CORNER_RADIUS,
        padx: int = 12,
        pady: int = 10,
        cursor: str = "",
    ) -> None:
        super().__init__(parent, bg=parent_bg, bd=0, highlightthickness=0, cursor=cursor)
        self._card_bg = bg
        self._parent_bg = parent_bg
        self._border_color = border_color
        self._radius = radius
        self._photo: ImageTk.PhotoImage | None = None
        self._photo_cache: dict[tuple[int, int, str, str | None, str], ImageTk.PhotoImage] = {}
        self._bg_item: int | None = None
        self._last_size: tuple[int, int] = (0, 0)

        self.bg_canvas = tk.Canvas(
            self,
            bg=parent_bg,
            highlightthickness=0,
            bd=0,
            cursor=cursor,
        )
        self.bg_canvas.place(x=0, y=0, relwidth=1.0, relheight=1.0)

        self.body = tk.Frame(self, bg=bg, cursor=cursor)
        # Ensure inner body stays clear of the 8px corner arcs (>= 5px margin when border present)
        pad_x = max(6, int(padx))
        pad_y = max(6, int(pady))
        self.body.pack(fill="both", expand=True, padx=pad_x, pady=pad_y)
        tk.Misc.lower(self.bg_canvas)

        self.bind("<Configure>", self._on_configure)

    def _on_configure(self, event: tk.Event) -> None:
        w = int(event.width)
        h = int(event.height)
        if w <= 6 or h <= 6:
            return
        if (w, h) == self._last_size:
            return
        self._last_size = (w, h)
        self._redraw(w, h)

    def _redraw(self, w: int, h: int) -> None:
        key = (w, h, self._card_bg, self._border_color, self._parent_bg)
        photo = self._photo_cache.get(key)
        if photo is None:
            if len(self._photo_cache) > 6:
                self._photo_cache.clear()
            scale = 2 if (w * h) > 22000 else 4
            photo = render_rounded_rect_image(
                w,
                h,
                fill=self._card_bg,
                outer_bg=self._parent_bg,
                radius=self._radius,
                border_color=self._border_color,
                border_width=1,
                scale=scale,
            )
            self._photo_cache[key] = photo
        self._photo = photo
        if self._bg_item is None:
            self._bg_item = self.bg_canvas.create_image(0, 0, anchor="nw", image=photo)
        else:
            self.bg_canvas.itemconfigure(self._bg_item, image=photo)

    def set_colors(
        self,
        *,
        bg: str | None = None,
        parent_bg: str | None = None,
        border_color: str | None = None,
    ) -> None:
        changed = False
        if bg is not None and bg != self._card_bg:
            self._card_bg = bg
            self.body.configure(bg=bg)
            changed = True
        if parent_bg is not None and parent_bg != self._parent_bg:
            self._parent_bg = parent_bg
            self.configure(bg=parent_bg)
            self.bg_canvas.configure(bg=parent_bg)
            changed = True
        if border_color != self._border_color:
            self._border_color = border_color
            changed = True
        if changed:
            w, h = self._last_size
            if w > 6 and h > 6:
                self._redraw(w, h)

    def bind_click(self, callback: Callable[[tk.Event], None]) -> None:
        for w in (self, self.bg_canvas, self.body):
            w.bind("<Button-1>", callback)


class RoundedButton(tk.Canvas):
    """Crisp antialiased 8px-rounded button with optional vector icons and hover states."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        text: str = "",
        icon: str | None = None,
        command: Callable[[], None] | None = None,
        bg: str = "#E2E8F0",
        fg: str = "#0F172A",
        hover_bg: str | None = None,
        hover_fg: str | None = None,
        active_bg: str | None = None,
        parent_bg: str | None = None,
        border_color: str | None = None,
        radius: int = CORNER_RADIUS,
        font: tuple[Any, ...] = (FONT_FAMILY, 9),
        padx: int = 12,
        pady: int = 6,
        width: int | None = None,
        height: int | None = None,
        anchor: str = "center",
        text_padx: int = 0,
    ) -> None:
        self._text = text
        self._icon = icon
        self._command = command
        self._bg = bg
        self._fg = fg
        self._hover_bg = hover_bg or self._auto_shift_color(bg, -12)
        self._hover_fg = hover_fg
        self._active_bg = active_bg or self._auto_shift_color(bg, -24)
        self._parent_bg = parent_bg or str(parent.cget("bg"))
        self._border_color = border_color
        self._radius = radius
        self._font = font
        self._padx = padx
        self._pady = pady
        self._fixed_width = width
        self._fixed_height = height
        self._anchor = anchor
        self._text_padx = text_padx

        self._hovered = False
        self._pressed = False
        self._photo_cache: dict[tuple[str, int, int, str | None, str], ImageTk.PhotoImage] = {}
        self._bg_item: int | None = None
        self._fg_items: list[int] = []

        calc_w, calc_h = self._measure()
        super().__init__(
            parent,
            width=calc_w,
            height=calc_h,
            bg=self._parent_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._cur_w = calc_w
        self._cur_h = calc_h
        self._redraw()

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Configure>", self._on_configure)

    @staticmethod
    def _auto_shift_color(hex_color: str, delta: int) -> str:
        r, g, b, _ = _hex_to_rgba(hex_color)
        if (r + g + b) < 180 and delta < 0:
            delta = -delta + 8
        nr = max(0, min(255, r + delta))
        ng = max(0, min(255, g + delta))
        nb = max(0, min(255, b + delta))
        return f"#{nr:02X}{ng:02X}{nb:02X}"

    def _measure(self) -> tuple[int, int]:
        if self._icon and self._fixed_width and self._fixed_height:
            return int(self._fixed_width), int(self._fixed_height)
        f = self._font if isinstance(self._font, tkfont.Font) else tkfont.Font(font=self._font)
        tw = f.measure(self._text) if self._text else 12
        th = f.metrics("linespace")
        w = self._fixed_width if self._fixed_width is not None else max(30, tw + self._padx * 2)
        h = self._fixed_height if self._fixed_height is not None else max(28, th + self._pady * 2)
        return int(w), int(h)

    def _current_fill(self) -> str:
        if self._pressed:
            return self._active_bg
        if self._hovered:
            return self._hover_bg
        return self._bg

    def _current_fg(self) -> str:
        if self._hovered and self._hover_fg:
            return self._hover_fg
        return self._fg

    def _redraw(self) -> None:
        w = max(4, self._cur_w)
        h = max(4, self._cur_h)
        fill = self._current_fill()
        fg = self._current_fg()
        key = (fill, w, h, self._border_color, self._parent_bg)
        photo = self._photo_cache.get(key)
        if photo is None:
            if len(self._photo_cache) > 12:
                self._photo_cache.clear()
            photo = render_rounded_rect_image(
                w,
                h,
                fill=fill,
                outer_bg=self._parent_bg,
                radius=self._radius,
                border_color=self._border_color,
            )
            self._photo_cache[key] = photo

        if self._bg_item is None:
            self._bg_item = self.create_image(0, 0, anchor="nw", image=photo)
        else:
            self.itemconfigure(self._bg_item, image=photo)

        for item_id in self._fg_items:
            self.delete(item_id)
        self._fg_items.clear()

        cx = w / 2.0
        cy = h / 2.0
        if self._icon == "minimize":
            half_w = max(4.0, min(5.0, w * 0.16))
            line_id = self.create_line(
                cx - half_w,
                cy,
                cx + half_w,
                cy,
                fill=fg,
                width=1.6,
                capstyle=tk.ROUND,
            )
            self._fg_items.append(line_id)
            return

        if self._icon == "close":
            half = max(3.5, min(4.5, w * 0.15))
            l1 = self.create_line(
                cx - half,
                cy - half,
                cx + half,
                cy + half,
                fill=fg,
                width=1.6,
                capstyle=tk.ROUND,
            )
            l2 = self.create_line(
                cx + half,
                cy - half,
                cx - half,
                cy + half,
                fill=fg,
                width=1.6,
                capstyle=tk.ROUND,
            )
            self._fg_items.extend([l1, l2])
            return

        if self._anchor == "w":
            tx = self._text_padx or self._padx
            tk_anchor = "w"
        else:
            tx = w // 2
            tk_anchor = "center"

        tid = self.create_text(
            tx,
            h // 2,
            text=self._text,
            fill=fg,
            font=self._font,
            anchor=tk_anchor,
        )
        self._fg_items.append(tid)

    def _on_configure(self, event: tk.Event) -> None:
        if event.width > 4 and event.height > 4:
            if event.width != self._cur_w or event.height != self._cur_h:
                self._cur_w = int(event.width)
                self._cur_h = int(event.height)
                self._redraw()

    def _on_enter(self, _e: tk.Event) -> None:
        self._hovered = True
        self._redraw()

    def _on_leave(self, _e: tk.Event) -> None:
        self._hovered = False
        self._pressed = False
        self._redraw()

    def _on_press(self, _e: tk.Event) -> None:
        self._pressed = True
        self._redraw()

    def _on_release(self, event: tk.Event) -> None:
        was_pressed = self._pressed
        self._pressed = False
        self._redraw()
        if was_pressed and 0 <= event.x <= self._cur_w and 0 <= event.y <= self._cur_h:
            if self._command:
                self._command()

    def set_style(
        self,
        *,
        text: str | None = None,
        bg: str | None = None,
        fg: str | None = None,
        hover_bg: str | None = None,
        hover_fg: str | None = None,
        active_bg: str | None = None,
        border_color: str | None = None,
        parent_bg: str | None = None,
    ) -> None:
        resize_needed = False
        if text is not None and text != self._text:
            self._text = text
            resize_needed = self._fixed_width is None
        if bg is not None:
            self._bg = bg
            self._hover_bg = hover_bg or self._auto_shift_color(bg, -12)
            self._active_bg = active_bg or self._auto_shift_color(bg, -24)
        elif hover_bg is not None:
            self._hover_bg = hover_bg
        if hover_fg is not None:
            self._hover_fg = hover_fg
        if active_bg is not None:
            self._active_bg = active_bg
        if fg is not None:
            self._fg = fg
        if border_color is not None:
            self._border_color = border_color
        if parent_bg is not None:
            self._parent_bg = parent_bg
            self.configure(bg=parent_bg)

        if resize_needed:
            w, h = self._measure()
            self._cur_w, self._cur_h = w, h
            self.configure(width=w, height=h)
        self._redraw()

    def refresh_layout(self, *, width: int | None = None, height: int | None = None) -> None:
        if width is not None:
            self._fixed_width = int(width)
        if height is not None:
            self._fixed_height = int(height)
        w, h = self._measure()
        if w != self._cur_w or h != self._cur_h:
            self._cur_w, self._cur_h = w, h
            self.configure(width=w, height=h)
        self._redraw()


class RoundedTag(tk.Canvas):
    """Crisp antialiased 8px-rounded pill tag for course names, status badges, and countdowns."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        text: str,
        bg: str,
        fg: str,
        parent_bg: str | None = None,
        border_color: str | None = None,
        radius: int = TAG_RADIUS,
        font: tuple[Any, ...] = (FONT_FAMILY, 8, "bold"),
        padx: int = 8,
        pady: int = 3,
        max_width: int | None = None,
        cursor: str = "",
    ) -> None:
        self._text = text
        self._bg = bg
        self._fg = fg
        self._parent_bg = parent_bg or str(parent.cget("bg"))
        self._border_color = border_color
        self._radius = radius
        self._font = font
        self._padx = padx
        self._pady = pady
        self._max_width = max_width
        self._photo_cache: dict[tuple[str, int, int, str | None, str], ImageTk.PhotoImage] = {}
        self._bg_item: int | None = None
        self._text_item: int | None = None

        w, h, display_text = self._measure()
        super().__init__(
            parent,
            width=w,
            height=h,
            bg=self._parent_bg,
            highlightthickness=0,
            bd=0,
            cursor=cursor,
        )
        self._cur_w = w
        self._cur_h = h
        self._display_text = display_text
        self._redraw()

    def _measure(self) -> tuple[int, int, str]:
        f = self._font if isinstance(self._font, tkfont.Font) else tkfont.Font(font=self._font)
        txt = self._text
        tw = f.measure(txt)
        if self._max_width and tw + self._padx * 2 > self._max_width:
            avail = max(24, self._max_width - self._padx * 2 - f.measure("…"))
            trimmed = txt
            while trimmed and f.measure(trimmed) > avail:
                trimmed = trimmed[:-1]
            txt = f"{trimmed}…" if trimmed else txt[:1]
            tw = f.measure(txt)
        th = f.metrics("linespace")
        return int(tw + self._padx * 2), int(th + self._pady * 2), txt

    def _redraw(self) -> None:
        w = max(8, self._cur_w)
        h = max(8, self._cur_h)
        key = (self._bg, w, h, self._border_color, self._parent_bg)
        photo = self._photo_cache.get(key)
        if photo is None:
            if len(self._photo_cache) > 8:
                self._photo_cache.clear()
            photo = render_rounded_rect_image(
                w,
                h,
                fill=self._bg,
                outer_bg=self._parent_bg,
                radius=self._radius,
                border_color=self._border_color,
            )
            self._photo_cache[key] = photo

        if self._bg_item is None:
            self._bg_item = self.create_image(0, 0, anchor="nw", image=photo)
        else:
            self.itemconfigure(self._bg_item, image=photo)

        if self._text_item is None:
            self._text_item = self.create_text(
                w // 2,
                h // 2,
                text=self._display_text,
                fill=self._fg,
                font=self._font,
                anchor="center",
            )
        else:
            self.coords(self._text_item, w // 2, h // 2)
            self.itemconfigure(self._text_item, text=self._display_text, fill=self._fg, font=self._font)

    def set_content(
        self,
        *,
        text: str | None = None,
        bg: str | None = None,
        fg: str | None = None,
        parent_bg: str | None = None,
        border_color: str | None = None,
    ) -> None:
        changed = False
        if text is not None and text != self._text:
            self._text = text
            changed = True
        if bg is not None and bg != self._bg:
            self._bg = bg
            changed = True
        if fg is not None and fg != self._fg:
            self._fg = fg
            changed = True
        if parent_bg is not None and parent_bg != self._parent_bg:
            self._parent_bg = parent_bg
            self.configure(bg=parent_bg)
            changed = True
        if border_color != self._border_color:
            self._border_color = border_color
            changed = True
        if not changed:
            return
        w, h, display_text = self._measure()
        self._display_text = display_text
        if w != self._cur_w or h != self._cur_h:
            self._cur_w, self._cur_h = w, h
            self.configure(width=w, height=h)
        self._redraw()

    def refresh_layout(self, *, max_width: int | None = None) -> None:
        if max_width is not None:
            self._max_width = int(max_width)
        w, h, display_text = self._measure()
        self._display_text = display_text
        if w != self._cur_w or h != self._cur_h:
            self._cur_w, self._cur_h = w, h
            self.configure(width=w, height=h)
        self._redraw()


class ToggleSwitch(tk.Canvas):
    """Modern 8px-rounded block toggle switch backed by a tk.BooleanVar."""

    WIDTH = 46
    HEIGHT = 24

    def __init__(
        self,
        parent: tk.Misc,
        *,
        variable: tk.BooleanVar,
        on_bg: str,
        off_bg: str,
        knob_bg: str = "#FFFFFF",
        parent_bg: str,
        command: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(
            parent,
            width=self.WIDTH,
            height=self.HEIGHT,
            bg=parent_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.variable = variable
        self._on_bg = on_bg
        self._off_bg = off_bg
        self._knob_bg = knob_bg
        self._parent_bg = parent_bg
        self._command = command
        self._photo_cache: dict[tuple[bool, str, str, str, str], ImageTk.PhotoImage] = {}
        self._bg_item: int | None = None

        self.bind("<Button-1>", self._toggle)
        self.variable.trace_add("write", lambda *_: self._redraw())
        self._redraw()

    def set_theme(
        self,
        *,
        on_bg: str,
        off_bg: str,
        knob_bg: str,
        parent_bg: str,
    ) -> None:
        self._on_bg = on_bg
        self._off_bg = off_bg
        self._knob_bg = knob_bg
        self._parent_bg = parent_bg
        self.configure(bg=parent_bg)
        self._redraw()

    def _toggle(self, _e: tk.Event) -> None:
        self.variable.set(not bool(self.variable.get()))
        if self._command:
            self._command()

    def _redraw(self) -> None:
        active = bool(self.variable.get())
        key = (active, self._on_bg, self._off_bg, self._knob_bg, self._parent_bg)
        photo = self._photo_cache.get(key)
        if photo is None:
            scale = 4
            w, h = self.WIDTH, self.HEIGHT
            sw, sh = w * scale, h * scale
            track_col = self._on_bg if active else self._off_bg
            img = Image.new("RGBA", (sw, sh), _hex_to_rgba(self._parent_bg, 255))
            draw = ImageDraw.Draw(img)
            draw.rounded_rectangle(
                (0, 0, sw - 1, sh - 1),
                radius=CORNER_RADIUS * scale,
                fill=_hex_to_rgba(track_col, 255),
            )
            pad = 3 * scale
            kw = 20 * scale
            kh = sh - pad * 2
            kx0 = (sw - pad - kw) if active else pad
            knob_r = max(2 * scale, (CORNER_RADIUS - 3) * scale)
            draw.rounded_rectangle(
                (kx0, pad, kx0 + kw - 1, pad + kh - 1),
                radius=knob_r,
                fill=_hex_to_rgba(self._knob_bg, 255),
            )
            photo = ImageTk.PhotoImage(img.resize((w, h), Image.Resampling.LANCZOS))
            if len(self._photo_cache) > 12:
                self._photo_cache.clear()
            self._photo_cache[key] = photo

        if self._bg_item is None:
            self._bg_item = self.create_image(0, 0, anchor="nw", image=photo)
        else:
            self.itemconfigure(self._bg_item, image=photo)


class RoundedSlider(tk.Canvas):
    """High-contrast antialiased slider with accent fill bar and ringed thumb."""

    PAD_X = 10

    def __init__(
        self,
        parent: tk.Misc,
        *,
        variable: tk.DoubleVar,
        from_: float = 0.55,
        to: float = 1.0,
        step: float = 0.02,
        width: int = 160,
        height: int = 26,
        track_bg: str,
        fill_bg: str,
        knob_bg: str,
        knob_border: str,
        parent_bg: str,
        on_change: Callable[[float], None] | None = None,
    ) -> None:
        super().__init__(
            parent,
            width=width,
            height=height,
            bg=parent_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.variable = variable
        self._from = float(from_)
        self._to = float(to)
        self._step = float(step)
        self._slider_w = int(width)
        self._slider_h = int(height)
        self._track_bg = track_bg
        self._fill_bg = fill_bg
        self._knob_bg = knob_bg
        self._knob_border = knob_border
        self._parent_bg = parent_bg
        self._on_change = on_change
        self._hovered = False
        self._dragging = False
        self._photo: ImageTk.PhotoImage | None = None
        self._img_item: int | None = None

        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)
        self._redraw()

    def set_theme(
        self,
        *,
        track_bg: str,
        fill_bg: str,
        knob_bg: str,
        knob_border: str,
        parent_bg: str,
    ) -> None:
        self._track_bg = track_bg
        self._fill_bg = fill_bg
        self._knob_bg = knob_bg
        self._knob_border = knob_border
        self._parent_bg = parent_bg
        self.configure(bg=parent_bg)
        self._redraw()

    def _set_hover(self, state: bool) -> None:
        self._hovered = state
        self._redraw()

    def _val_from_x(self, x: float) -> float:
        span_px = max(1.0, self._slider_w - self.PAD_X * 2)
        ratio = max(0.0, min(1.0, (x - self.PAD_X) / span_px))
        raw = self._from + ratio * (self._to - self._from)
        if self._step > 0:
            raw = round(raw / self._step) * self._step
        return max(self._from, min(self._to, round(raw, 4)))

    def _on_press(self, event: tk.Event) -> None:
        self._dragging = True
        self._update_from_x(event.x)

    def _on_drag(self, event: tk.Event) -> None:
        if self._dragging:
            self._update_from_x(event.x)

    def _on_release(self, _event: tk.Event) -> None:
        self._dragging = False
        self._redraw()

    def _update_from_x(self, x: float) -> None:
        val = self._val_from_x(x)
        if abs(val - float(self.variable.get())) > 1e-6:
            self.variable.set(val)
            self._redraw()
            if self._on_change:
                self._on_change(val)

    def _redraw(self) -> None:
        scale = 4
        w, h = self._slider_w, self._slider_h
        sw, sh = w * scale, h * scale
        img = Image.new("RGBA", (sw, sh), _hex_to_rgba(self._parent_bg, 255))
        draw = ImageDraw.Draw(img)

        val = float(self.variable.get())
        ratio = max(0.0, min(1.0, (val - self._from) / max(1e-6, self._to - self._from)))
        px = self.PAD_X * scale
        cy = sh // 2
        track_h = 6 * scale
        ty0 = cy - track_h // 2
        ty1 = ty0 + track_h
        r_track = track_h // 2

        # Base contrast track
        draw.rounded_rectangle(
            (px, ty0, sw - px, ty1),
            radius=r_track,
            fill=_hex_to_rgba(self._track_bg, 255),
        )
        # Active accent portion
        kx = int(px + ratio * (sw - px * 2))
        if kx > px + r_track:
            draw.rounded_rectangle(
                (px, ty0, kx, ty1),
                radius=r_track,
                fill=_hex_to_rgba(self._fill_bg, 255),
            )

        # High-contrast 8px-style rounded block thumb
        active = self._hovered or self._dragging
        kw_half = (7 if active else 6) * scale
        kh_half = (9 if active else 8) * scale
        draw.rounded_rectangle(
            (kx - kw_half, cy - kh_half, kx + kw_half, cy + kh_half),
            radius=min(CORNER_RADIUS, 5) * scale,
            fill=_hex_to_rgba(self._knob_bg, 255),
            outline=_hex_to_rgba(self._knob_border, 255),
            width=int(2.2 * scale),
        )

        self._photo = ImageTk.PhotoImage(img.resize((w, h), Image.Resampling.LANCZOS))
        if self._img_item is None:
            self._img_item = self.create_image(0, 0, anchor="nw", image=self._photo)
        else:
            self.itemconfigure(self._img_item, image=self._photo)


class SegmentedControl(RoundedCard):
    """8px-rounded segmented option selector (e.g., 跟随系统 / 浅色 / 深色)."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        options: Sequence[tuple[str, str]],
        value: str,
        bg_track: str,
        parent_bg: str,
        bg_selected: str,
        fg_selected: str,
        fg_unselected: str,
        hover_bg: str,
        border_color: str,
        on_change: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(
            parent,
            bg=bg_track,
            parent_bg=parent_bg,
            border_color=border_color,
            radius=CORNER_RADIUS,
            padx=4,
            pady=4,
        )
        self._choices = list(options)
        self._value = value
        self._bg_track = bg_track
        self._bg_selected = bg_selected
        self._fg_selected = fg_selected
        self._fg_unselected = fg_unselected
        self._hover_bg = hover_bg
        self._on_change = on_change
        self._buttons: dict[str, RoundedButton] = {}

        for opt_val, opt_label in self._choices:
            btn = RoundedButton(
                self.body,
                text=opt_label,
                command=lambda v=opt_val: self.set_value(v, notify=True),
                bg=bg_selected if opt_val == value else bg_track,
                fg=fg_selected if opt_val == value else fg_unselected,
                hover_bg=bg_selected if opt_val == value else hover_bg,
                parent_bg=bg_track,
                radius=CORNER_RADIUS,
                font=(FONT_FAMILY, 9, "bold" if opt_val == value else "normal"),
                padx=12,
                pady=5,
            )
            btn.pack(side="left", expand=True, fill="x", padx=2)
            self._buttons[opt_val] = btn

    def set_theme(
        self,
        *,
        bg_track: str,
        parent_bg: str,
        bg_selected: str,
        fg_selected: str,
        fg_unselected: str,
        hover_bg: str,
        border_color: str,
    ) -> None:
        self._bg_track = bg_track
        self._bg_selected = bg_selected
        self._fg_selected = fg_selected
        self._fg_unselected = fg_unselected
        self._hover_bg = hover_bg
        self.set_colors(bg=bg_track, parent_bg=parent_bg, border_color=border_color)
        self.set_value(self._value, notify=False)

    def set_value(self, value: str, *, notify: bool = False) -> None:
        self._value = value
        for opt_val, btn in self._buttons.items():
            selected = opt_val == self._value
            btn.set_style(
                bg=self._bg_selected if selected else self._bg_track,
                fg=self._fg_selected if selected else self._fg_unselected,
                hover_bg=self._bg_selected if selected else self._hover_bg,
                parent_bg=self._bg_track,
            )
        if notify and self._on_change:
            self._on_change(value)


class SmoothScrollController:
    """Time-delta smooth scroller synced to the display's native refresh rate."""

    def __init__(self, canvas: tk.Canvas, *, step_px: float = 88.0) -> None:
        self.canvas = canvas
        self.step_px = step_px
        self._target_y: float | None = None
        self._anim_id: str | None = None
        self._last_ts: float = 0.0
        self._holding_timer = False

    def _bounds(self) -> tuple[float, float, float]:
        bbox = self.canvas.bbox("all")
        if not bbox:
            return (0.0, 0.0, 0.0)
        total_h = float(max(0, bbox[3] - bbox[1]))
        view_h = float(max(1, self.canvas.winfo_height()))
        max_top = max(0.0, total_h - view_h)
        cur_frac = self.canvas.yview()[0] if total_h > 0 else 0.0
        cur_y = cur_frac * total_h
        return (cur_y, max_top, total_h)

    def _acquire_timer(self) -> None:
        if not self._holding_timer:
            acquire_high_res_timer()
            self._holding_timer = True

    def _release_timer(self) -> None:
        if self._holding_timer:
            release_high_res_timer()
            self._holding_timer = False

    def cancel(self) -> None:
        if self._anim_id is not None:
            try:
                self.canvas.after_cancel(self._anim_id)
            except Exception:
                pass
            self._anim_id = None
        self._target_y = None
        self._release_timer()

    def on_wheel(self, event: tk.Event) -> None:
        cur_y, max_top, total_h = self._bounds()
        if max_top <= 1.0 or total_h <= 1.0:
            return
        delta = getattr(event, "delta", 0)
        if delta == 0:
            return
        base_y = cur_y if self._target_y is None else self._target_y
        move = (-delta / 120.0) * self.step_px
        self._target_y = max(0.0, min(max_top, base_y + move))
        if self._anim_id is None:
            self._last_ts = time.perf_counter()
            self._acquire_timer()
            self._tick()

    def scroll_to_y(self, target_y: float) -> None:
        _, max_top, total_h = self._bounds()
        if max_top <= 1.0 or total_h <= 1.0:
            return
        self._target_y = max(0.0, min(max_top, target_y))
        if self._anim_id is None:
            self._last_ts = time.perf_counter()
            self._acquire_timer()
            self._tick()

    def _tick(self) -> None:
        self._anim_id = None
        if self._target_y is None:
            self._release_timer()
            return
        try:
            if not self.canvas.winfo_exists():
                self._target_y = None
                self._release_timer()
                return
        except Exception:
            self._target_y = None
            self._release_timer()
            return

        cur_y, max_top, total_h = self._bounds()
        if max_top <= 1.0 or total_h <= 1.0:
            self._target_y = None
            self._release_timer()
            return

        now = time.perf_counter()
        dt = max(0.001, min(0.05, now - self._last_ts))
        self._last_ts = now

        target = max(0.0, min(max_top, self._target_y))
        diff = target - cur_y
        if abs(diff) <= 1.25:
            self.canvas.yview_moveto(target / total_h)
            self._target_y = None
            self._release_timer()
            return

        # Frame-rate-independent exponential ease-out running at native monitor Hz
        alpha = 1.0 - math.exp(-18.0 * dt)
        step = diff * alpha
        if abs(step) < 1.0:
            step = 1.0 if diff > 0 else -1.0
        next_y = cur_y + step
        if (diff > 0 and next_y >= target) or (diff < 0 and next_y <= target):
            self.canvas.yview_moveto(target / total_h)
            self._target_y = None
            self._release_timer()
            return
        self.canvas.yview_moveto(next_y / total_h)
        after_y = self.canvas.yview()[0] * total_h
        if abs(after_y - cur_y) < 0.05 and abs(diff) <= 3.0:
            self.canvas.yview_moveto(target / total_h)
            self._target_y = None
            self._release_timer()
            return
        self._anim_id = self.canvas.after(get_frame_interval_ms(), self._tick)
