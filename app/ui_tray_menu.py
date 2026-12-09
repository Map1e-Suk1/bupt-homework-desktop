from __future__ import annotations

import ctypes
import io
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any, Callable

import pystray
from PIL import Image, ImageDraw, ImageFont
from pystray._util import win32 as pystray_win32

from app.config_store import DataStore
from app.ui_theme import get_palette
from app.win32_window import (
    apply_dwm_chrome,
    attach_hidden_taskbar_owner,
    enforce_no_taskbar_button,
    force_foreground,
    get_monitor_work_rect,
    get_window_dpi_scale,
)

SWP_SHOWWINDOW = 0x0040
HWND_TOPMOST = ctypes.c_void_p(-1)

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


class CustomTrayIcon(pystray.Icon):
    """pystray Icon that routes left-click and right-click to custom callbacks."""

    def __init__(
        self,
        name: str,
        icon,
        title: str,
        *,
        on_left_click: Callable[[], None],
        on_right_click: Callable[[int, int], None],
    ) -> None:
        super().__init__(name, icon, title, menu=None)
        self._on_left_click = on_left_click
        self._on_right_click = on_right_click

    def _on_notify(self, wparam, lparam):  # type: ignore[override]
        if lparam == pystray_win32.WM_LBUTTONUP:
            try:
                self._on_left_click()
            except Exception:
                pass
        elif lparam == pystray_win32.WM_RBUTTONUP:
            point = wintypes.POINT()
            try:
                pystray_win32.GetCursorPos(ctypes.byref(point))
            except Exception:
                point.x, point.y = 0, 0
            try:
                self._on_right_click(int(point.x), int(point.y))
            except Exception:
                pass


