from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Callable

import webview

from app.config_store import DataStore, format_reminder_spec, parse_reminder_spec
from app.ui_assets_server import UIAssetServer
from app.ui_theme import get_palette, is_windows_light_theme, resolve_theme_name
from app.version import APP_VERSION, GITHUB_REPO_URL
from app.win32_window import (
    apply_dwm_chrome,
    attach_frameless_resize_subclass,
    attach_hidden_taskbar_owner,
    begin_native_drag,
    begin_native_resize,
    clamp_bounds_to_monitors,
    configure_webview_low_memory,
    enforce_no_taskbar_button,
    force_foreground,
    get_cursor_pos,
    get_form_hwnd,
    get_monitor_work_rect,
    get_window_dpi_scale,
    resume_webview,
    set_form_backgrounds,
    set_window_bounds,
    suspend_webview,
    trim_process_working_set,
)
from app.windows_integration import UCLOUD_URL, is_autostart_enabled, open_in_firefox, set_autostart


class _SettingsJsApi:
    """JS-to-Python bridge for the WebView2 Settings window."""

    def __init__(self, owner: SettingsWindow) -> None:
        self._owner = owner

    def start_drag(self) -> None:
        if self._owner._form is not None:
            begin_native_drag(self._owner._form)

    def start_resize(self, edge: str) -> None:
        if self._owner._form is not None:
            begin_native_resize(self._owner._form, str(edge or ""))

    def get_settings_data(self) -> dict[str, Any]:
        return self._owner.build_settings_payload()

    def preview_theme(self, theme_mode: str) -> None:
        self._owner._preview_theme(str(theme_mode or "system"))

    def preview_opacity(self, value: float) -> None:
        self._owner.on_opacity_preview(max(0.4, min(1.0, float(value))))

    def reset_board_position(self) -> None:
        self._owner.on_reset_board_pos()

    def open_ucloud(self) -> None:
        auth = self._owner.store.auth
        url = UCLOUD_URL if auth.auth_state != "ok" else (auth.home_url or UCLOUD_URL)
        open_in_firefox(url)

    def open_github(self) -> None:
        open_in_firefox(GITHUB_REPO_URL)

    def cancel_preview(self, orig_theme: str, orig_opacity: float) -> None:
        self._owner._cancel_and_hide(str(orig_theme or "system"), float(orig_opacity or 0.98))

    def save_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._owner._save_from_js(payload)

    def cas_login(self, username: str, password: str) -> dict[str, Any]:
        return self._owner._cas_login_from_js(str(username or ""), str(password or ""))

    def cas_clear(self) -> dict[str, Any]:
        return self._owner._cas_clear_from_js()

    def unipus_login(self, username: str, password: str) -> dict[str, Any]:
        return self._owner._unipus_login_from_js(str(username or ""), str(password or ""))

    def unipus_clear(self) -> dict[str, Any]:
        return self._owner._unipus_clear_from_js()


