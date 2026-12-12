from __future__ import annotations

import re
from typing import Any

import requests

APP_VERSION = "1.0.4"
GITHUB_REPO = "Map1e-Suk1/bupt-homework-desktop"
GITHUB_REPO_URL = f"https://github.com/{GITHUB_REPO}"
GITHUB_RELEASES_URL = f"https://github.com/{GITHUB_REPO}/releases"
GITHUB_LATEST_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"


def parse_version(tag: str) -> tuple[int, ...]:
    """Parse version tag like 'v1.0.4' or '1.0.4-beta' into a numeric tuple for comparison."""
    cleaned = str(tag or "").strip()
    if cleaned.lower().startswith("v"):
        cleaned = cleaned[1:]
    nums = [int(m) for m in re.findall(r"\d+", cleaned)]
    return tuple(nums) if nums else (0,)


def is_newer_version(latest_tag: str, current: str = APP_VERSION) -> bool:
    """Return True if latest_tag represents a strictly newer release than current."""
    latest_parts = parse_version(latest_tag)
    current_parts = parse_version(current)
    max_len = max(len(latest_parts), len(current_parts))
    a = latest_parts + (0,) * (max_len - len(latest_parts))
    b = current_parts + (0,) * (max_len - len(current_parts))
    return a > b


def fetch_latest_release(
    *,
    timeout: float = 8.0,
    disable_system_proxy: bool = False,
) -> dict[str, Any] | None:
    """Query GitHub Releases API for the latest published release."""
    session = requests.Session()
    if disable_system_proxy:
        session.trust_env = False
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"BUPT-Homework-Desktop/{APP_VERSION}",
    }
    try:
        resp = session.get(GITHUB_LATEST_API_URL, headers=headers, timeout=timeout)
        if resp.status_code != 200:
            return None
        data = resp.json()
        if not isinstance(data, dict):
            return None
        tag = str(data.get("tag_name") or "").strip()
        if not tag:
            return None
        html_url = str(data.get("html_url") or GITHUB_RELEASES_URL).strip()
        name = str(data.get("name") or tag).strip()
        body = str(data.get("body") or "").strip()
        return {
            "version": tag,
            "name": name,
            "url": html_url,
            "body": body,
        }
    except Exception:
        return None
    finally:
        try:
            session.close()
        except Exception:
            pass