class TrayContextMenu:
    """WeChat-style 8px-rounded floating tray menu running on the WinForms STA thread."""

    WIDTH = 176
    BTN_HEIGHT = 44
    PAD = 8
    GAP = 4

    def __init__(
        self,
        store: DataStore,
        project_dir: Path,
        *,
        on_open_settings: Callable[[], None],
        on_quit: Callable[[], None],
    ) -> None:
        self.store = store
        self.project_dir = project_dir
        self.on_open_settings = on_open_settings
        self.on_quit = on_quit
        self.visible = False
        self._hover_idx: int = -1
        self._pressed_idx: int = -1
        self._form: Any = None
        self._pic: Any = None
        self._ui_dispatcher: Any = None
        self._applied_theme: str | None = None
        self._allow_close = False
        self._ignore_deactivate_until = 0.0
        self._scale = 1.0
        self.height = self.PAD * 2 + self.BTN_HEIGHT * 2 + self.GAP

        self._font_path = (
            self.project_dir / "assets" / "fonts" / "HarmonyOS_Sans_SC_Medium.ttf"
        )
        if not self._font_path.exists():
            self._font_path = (
                self.project_dir / "assets" / "fonts" / "HarmonyOS_Sans_SC_Regular.ttf"
            )

    def bind_dispatcher(self, form_for_invoke: Any) -> None:
        self._ui_dispatcher = form_for_invoke
        self._run_on_ui(self._ensure_form)

    def _run_on_ui(self, fn: Callable[[], None]) -> None:
        disp = self._ui_dispatcher
        if disp is None:
            return
        try:
            import System

            if disp.InvokeRequired:
                disp.BeginInvoke(System.Action(fn))
            else:
                fn()
        except Exception:
            pass

    def _ensure_form(self) -> None:
        if self._form is not None:
            return
        import System.Windows.Forms as WinForms

        form = WinForms.Form()
        form.FormBorderStyle = getattr(WinForms.FormBorderStyle, "None")
        form.ShowInTaskbar = False
        form.TopMost = True
        form.StartPosition = WinForms.FormStartPosition.Manual
        form.KeyPreview = True

        pic = WinForms.PictureBox()
        pic.Dock = WinForms.DockStyle.Fill
        pic.SizeMode = WinForms.PictureBoxSizeMode.Normal
        pic.Cursor = WinForms.Cursors.Hand

        pic.MouseMove += self._on_mouse_move
        pic.MouseLeave += self._on_mouse_leave
        pic.MouseDown += self._on_mouse_down
        pic.MouseUp += self._on_mouse_up
        form.Deactivate += self._on_deactivate
        form.KeyDown += self._on_key_down
        form.FormClosing += self._on_form_closing

        form.Controls.Add(pic)
        self._form = form
        self._pic = pic
        # Force handle creation while still hidden and attach hidden taskbar owner
        _ = form.Handle
        ico_p = self.project_dir / "assets" / "app_icon.ico"
        attach_hidden_taskbar_owner(form, ico_path=ico_p if ico_p.exists() else None)
        self._render()

    def _on_form_closing(self, _sender: Any, args: Any) -> None:
        import System.Windows.Forms as WinForms

        if not self._allow_close and args.CloseReason == WinForms.CloseReason.UserClosing:
            args.Cancel = True
            self.hide()

    def force_close(self) -> None:
        self._allow_close = True

        def _close() -> None:
            if self._form is not None:
                try:
                    self._form.Close()
                    self._form.Dispose()
                except Exception:
                    pass
                self._form = None

        self._run_on_ui(_close)

    def _on_key_down(self, _sender: Any, args: Any) -> None:
        import System.Windows.Forms as WinForms

        if args.KeyCode == WinForms.Keys.Escape:
            self.hide()

    def _on_deactivate(self, _sender: Any, _args: Any) -> None:
        if time.monotonic() < self._ignore_deactivate_until:
            return
        if self.visible:
            self._hide_sync()

    def _hit_index(self, py: int) -> int:
        s = self._scale
        pad = int(round(self.PAD * s))
        bh = int(round(self.BTN_HEIGHT * s))
        gap = int(round(self.GAP * s))
        if pad <= py < pad + bh:
            return 0
        if pad + bh + gap <= py < pad + bh * 2 + gap:
            return 1
        return -1

    def _on_mouse_move(self, _sender: Any, args: Any) -> None:
        idx = self._hit_index(int(args.Y))
        if idx != self._hover_idx:
            self._hover_idx = idx
            self._render()

    def _on_mouse_leave(self, _sender: Any, _args: Any) -> None:
        if self._hover_idx != -1 or self._pressed_idx != -1:
            self._hover_idx = -1
            self._pressed_idx = -1
            self._render()

    def _on_mouse_down(self, _sender: Any, args: Any) -> None:
        idx = self._hit_index(int(args.Y))
        if idx != self._pressed_idx:
            self._pressed_idx = idx
            self._render()

    def _on_mouse_up(self, _sender: Any, args: Any) -> None:
        idx = self._hit_index(int(args.Y))
        was_pressed = self._pressed_idx
        self._pressed_idx = -1
        self._render()
        if idx == 0 and was_pressed == 0:
            self._hide_sync()
            self._run_on_ui(self.on_open_settings)
        elif idx == 1 and was_pressed == 1:
            self._hide_sync()
            threading.Thread(target=self.on_quit, daemon=True).start()

    def _load_pil_font(self, px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        try:
            if self._font_path.exists():
                return ImageFont.truetype(str(self._font_path), px)
        except Exception:
            pass
        return ImageFont.load_default()

    def _render(self) -> None:
        if self._form is None or self._pic is None:
            return
        import System.Drawing as Drawing
        import System.IO as SysIO

        pal = get_palette(self.store.config.theme_mode, for_tray=True)
        self._applied_theme = pal.name
        hwnd = int(self._form.Handle.ToInt32())
        s = self._scale
        w = max(120, int(round(self.WIDTH * s)))
        h = max(80, int(round(self.height * s)))
        pad = int(round(self.PAD * s))
        bh = int(round(self.BTN_HEIGHT * s))
        gap = int(round(self.GAP * s))
        radius = max(4, int(round(8 * s)))

        ss = 2
        img = Image.new("RGB", (w * ss, h * ss), pal.tray_bg)
        draw = ImageDraw.Draw(img)

        labels = ("设置", "退出")
        font = self._load_pil_font(int(round(15 * s * ss)))
        for idx, text in enumerate(labels):
            y0 = pad + idx * (bh + gap)
            y1 = y0 + bh
            if self._pressed_idx == idx:
                bg = pal.tray_active
            elif self._hover_idx == idx:
                bg = pal.tray_hover
            else:
                bg = pal.tray_bg
            if bg != pal.tray_bg:
                draw.rounded_rectangle(
                    (pad * ss, y0 * ss, (w - pad) * ss - 1, y1 * ss - 1),
                    radius=radius * ss,
                    fill=bg,
                )
            tx = (pad + int(round(14 * s))) * ss
            ty = (y0 + bh // 2) * ss
            draw.text((tx, ty), text, fill=pal.tray_text, font=font, anchor="lm")

        final_img = img.resize((w, h), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        final_img.save(buf, format="PNG")
        ms = SysIO.MemoryStream(buf.getvalue())
        try:
            bmp = Drawing.Bitmap(ms)
            old = self._pic.Image
            self._pic.Image = bmp
            if old is not None:
                old.Dispose()
        finally:
            ms.Dispose()

        self._form.BackColor = Drawing.ColorTranslator.FromHtml(pal.tray_bg)
        apply_dwm_chrome(hwnd, is_dark=pal.is_dark, border_color=pal.tray_border)

    def apply_theme(self, *, force: bool = False) -> None:
        pal = get_palette(self.store.config.theme_mode, for_tray=True)
        if not force and self._applied_theme == pal.name:
            return
        self._run_on_ui(self._render)

    def show_at(self, cursor_x: int, cursor_y: int) -> None:
        def _show() -> None:
            import System.Drawing as Drawing

            self._ensure_form()
            if self._form is None:
                return
            hwnd = int(self._form.Handle.ToInt32())
            mon_l, mon_t, mon_r, mon_b = get_monitor_work_rect(cursor_x, cursor_y)
            try:
                self._scale = max(1.0, get_window_dpi_scale(hwnd))
            except Exception:
                self._scale = 1.0
            w = int(round(self.WIDTH * self._scale))
            h = int(round(self.height * self._scale))

            x = max(mon_l + 8, min(mon_r - w - 8, int(cursor_x) - w // 2))
            if cursor_y - mon_t > h + 18:
                y = int(cursor_y) - h - 12
            else:
                y = min(mon_b - h - 8, int(cursor_y) + 12)

            self._hover_idx = -1
            self._pressed_idx = -1
            self._ignore_deactivate_until = time.monotonic() + 0.22
            self._form.Location = Drawing.Point(int(x), int(y))
            self._form.Size = Drawing.Size(int(w), int(h))
            self._render()

            _user32.SetWindowPos(
                hwnd,
                HWND_TOPMOST,
                int(x),
                int(y),
                int(w),
                int(h),
                SWP_SHOWWINDOW,
            )
            self._form.Show()
            enforce_no_taskbar_button(hwnd)
            self.visible = True
            force_foreground(hwnd)
            try:
                self._form.Activate()
            except Exception:
                pass

        self._run_on_ui(_show)

    def _hide_sync(self) -> None:
        self.visible = False
        if self._form is not None:
            try:
                self._form.Hide()
            except Exception:
                pass

    def hide(self) -> None:
        self._run_on_ui(self._hide_sync)
