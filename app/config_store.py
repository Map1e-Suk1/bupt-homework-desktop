from __future__ import annotations

import base64
import json
import re
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from app.cas_auth import dpapi_decrypt, dpapi_encrypt


DEFAULT_REMINDER_MINUTES = [48 * 60, 24 * 60, 6 * 60, 60]


def now_iso() -> str:
    return datetime.now().astimezone().isoformat()


def infer_user_id_from_jwt(token: str) -> str:
    raw = (token or "").strip()
    if raw.lower().startswith("bearer "):
        raw = raw[7:].strip()
    try:
        parts = raw.split(".")
        if len(parts) < 2:
            return ""
        payload = parts[1]
        padding = "=" * ((4 - len(payload) % 4) % 4)
        decoded = base64.urlsafe_b64decode(payload + padding).decode("utf-8")
        obj = json.loads(decoded)
        for key in ("user_id", "userId", "sub"):
            val = obj.get(key)
            if val is not None and str(val).strip():
                return str(val).strip()
    except Exception:
        pass
    return ""


def parse_reminder_spec(text: str) -> list[int]:
    """Parse comma-separated durations like '48h, 24h, 6h, 30m, 2d' into sorted descending minutes."""
    if not text or not text.strip():
        return []
    minutes_set: set[int] = set()
    tokens = re.split(r"[,，;\s]+", text.strip())
    for tok in tokens:
        if not tok:
            continue
        m = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*(d|h|m|天|小时|时|分钟|分)?", tok.lower())
        if not m:
            raise ValueError(f"无法识别的时间格式：{tok!r}（示例：48h, 24h, 6h, 30m）")
        num = float(m.group(1))
        unit = m.group(2) or "h"
        if unit in ("d", "天"):
            mins = int(round(num * 24 * 60))
        elif unit in ("h", "小时", "时"):
            mins = int(round(num * 60))
        else:
            mins = int(round(num))
        if mins <= 0:
            raise ValueError(f"提前提醒时间必须大于 0：{tok!r}")
        minutes_set.add(mins)
    return sorted(minutes_set, reverse=True)


def format_reminder_spec(minutes_list: list[int]) -> str:
    parts: list[str] = []
    for mins in sorted(set(minutes_list), reverse=True):
        if mins % (24 * 60) == 0 and mins >= 48 * 60:
            parts.append(f"{mins // (24 * 60)}d")
        elif mins % 60 == 0:
            parts.append(f"{mins // 60}h")
        elif mins >= 60:
            parts.append(f"{mins / 60:.1f}h".rstrip("0").rstrip("."))
        else:
            parts.append(f"{mins}m")
    return ", ".join(parts)


@dataclass
class AppConfig:
    port: int = 28765
    refresh_interval_minutes: int = 30
    reminder_minutes: list[int] = field(default_factory=lambda: list(DEFAULT_REMINDER_MINUTES))
    notify_new_homework: bool = True
    notify_auth_expired: bool = True
    theme_mode: str = "system"  # system | light | dark
    board_visible_on_start: bool = True
    board_topmost: bool = False
    board_opacity: float = 0.98
    board_x: int | None = None
    board_y: int | None = None
    board_width: int = 424
    board_height: int = 560
    autostart: bool = False
    disable_system_proxy: bool = False
    hotkey_enabled: bool = True
    close_action: str = "ask"  # ask | tray | exit
    check_updates: bool = True
    update_prompt_asked: bool = False


@dataclass
class AuthData:
    authorization: str = ""
    blade_auth: str = ""
    user_id: str = ""
    home_url: str = "https://ucloud.bupt.edu.cn/"
    last_sync_at: str = ""
    source: str = ""
    auth_state: str = "unconfigured"  # unconfigured | ok | expired
    auth_expired_notified: bool = False
    need_renew: bool = False
    force_renew: bool = False
    cas_username: str = ""
    cas_password_enc: str = ""
    refresh_token_enc: str = ""
    role_identity: str = ""
    cas_auto_login: bool = False
    unipus_username: str = ""
    unipus_password_enc: str = ""
    unipus_jwt_enc: str = ""
    unipus_open_id: str = ""
    unipus_school_id: str = ""
    unipus_auto_login: bool = False
    unipus_auth_state: str = "unconfigured"  # unconfigured | ok | expired
    unipus_last_sync_at: str = ""
    unipus_last_error: str = ""


