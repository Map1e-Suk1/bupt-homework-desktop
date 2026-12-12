from __future__ import annotations

import ctypes
import winreg
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal, Tuple

from app.app_paths import get_resource_dir
from app.ucloud_client import parse_datetime

_LOADED_BUNDLED_FONT_FAMILIES: set[str] = set()


def load_bundled_fonts() -> set[str]:
    """Load bundled TTF/OTF fonts privately into the current Windows process via GDI."""
    global _LOADED_BUNDLED_FONT_FAMILIES
    if _LOADED_BUNDLED_FONT_FAMILIES:
        return set(_LOADED_BUNDLED_FONT_FAMILIES)

    fonts_dir = get_resource_dir() / "assets" / "fonts"
    if not fonts_dir.is_dir():
        return set()

    fr_private = 0x10
    loaded_families: set[str] = set()
    for path in sorted(fonts_dir.iterdir()):
        if path.suffix.lower() not in {".ttf", ".otf", ".ttc"}:
            continue
        try:
            count = int(ctypes.windll.gdi32.AddFontResourceExW(str(path), fr_private, 0))
            if count > 0:
                stem = path.stem.lower()
                if "harmonyos_sans_sc" in stem:
                    loaded_families.add("harmonyos sans sc")
                elif "pingfang" in stem:
                    loaded_families.add("pingfang sc")
                else:
                    loaded_families.add(stem.replace("_", " "))
        except Exception:
            continue

    _LOADED_BUNDLED_FONT_FAMILIES = loaded_families
    return set(loaded_families)


def pick_ui_font() -> str:
    """Pick HarmonyOS Sans SC / PingFang SC or the best available CJK sans-serif font."""
    bundled = load_bundled_fonts()
    preferred = (
        "HarmonyOS Sans SC",
        "PingFang SC",
        "MiSans",
        "Noto Sans SC",
        "DengXian",
        "Microsoft YaHei UI",
    )
    installed_entries: list[str] = list(bundled)
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts") as key:
                idx = 0
                while True:
                    try:
                        name, _, _ = winreg.EnumValue(key, idx)
                        installed_entries.append(str(name).lower())
                        idx += 1
                    except OSError:
                        break
        except OSError:
            pass
    if not installed_entries:
        return "Microsoft YaHei UI"
    joined = "\n".join(installed_entries)
    for fam in preferred:
        if fam.lower() in joined:
            return fam
    return "Microsoft YaHei UI"


FONT_FAMILY = pick_ui_font()

ThemeName = Literal["light", "dark"]
ThemePreference = Literal["system", "light", "dark"]


@dataclass(frozen=True)
class ThemePalette:
    name: ThemeName
    is_dark: bool
    bg_window: str
    bg_card: str
    bg_subtle: str
    bg_hover: str
    bg_btn_neutral: str
    bg_btn_neutral_hover: str
    bg_btn_neutral_active: str
    bg_btn_ghost: str
    bg_btn_ghost_hover: str
    bg_btn_ghost_active: str
    border_color: str
    dwm_border_color: str
    card_active_border: str
    text_primary: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_active: str
    accent_soft: str
    accent_soft_hover: str
    accent_text: str
    pin_active_bg: str
    pin_active_fg: str
    pin_active_hover: str
    pin_active_border: str
    close_hover_bg: str
    close_hover_fg: str
    close_active_bg: str
    banner_err_bg: str
    banner_err_fg: str
    banner_err_btn: str
    banner_err_btn_hover: str
    banner_warn_bg: str
    banner_warn_fg: str
    status_ok_bg: str
    status_ok_fg: str
    status_err_bg: str
    status_err_fg: str
    status_warn_bg: str
    status_warn_fg: str
    input_bg: str
    input_border: str
    switch_off_bg: str
    switch_on_bg: str
    switch_knob: str
    grip_color: str
    tray_bg: str
    tray_border: str
    tray_hover: str
    tray_active: str
    tray_text: str


