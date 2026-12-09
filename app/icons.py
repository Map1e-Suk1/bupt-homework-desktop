from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw


def _draw_logo(size: int) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = max(1, size // 16)
    radius = max(4, size // 4)
    # Deep sky blue rounded square background
    draw.rounded_rectangle(
        [pad, pad, size - pad - 1, size - pad - 1],
        radius=radius,
        fill=(37, 99, 235, 255),
    )

    # Inner crisp checklist lines + checkmark
    s = size
    line_w = max(2, s // 14)
    # Top checkmark / badge dot
    draw.line(
        [(s * 0.27, s * 0.36), (s * 0.36, s * 0.45), (s * 0.50, s * 0.28)],
        fill=(255, 255, 255, 255),
        width=line_w,
        joint="curve",
    )
    draw.line(
        [(s * 0.56, s * 0.37), (s * 0.74, s * 0.37)],
        fill=(219, 234, 254, 255),
        width=line_w,
    )
    draw.line(
        [(s * 0.28, s * 0.57), (s * 0.74, s * 0.57)],
        fill=(255, 255, 255, 255),
        width=line_w,
    )
    draw.line(
        [(s * 0.28, s * 0.72), (s * 0.62, s * 0.72)],
        fill=(219, 234, 254, 255),
        width=line_w,
    )
    return img


def ensure_icons(base_dir: Path) -> tuple[Path, Path]:
    assets_dir = base_dir / "assets"
    png_path = assets_dir / "app_icon.png"
    ico_path = assets_dir / "app_icon.ico"
    ext_dir = base_dir / "firefox-extension"
    ext_ready = (
        not ext_dir.exists()
        or ((ext_dir / "icon48.png").exists() and (ext_dir / "icon96.png").exists())
    )
    if png_path.exists() and ico_path.exists() and ext_ready:
        return png_path, ico_path

    assets_dir.mkdir(parents=True, exist_ok=True)
    img_96 = _draw_logo(96)
    if not png_path.exists():
        img_96.save(png_path, format="PNG")
    if not ico_path.exists():
        img_96.save(
            ico_path,
            format="ICO",
            sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (96, 96)],
        )

    if ext_dir.exists():
        icon48 = ext_dir / "icon48.png"
        icon96 = ext_dir / "icon96.png"
        if not icon48.exists():
            _draw_logo(48).save(icon48, format="PNG")
        if not icon96.exists():
            img_96.save(icon96, format="PNG")

    return png_path, ico_path


def load_tray_image(base_dir: Path, badge_alert: bool = False) -> Image.Image:
    png_path = base_dir / "assets" / "app_icon.png"
    if not png_path.exists():
        ensure_icons(base_dir)
    img = _draw_logo(64)
    if badge_alert:
        draw = ImageDraw.Draw(img)
        draw.ellipse([42, 4, 60, 22], fill=(239, 68, 68, 255), outline=(255, 255, 255, 255), width=2)
    return img