class SettingsWindow:
    """Edge WebView2 Settings window with 8px controls and smooth 200Hz scrolling."""

    WIDTH = 540
    HEIGHT = 650

    def __init__(
        self,
        store: DataStore,
        project_dir: Path,
        assets: UIAssetServer,
        *,
        on_saved: Callable[[], None],
        on_reset_board_pos: Callable[[], None],
        on_theme_preview: Callable[[], None],
        on_opacity_preview: Callable[[float], None],
        on_cas_login: Callable[[str, str], tuple[bool, str]] | None = None,
        on_cas_clear: Callable[[], None] | None = None,
        on_unipus_login: Callable[[str, str], tuple[bool, str]] | None = None,
        on_unipus_clear: Callable[[], None] | None = None,
        ico_path: Path | None = None,
    ) -> None:
        self.store = store
        self.project_dir = project_dir
        self.assets = assets
        self.on_saved = on_saved
        self.on_reset_board_pos = on_reset_board_pos
        self.on_theme_preview = on_theme_preview
        self.on_opacity_preview = on_opacity_preview
        self.on_cas_login = on_cas_login
        self.on_cas_clear = on_cas_clear
        self.on_unipus_login = on_unipus_login
        self.on_unipus_clear = on_unipus_clear
        self.ico_path = ico_path

        self._form: Any = None
        self._native_hooked = False
        self._loaded = False
        self._allow_close = False
        self._pending_show = False
        self._visible = False
        self._applied_theme_name: str | None = None
        self._win_lock = threading.Lock()
        self._suspend_lock = threading.Lock()
        self._suspend_timer: threading.Timer | None = None
        self._win: webview.Window | None = None
        self._api = _SettingsJsApi(self)

    def _ensure_window_created(self) -> None:
        with self._win_lock:
            if self._win is not None:
                return
            w = webview.create_window(
                "设置 - BUPT作业看板",
                url=self.assets.url("settings.html"),
                js_api=self._api,
                width=self.WIDTH,
                height=self.HEIGHT,
                frameless=True,
                easy_drag=False,
                hidden=True,
            )
            if w is not None:
                w.events.loaded += self._on_loaded
                self._win = w

    def _on_loaded(self) -> None:
        self._loaded = True
        self.ensure_native_setup()
        self._invoke_ui(lambda: configure_webview_low_memory(self._form))
        self._push_settings_data()
        if self._pending_show:
            self._pending_show = False
            self._show_now()

    def ensure_native_setup(self) -> None:
        if self._win is None:
            return
        form = self._win.native
        if form is None:
            return
        self._form = form
        if self._native_hooked:
            return
        self._native_hooked = True

        def _init_on_ui() -> None:
            form.FormClosing += self._on_form_closing
            attach_hidden_taskbar_owner(form, ico_path=self.ico_path)
            attach_frameless_resize_subclass(
                form,
                min_w=440,
                min_h=480,
                max_w_limit=960,
                allow_resize=True,
            )
            self._apply_chrome_on_ui(force=True)

        self._invoke_ui(_init_on_ui, wait=True)

    def _invoke_ui(self, fn: Callable[[], None], *, wait: bool = False) -> None:
        form = self._form or (self._win.native if self._win is not None else None)
        if form is None:
            return
        import System

        try:
            if form.InvokeRequired:
                if wait:
                    form.Invoke(System.Action(fn))
                else:
                    form.BeginInvoke(System.Action(fn))
            else:
                fn()
        except Exception:
            pass

    def _on_form_closing(self, _sender: Any, args: Any) -> None:
        import System.Windows.Forms as WinForms

        if not self._allow_close and args.CloseReason == WinForms.CloseReason.UserClosing:
            args.Cancel = True
            self._visible = False
            try:
                self._form.Hide()
            except Exception:
                pass
            self._schedule_suspend()

    def _cancel_suspend_timer(self) -> None:
        with self._suspend_lock:
            if self._suspend_timer is not None:
                self._suspend_timer.cancel()
                self._suspend_timer = None

    def _schedule_suspend(self, delay_seconds: float = 1.0) -> None:
        with self._suspend_lock:
            if self._suspend_timer is not None:
                self._suspend_timer.cancel()
            timer = threading.Timer(delay_seconds, self._perform_suspend_if_hidden)
            timer.daemon = True
            self._suspend_timer = timer
            timer.start()

    def _perform_suspend_if_hidden(self) -> None:
        if self._visible or self._allow_close:
            return
        self._invoke_ui(lambda: suspend_webview(self._form))
        trim_process_working_set()

    def _apply_chrome_on_ui(self, *, force: bool = False) -> None:
        if self._form is None:
            return
        pal = get_palette(self.store.config.theme_mode)
        if not force and pal.name == self._applied_theme_name:
            return
        self._applied_theme_name = pal.name
        set_form_backgrounds(self._form, pal.bg_card)
        hwnd = get_form_hwnd(self._form)
        apply_dwm_chrome(hwnd, is_dark=pal.is_dark, border_color=pal.dwm_border_color)

    def apply_theme(self, *, force: bool = False) -> None:
        pal = get_palette(self.store.config.theme_mode)
        if not force and pal.name == self._applied_theme_name:
            return
        self._invoke_ui(lambda: self._apply_chrome_on_ui(force=True))
        if self._loaded:
            self._eval_js_async(
                f"window.__SETTINGS__ && window.__SETTINGS__.applyTheme({json.dumps(pal.name)})"
            )

    def _eval_js_async(self, script: str) -> None:
        if not self._loaded:
            return
        threading.Thread(target=self._safe_eval_js, args=(script,), daemon=True).start()

    def _safe_eval_js(self, script: str) -> None:
        try:
            self._win.evaluate_js(script)
        except Exception:
            pass

    def build_settings_payload(self) -> dict[str, Any]:
        cfg = self.store.config
        auth = self.store.auth
        state = self.store.state
        try:
            autostart = is_autostart_enabled()
        except Exception:
            autostart = bool(cfg.autostart)

        if auth.auth_state == "ok":
            if auth.source == "cas_auto_login" or self.store.has_cas_credentials():
                sync_txt = "已启用统一认证自动登录，支持后台静默永续"
            else:
                sync_txt = "已连接 Firefox 登录态，支持后台自动同步"
        elif auth.auth_state == "expired":
            sync_txt = "统一认证已过期，请重新登录或在上方配置自动续期"
        else:
            sync_txt = "尚未同步过云邮，可配置上方自动续期或打开 Firefox 登录"
        if state.last_refresh_at:
            sync_txt += f"（上次更新：{state.last_refresh_at[11:16]}）"

        return {
            "theme_mode": cfg.theme_mode or "system",
            "resolvedTheme": resolve_theme_name(cfg.theme_mode),
            "systemIsDark": not is_windows_light_theme(),
            "board_opacity": float(cfg.board_opacity or 0.98),
            "autostart": bool(autostart),
            "board_visible_on_start": bool(cfg.board_visible_on_start),
            "board_topmost": bool(cfg.board_topmost),
            "hotkey_enabled": bool(cfg.hotkey_enabled),
            "close_action": str(getattr(cfg, "close_action", "ask") or "ask"),
            "check_updates": bool(getattr(cfg, "check_updates", True)),
            "app_version": APP_VERSION,
            "github_url": GITHUB_REPO_URL,
            "notify_new_homework": bool(cfg.notify_new_homework),
            "reminder_spec": format_reminder_spec(cfg.reminder_minutes),
            "notify_auth_expired": bool(cfg.notify_auth_expired),
            "disable_system_proxy": bool(cfg.disable_system_proxy),
            "refresh_interval_minutes": int(max(1, int(cfg.refresh_interval_minutes or 30))),
            "syncStatusText": sync_txt,
            "cas_auto_login": bool(self.store.has_cas_credentials()),
            "cas_username": auth.cas_username or "",
            "cas_has_password": bool(auth.cas_password_enc),
            "unipus_auto_login": bool(self.store.has_unipus_credentials()),
            "unipus_username": auth.unipus_username or "",
            "unipus_has_password": bool(auth.unipus_password_enc),
            "unipus_auth_state": auth.unipus_auth_state or "unconfigured",
            "unipus_last_error": auth.unipus_last_error or "",
        }

    def _push_settings_data(self) -> None:
        if not self._loaded:
            return
        payload = self.build_settings_payload()
        self._eval_js_async(
            f"window.__SETTINGS__ && window.__SETTINGS__.loadData({json.dumps(payload)})"
        )

    def _preview_theme(self, mode: str) -> None:
        if mode not in ("system", "light", "dark"):
            mode = "system"
        self.store.config.theme_mode = mode
        self.apply_theme(force=True)
        self.on_theme_preview()

    def _cancel_and_hide(self, orig_theme: str, orig_opacity: float) -> None:
        self.store.config.theme_mode = orig_theme
        self.apply_theme(force=True)
        self.on_theme_preview()
        self.on_opacity_preview(orig_opacity)
        self.hide()

    def _save_from_js(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            minutes = parse_reminder_spec(str(payload.get("reminder_spec", "")))
        except ValueError as exc:
            return {"ok": False, "error": f"提醒时间节点格式有误：{exc}"}

        try:
            raw_poll = str(payload.get("refresh_interval_minutes", "")).strip()
            if not raw_poll:
                raise ValueError("刷新间隔不能为空")
            poll_min = int(float(raw_poll))
        except ValueError:
            return {"ok": False, "error": "后台自动刷新间隔必须是 1 到 1440 之间的整数（分钟）"}
        if poll_min < 1 or poll_min > 1440:
            return {"ok": False, "error": "后台自动刷新间隔范围为 1 到 1440 分钟"}

        theme_mode = str(payload.get("theme_mode", "system"))
        if theme_mode not in ("system", "light", "dark"):
            theme_mode = "system"

        close_action = str(payload.get("close_action", "ask") or "ask").strip().lower()
        if close_action not in ("ask", "tray", "exit"):
            close_action = "ask"

        opacity = round(max(0.4, min(1.0, float(payload.get("board_opacity", 0.98)))), 2)
        autostart = bool(payload.get("autostart", False))

        cfg = self.store.config
        cfg.theme_mode = theme_mode
        cfg.board_opacity = opacity
        cfg.autostart = autostart
        cfg.board_visible_on_start = bool(payload.get("board_visible_on_start", True))
        cfg.board_topmost = bool(payload.get("board_topmost", False))
        cfg.hotkey_enabled = bool(payload.get("hotkey_enabled", True))
        cfg.close_action = close_action
        cfg.check_updates = bool(payload.get("check_updates", True))
        cfg.update_prompt_asked = True
        cfg.notify_new_homework = bool(payload.get("notify_new_homework", True))
        cfg.reminder_minutes = minutes
        cfg.notify_auth_expired = bool(payload.get("notify_auth_expired", True))
        cfg.disable_system_proxy = bool(payload.get("disable_system_proxy", False))
        cfg.refresh_interval_minutes = poll_min
        self.store.save_config()

        try:
            set_autostart(autostart, self.project_dir)
        except Exception as exc:
            return {"ok": False, "error": f"设置开机自启失败：{exc}"}

        self.on_saved()
        self.hide()
        return {"ok": True}

    def _cas_login_from_js(self, username: str, password: str) -> dict[str, Any]:
        if self.on_cas_login is None:
            return {"ok": False, "error": "当前版本未启用统一认证登录服务"}
        ok, message = self.on_cas_login(username, password)
        payload = self.build_settings_payload()
        return {
            "ok": bool(ok),
            "message": message,
            "data": payload,
        }

    def _cas_clear_from_js(self) -> dict[str, Any]:
        self.store.clear_cas_credentials()
        if self.on_cas_clear is not None:
            self.on_cas_clear()
        payload = self.build_settings_payload()
        return {
            "ok": True,
            "message": "已清除本地保存的统一认证账密",
            "data": payload,
        }

    def _unipus_login_from_js(self, username: str, password: str) -> dict[str, Any]:
        if self.on_unipus_login is None:
            return {"ok": False, "error": "当前版本未启用 U校园登录服务"}
        ok, message = self.on_unipus_login(username, password)
        payload = self.build_settings_payload()
        return {
            "ok": bool(ok),
            "message": message,
            "data": payload,
        }

    def _unipus_clear_from_js(self) -> dict[str, Any]:
        if self.on_unipus_clear is not None:
            self.on_unipus_clear()
        else:
            self.store.clear_unipus_credentials()
        payload = self.build_settings_payload()
        return {
            "ok": True,
            "message": "已清除 U校园账密并移除 U校园待办",
            "data": payload,
        }

    def show(self) -> None:
        if self._win is None:
            self._pending_show = True
            # Must create child pywebview window from a non-MainThread worker
            if threading.current_thread().name == "MainThread":
                threading.Thread(target=self._create_and_show, daemon=True).start()
            else:
                self._create_and_show()
            return
        self._show_now()

    def _create_and_show(self) -> None:
        self._ensure_window_created()
        for _ in range(100):
            if self._win is not None and self._win.native is not None:
                break
            import time
            time.sleep(0.05)
        self.ensure_native_setup()
        self._show_now()

    def _show_now(self) -> None:
        self._cancel_suspend_timer()
        self._visible = True
        self.ensure_native_setup()

        def _show_ui() -> None:
            if self._form is None:
                return
            resume_webview(self._form)
            configure_webview_low_memory(self._form)
            hwnd = get_form_hwnd(self._form)
            cfg = self.store.config
            anchor_x = int(cfg.board_x + 120) if cfg.board_x is not None else get_cursor_pos()[0]
            anchor_y = int(cfg.board_y + 120) if cfg.board_y is not None else get_cursor_pos()[1]
            mon_l, mon_t, mon_r, mon_b = get_monitor_work_rect(anchor_x, anchor_y)
            scale = max(1.0, get_window_dpi_scale(hwnd))
            phys_w = min(int(round(self.WIDTH * scale)), max(480, (mon_r - mon_l) - 40))
            phys_h = min(int(round(self.HEIGHT * scale)), max(500, (mon_b - mon_t) - 40))
            cx = mon_l + max(0, (mon_r - mon_l - phys_w) // 2)
            cy = mon_t + max(0, (mon_b - mon_t - phys_h) // 2)
            cx, cy, phys_w, phys_h = clamp_bounds_to_monitors(cx, cy, phys_w, phys_h)

            set_window_bounds(self._form, cx, cy, phys_w, phys_h)
            self._apply_chrome_on_ui(force=True)
            self._form.Show()
            enforce_no_taskbar_button(hwnd)
            force_foreground(hwnd)
            try:
                self._form.Activate()
            except Exception:
                pass

        self._invoke_ui(_show_ui)
        self._push_settings_data()

    def hide(self) -> None:
        self._pending_show = False
        self._visible = False

        def _hide_ui() -> None:
            if self._form is not None:
                try:
                    self._form.Hide()
                except Exception:
                    pass

        self._invoke_ui(_hide_ui)
        self._schedule_suspend()

    def force_close(self) -> None:
        self._allow_close = True
        self._cancel_suspend_timer()
        if self._win is not None:
            try:
                self._win.destroy()
            except Exception:
                pass