LIGHT_PALETTE = ThemePalette(
    name="light",
    is_dark=False,
    bg_window="#F1F5F9",
    bg_card="#FFFFFF",
    bg_subtle="#F8FAFC",
    bg_hover="#F1F5F9",
    bg_btn_neutral="#E2E8F0",
    bg_btn_neutral_hover="#CBD5E1",
    bg_btn_neutral_active="#94A3B8",
    bg_btn_ghost="#F1F5F9",
    bg_btn_ghost_hover="#E2E8F0",
    bg_btn_ghost_active="#CBD5E1",
    border_color="#E2E8F0",
    dwm_border_color="#CBD5E1",
    card_active_border="#93C5FD",
    text_primary="#0F172A",
    text_secondary="#475569",
    text_muted="#64748B",
    accent="#2563EB",
    accent_hover="#1D4ED8",
    accent_active="#1E40AF",
    accent_soft="#EFF6FF",
    accent_soft_hover="#DBEAFE",
    accent_text="#2563EB",
    pin_active_bg="#DBEAFE",
    pin_active_fg="#1D4ED8",
    pin_active_hover="#BFDBFE",
    pin_active_border="#93C5FD",
    close_hover_bg="#FEE2E2",
    close_hover_fg="#DC2626",
    close_active_bg="#FECACA",
    banner_err_bg="#FEF2F2",
    banner_err_fg="#B91C1C",
    banner_err_btn="#DC2626",
    banner_err_btn_hover="#B91C1C",
    banner_warn_bg="#FFFBEB",
    banner_warn_fg="#92400E",
    status_ok_bg="#DCFCE7",
    status_ok_fg="#166534",
    status_err_bg="#FEE2E2",
    status_err_fg="#991B1B",
    status_warn_bg="#FEF3C7",
    status_warn_fg="#92400E",
    input_bg="#F8FAFC",
    input_border="#CBD5E1",
    switch_off_bg="#CBD5E1",
    switch_on_bg="#2563EB",
    switch_knob="#FFFFFF",
    grip_color="#CBD5E1",
    tray_bg="#FFFFFF",
    tray_border="#D8E0EA",
    tray_hover="#F1F5F9",
    tray_active="#E2E8F0",
    tray_text="#0F172A",
)


DARK_PALETTE = ThemePalette(
    name="dark",
    is_dark=True,
    bg_window="#12161F",
    bg_card="#1B212D",
    bg_subtle="#232A38",
    bg_hover="#2A3242",
    bg_btn_neutral="#2A3242",
    bg_btn_neutral_hover="#364054",
    bg_btn_neutral_active="#434F66",
    bg_btn_ghost="#232A38",
    bg_btn_ghost_hover="#2E3749",
    bg_btn_ghost_active="#394459",
    border_color="#2D3648",
    dwm_border_color="#333D52",
    card_active_border="#60A5FA",
    text_primary="#F1F5F9",
    text_secondary="#CBD5E1",
    text_muted="#94A3B8",
    accent="#3B82F6",
    accent_hover="#2563EB",
    accent_active="#1D4ED8",
    accent_soft="#1D3354",
    accent_soft_hover="#25426D",
    accent_text="#93C5FD",
    pin_active_bg="#1E3A5F",
    pin_active_fg="#93C5FD",
    pin_active_hover="#264978",
    pin_active_border="#3B82F6",
    close_hover_bg="#4C1D24",
    close_hover_fg="#FCA5A5",
    close_active_bg="#6B242E",
    banner_err_bg="#3A1A21",
    banner_err_fg="#FCA5A5",
    banner_err_btn="#DC2626",
    banner_err_btn_hover="#B91C1C",
    banner_warn_bg="#3A2D15",
    banner_warn_fg="#FCD34D",
    status_ok_bg="#14432A",
    status_ok_fg="#86EFAC",
    status_err_bg="#4C1D24",
    status_err_fg="#FCA5A5",
    status_warn_bg="#453012",
    status_warn_fg="#FCD34D",
    input_bg="#151A24",
    input_border="#364156",
    switch_off_bg="#3B465B",
    switch_on_bg="#3B82F6",
    switch_knob="#FFFFFF",
    grip_color="#475569",
    tray_bg="#24262B",
    tray_border="#3B404A",
    tray_hover="#353942",
    tray_active="#434854",
    tray_text="#F3F4F6",
)

# Legacy constants preserved for simple imports
BG_WINDOW = LIGHT_PALETTE.bg_window
BG_CARD = LIGHT_PALETTE.bg_card
BG_SUBTLE = LIGHT_PALETTE.bg_subtle
BORDER_COLOR = LIGHT_PALETTE.border_color
TEXT_PRIMARY = LIGHT_PALETTE.text_primary
TEXT_SECONDARY = LIGHT_PALETTE.text_secondary
TEXT_MUTED = LIGHT_PALETTE.text_muted
ACCENT_BLUE = LIGHT_PALETTE.accent
ACCENT_BLUE_HOVER = LIGHT_PALETTE.accent_hover
ACCENT_SOFT = LIGHT_PALETTE.accent_soft


def is_windows_light_theme(*, for_system_tray: bool = False) -> bool:
    """Query Windows 10/11 Personalize registry keys; defaults to True on failure."""
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
    val_name = "SystemUsesLightTheme" if for_system_tray else "AppsUseLightTheme"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, val_name)
            return bool(int(val))
    except Exception:
        if for_system_tray:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
                    val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                    return bool(int(val))
            except Exception:
                pass
        return True


def resolve_theme_name(mode: str | None, *, for_tray: bool = False) -> ThemeName:
    norm = (mode or "system").strip().lower()
    if norm == "light":
        return "light"
    if norm == "dark":
        return "dark"
    return "light" if is_windows_light_theme(for_system_tray=for_tray) else "dark"