@dataclass
class AppState:
    assignments: list[dict[str, Any]] = field(default_factory=list)
    custom_todos: list[dict[str, Any]] = field(default_factory=list)
    known_ids: list[str] = field(default_factory=list)
    notified_thresholds: dict[str, list[int]] = field(default_factory=dict)
    details_cache: dict[str, Any] = field(default_factory=dict)
    last_refresh_at: str = ""
    last_error: str = ""
    last_notified_version: str = ""
    latest_version_info: dict[str, Any] = field(default_factory=dict)


class DataStore:
    """Thread-safe JSON persistence for config, auth headers, and assignment state."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir
        self.data_dir = base_dir / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.data_dir / "config.json"
        self.auth_path = self.data_dir / "auth.json"
        self.state_path = self.data_dir / "state.json"
        self.course_map_path = self.data_dir / "course_map.json"
        self._lock = threading.RLock()

        self.config = self._load_dataclass(self.config_path, AppConfig)
        self.auth = self._load_dataclass(self.auth_path, AuthData)
        self.state = self._load_dataclass(self.state_path, AppState)

    @staticmethod
    def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    def _load_dataclass(self, path: Path, cls: type[Any]) -> Any:
        if not path.exists():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return cls()
            valid = {k: v for k, v in raw.items() if k in cls.__dataclass_fields__}
            return cls(**valid)
        except Exception:
            return cls()

    def save_config(self) -> None:
        with self._lock:
            self._atomic_write(self.config_path, asdict(self.config))

    def save_auth(self) -> None:
        with self._lock:
            self._atomic_write(self.auth_path, asdict(self.auth))

    def save_state(self) -> None:
        with self._lock:
            self._atomic_write(self.state_path, asdict(self.state))

    def update_tokens(
        self,
        *,
        authorization: str,
        blade_auth: str,
        home_url: str = "",
        source: str = "",
    ) -> bool:
        """Persist synced tokens. Return True if a homework refresh is warranted."""
        with self._lock:
            new_auth = authorization.strip() if authorization else self.auth.authorization
            new_blade = blade_auth.strip() if blade_auth else self.auth.blade_auth
            tokens_changed = (
                new_auth != self.auth.authorization
                or new_blade != self.auth.blade_auth
                or self.auth.auth_state != "ok"
                or not self.state.last_refresh_at
            )
            self.auth.authorization = new_auth
            self.auth.blade_auth = new_blade
            inferred = infer_user_id_from_jwt(self.auth.blade_auth) or infer_user_id_from_jwt(
                self.auth.authorization
            )
            if inferred:
                self.auth.user_id = inferred
            if home_url and "roleId=" in home_url:
                self.auth.home_url = home_url.strip()
            self.auth.last_sync_at = now_iso()
            if source:
                self.auth.source = source
            if self.auth.authorization or self.auth.blade_auth:
                self.auth.auth_state = "ok"
            self.auth.auth_expired_notified = False
            self.auth.need_renew = False
            self.auth.force_renew = False
            self.save_auth()
            return tokens_changed

    def mark_auth_expired(self, *, request_renew: bool = True) -> bool:
        """Mark auth expired. Returns True if caller should dispatch a 1-time notification."""
        with self._lock:
            self.auth.auth_state = "expired"
            if request_renew:
                self.auth.need_renew = True
            self.save_auth()
            return False

    def mark_cas_login_required(self) -> bool:
        """Called when silent renewal failed at CAS login. Returns True if not yet notified."""
        with self._lock:
            self.auth.auth_state = "expired"
            self.auth.need_renew = False
            self.auth.force_renew = False
            should_notify = not self.auth.auth_expired_notified
            if should_notify:
                self.auth.auth_expired_notified = True
            self.save_auth()
            return should_notify

    def has_cas_credentials(self) -> bool:
        with self._lock:
            return bool(
                self.auth.cas_auto_login
                and self.auth.cas_username.strip()
                and self.auth.cas_password_enc.strip()
            )

    def set_cas_credentials(self, username: str, password: str, *, enabled: bool = True) -> None:
        """Encrypt and save BUPT CAS credentials using Windows DPAPI."""
        user = (username or "").strip()
        if not user:
            raise ValueError("学号不能为空")
        with self._lock:
            self.auth.cas_username = user
            if password:
                self.auth.cas_password_enc = dpapi_encrypt(password)
            elif not self.auth.cas_password_enc:
                raise ValueError("密码不能为空")
            self.auth.cas_auto_login = bool(enabled)
            self.save_auth()

    def get_cas_credentials(self) -> tuple[str, str]:
        """Return (username, plaintext_password) decrypted via Windows DPAPI."""
        with self._lock:
            if not self.has_cas_credentials():
                return "", ""
            user = self.auth.cas_username.strip()
            enc = self.auth.cas_password_enc.strip()
        return user, dpapi_decrypt(enc)

    def clear_cas_credentials(self) -> None:
        with self._lock:
            self.auth.cas_username = ""
            self.auth.cas_password_enc = ""
            self.auth.refresh_token_enc = ""
            self.auth.role_identity = ""
            self.auth.cas_auto_login = False
            self.save_auth()

    def get_refresh_session(self) -> tuple[str, str]:
        with self._lock:
            enc = self.auth.refresh_token_enc.strip()
            role_id = self.auth.role_identity.strip()
        if not enc:
            return "", role_id
        try:
            return dpapi_decrypt(enc), role_id
        except Exception:
            return "", role_id

    def update_oauth_session(
        self,
        *,
        authorization: str,
        blade_auth: str,
        user_id: str = "",
        refresh_token: str = "",
        role_identity: str = "",
        source: str = "cas_auto_login",
    ) -> bool:
        """Persist OAuth session obtained from BUPT CAS or refresh_token."""
        with self._lock:
            new_auth = authorization.strip() if authorization else self.auth.authorization
            new_blade = blade_auth.strip() if blade_auth else self.auth.blade_auth
            tokens_changed = (
                new_auth != self.auth.authorization
                or new_blade != self.auth.blade_auth
                or self.auth.auth_state != "ok"
                or not self.state.last_refresh_at
            )
            self.auth.authorization = new_auth
            self.auth.blade_auth = new_blade
            resolved_uid = (
                (user_id or "").strip()
                or infer_user_id_from_jwt(self.auth.blade_auth)
                or infer_user_id_from_jwt(self.auth.authorization)
            )
            if resolved_uid:
                self.auth.user_id = resolved_uid
            if refresh_token.strip():
                try:
                    self.auth.refresh_token_enc = dpapi_encrypt(refresh_token.strip())
                except Exception:
                    pass
            if role_identity.strip():
                self.auth.role_identity = role_identity.strip()
            self.auth.last_sync_at = now_iso()
            if source:
                self.auth.source = source
            if self.auth.authorization or self.auth.blade_auth:
                self.auth.auth_state = "ok"
            self.auth.auth_expired_notified = False
            self.auth.need_renew = False
            self.auth.force_renew = False
            self.save_auth()
            return tokens_changed

    def has_unipus_credentials(self) -> bool:
        with self._lock:
            return bool(
                self.auth.unipus_auto_login
                and self.auth.unipus_username.strip()
                and self.auth.unipus_password_enc.strip()
            )

    def has_unipus_configured(self) -> bool:
        with self._lock:
            return bool(
                self.has_unipus_credentials()
                or self.auth.unipus_jwt_enc.strip()
            )

    def set_unipus_credentials(self, username: str, password: str, *, enabled: bool = True) -> None:
        """Encrypt and save U校园 (Unipus) credentials using Windows DPAPI."""
        user = (username or "").strip()
        if not user:
            raise ValueError("U校园账号不能为空")
        with self._lock:
            self.auth.unipus_username = user
            if password:
                self.auth.unipus_password_enc = dpapi_encrypt(password)
            elif not self.auth.unipus_password_enc:
                raise ValueError("U校园密码不能为空")
            self.auth.unipus_auto_login = bool(enabled)
            self.save_auth()

    def get_unipus_credentials(self) -> tuple[str, str]:
        """Return (username, plaintext_password) for U校园 decrypted via Windows DPAPI."""
        with self._lock:
            if not self.has_unipus_credentials():
                return "", ""
            user = self.auth.unipus_username.strip()
            enc = self.auth.unipus_password_enc.strip()
        return user, dpapi_decrypt(enc)

    def clear_unipus_credentials(self) -> None:
        with self._lock:
            self.auth.unipus_username = ""
            self.auth.unipus_password_enc = ""
            self.auth.unipus_jwt_enc = ""
            self.auth.unipus_open_id = ""
            self.auth.unipus_school_id = ""
            self.auth.unipus_auto_login = False
            self.auth.unipus_auth_state = "unconfigured"
            self.auth.unipus_last_sync_at = ""
            self.auth.unipus_last_error = ""
            self.save_auth()

    def get_unipus_session(self) -> tuple[str, str, str]:
        """Return (jwt, open_id, school_id) for U校园 API requests."""
        with self._lock:
            enc = self.auth.unipus_jwt_enc.strip()
            open_id = self.auth.unipus_open_id.strip()
            school_id = self.auth.unipus_school_id.strip()
        if not enc:
            return "", open_id, school_id
        try:
            return dpapi_decrypt(enc), open_id, school_id
        except Exception:
            return "", open_id, school_id

    def update_unipus_session(
        self,
        *,
        jwt: str,
        open_id: str = "",
        school_id: str = "",
    ) -> None:
        """Persist encrypted U校园 JWT and openId/schoolId."""
        with self._lock:
            if jwt.strip():
                self.auth.unipus_jwt_enc = dpapi_encrypt(jwt.strip())
            if open_id.strip():
                self.auth.unipus_open_id = open_id.strip()
            if school_id.strip():
                self.auth.unipus_school_id = school_id.strip()
            self.auth.unipus_auth_state = "ok"
            self.auth.unipus_last_sync_at = now_iso()
            self.auth.unipus_last_error = ""
            self.save_auth()

    def mark_unipus_expired(self, error: str = "") -> None:
        with self._lock:
            self.auth.unipus_auth_state = "expired"
            if error:
                self.auth.unipus_last_error = error
            self.save_auth()

    def get_custom_todos(self) -> list[dict[str, Any]]:
        with self._lock:
            out: list[dict[str, Any]] = []
            for raw in self.state.custom_todos:
                if not isinstance(raw, dict):
                    continue
                tid = str(raw.get("id") or "").strip()
                title = str(raw.get("title") or "").strip()
                if not tid or not title:
                    continue
                out.append(
                    {
                        "id": tid,
                        "course": str(raw.get("course") or "").strip() or "自定义待办",
                        "title": title,
                        "deadline": str(raw.get("deadline") or "").strip(),
                        "note": str(raw.get("note") or "").strip(),
                        "source": "custom",
                        "source_label": "自定义",
                        "can_submit": False,
                        "created_at": str(raw.get("created_at") or ""),
                    }
                )
            return out

    def add_custom_todo(
        self,
        *,
        title: str,
        course: str = "",
        deadline: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        clean_title = str(title or "").strip()
        if not clean_title:
            raise ValueError("请输入待办标题")
        clean_course = str(course or "").strip() or "自定义待办"
        item = {
            "id": f"custom:{uuid.uuid4().hex[:12]}",
            "course": clean_course,
            "title": clean_title,
            "deadline": str(deadline or "").strip(),
            "note": str(note or "").strip(),
            "source": "custom",
            "source_label": "自定义",
            "can_submit": False,
            "created_at": now_iso(),
        }
        with self._lock:
            self.state.custom_todos.append(item)
            self.save_state()
        return dict(item)

    def update_custom_todo(
        self,
        todo_id: str,
        *,
        title: str,
        course: str = "",
        deadline: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        tid = str(todo_id or "").strip()
        clean_title = str(title or "").strip()
        if not clean_title:
            raise ValueError("请输入待办标题")
        clean_course = str(course or "").strip() or "自定义待办"
        clean_deadline = str(deadline or "").strip()
        clean_note = str(note or "").strip()
        with self._lock:
            for item in self.state.custom_todos:
                if isinstance(item, dict) and str(item.get("id") or "") == tid:
                    old_deadline = str(item.get("deadline") or "")
                    item["title"] = clean_title
                    item["course"] = clean_course
                    item["deadline"] = clean_deadline
                    item["note"] = clean_note
                    if old_deadline != clean_deadline:
                        self.state.notified_thresholds.pop(tid, None)
                    self.save_state()
                    return dict(item)
        raise KeyError("未找到对应的自定义待办")

    def delete_custom_todo(self, todo_id: str) -> bool:
        tid = str(todo_id or "").strip()
        with self._lock:
            before = len(self.state.custom_todos)
            self.state.custom_todos = [
                x for x in self.state.custom_todos if not (isinstance(x, dict) and str(x.get("id") or "") == tid)
            ]
            removed = len(self.state.custom_todos) != before
            if removed:
                self.state.notified_thresholds.pop(tid, None)
                self.save_state()
            return removed