def get_palette(mode: str | None = "system", *, for_tray: bool = False) -> ThemePalette:
    return DARK_PALETTE if resolve_theme_name(mode, for_tray=for_tray) == "dark" else LIGHT_PALETTE


_DEADLINE_GRADIENT_LIGHT = (
    (0.00, (0xDC, 0x26, 0x26)),  # <= 0h: crimson red
    (0.25, (0xEA, 0x58, 0x0C)),  # ~1.5d: vivid orange
    (0.50, (0xCA, 0x8A, 0x04)),  # ~3.0d: readable amber-gold
    (0.75, (0x65, 0xA3, 0x0D)),  # ~4.5d: fresh yellow-green
    (1.00, (0x05, 0x96, 0x69)),  # >= 6.0d: crisp emerald green
)

_DEADLINE_GRADIENT_DARK = (
    (0.00, (0xF8, 0x71, 0x71)),  # <= 0h: soft red
    (0.25, (0xFB, 0x92, 0x3C)),  # ~1.5d: soft orange
    (0.50, (0xFA, 0xCC, 0x15)),  # ~3.0d: warm yellow
    (0.75, (0xA3, 0xE6, 0x35)),  # ~4.5d: lime green
    (1.00, (0x34, 0xD3, 0x99)),  # >= 6.0d: emerald green
)

_GRADIENT_FULL_GREEN_MINUTES = 6.0 * 24.0 * 60.0  # 6 days


def deadline_gradient_color(minutes_left: float, *, is_dark: bool = False) -> str:
    """Compute a smooth continuous red -> amber -> green hex color for 0..6 days remaining."""
    t = max(0.0, min(1.0, float(minutes_left) / _GRADIENT_FULL_GREEN_MINUTES))
    stops = _DEADLINE_GRADIENT_DARK if is_dark else _DEADLINE_GRADIENT_LIGHT
    for idx in range(len(stops) - 1):
        t0, c0 = stops[idx]
        t1, c1 = stops[idx + 1]
        if t <= t1:
            local = 0.0 if t1 <= t0 else (t - t0) / (t1 - t0)
            r = int(round(c0[0] + (c1[0] - c0[0]) * local))
            g = int(round(c0[1] + (c1[1] - c0[1]) * local))
            b = int(round(c0[2] + (c1[2] - c0[2]) * local))
            return f"#{r:02X}{g:02X}{b:02X}"
    r, g, b = stops[-1][1]
    return f"#{r:02X}{g:02X}{b:02X}"


def classify_deadline(
    deadline_iso: str,
    *,
    is_dark: bool = False,
) -> Tuple[str, str, str, str, float | None]:
    """Return (level, badge_text, fg_color, bg_color, minutes_left)."""
    if not deadline_iso:
        return (
            "none",
            "无截止时间",
            "#94A3B8" if is_dark else "#64748B",
            "transparent",
            None,
        )

    dt = parse_datetime(deadline_iso)
    if not dt:
        return (
            "none",
            "时间未知",
            "#94A3B8" if is_dark else "#64748B",
            "transparent",
            None,
        )

    now = datetime.now().astimezone()
    secs = (dt - now).total_seconds()
    mins = secs / 60.0
    fg_color = deadline_gradient_color(mins, is_dark=is_dark)

    if secs < 0:
        over_h = abs(secs) / 3600.0
        if over_h < 24:
            label = f"已逾期 {int(max(1, over_h))}h"
        else:
            label = f"已逾期 {int(over_h // 24)}天"
        return (
            "overdue",
            label,
            fg_color,
            "transparent",
            mins,
        )

    if mins < 60:
        return (
            "critical",
            f"{max(1, int(mins))} 分钟",
            fg_color,
            "transparent",
            mins,
        )
    if mins < 6 * 60:
        h = int(mins // 60)
        m = int(mins % 60)
        return (
            "critical",
            f"{h}小时{m}分",
            fg_color,
            "transparent",
            mins,
        )
    if mins < 24 * 60:
        h = int(mins // 60)
        return (
            "soon",
            f"{h} 小时",
            fg_color,
            "transparent",
            mins,
        )

    days = int(mins // (24 * 60))
    rem_h = int((mins % (24 * 60)) // 60)
    label = f"{days}天{rem_h}时" if rem_h else f"{days} 天"
    return (
        "normal",
        label,
        fg_color,
        "transparent",
        mins,
    )


def format_due_clock(deadline_iso: str) -> str:
    if not deadline_iso:
        return "未知"
    dt = parse_datetime(deadline_iso)
    if not dt:
        return "未知"
    return dt.strftime("%m-%d %H:%M")


def format_sync_clock(iso_text: str) -> str:
    if not iso_text:
        return "从未"
    dt = parse_datetime(iso_text)
    if not dt:
        return iso_text[:16]
    return dt.strftime("%m-%d %H:%M")
