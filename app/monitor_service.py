from __future__ import annotations

import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from app.cas_auth import BuptCasLoginError, login_ucloud_with_cas, refresh_ucloud_token
from app.config_store import DataStore, format_reminder_spec, now_iso
from app.ucloud_client import AuthExpiredError, UcloudClient, parse_datetime
from app.windows_integration import UCLOUD_URL, send_windows_toast


class MonitorService:
    """Background assignment refresh, deadline reminder evaluation, and auth-expiry handling."""

    def __init__(
        self,
        store: DataStore,
        icon_path: Path,
        on_state_updated: Callable[[], None],
    ) -> None:
        self.store = store
        self.client = UcloudClient(store)
        self.icon_path = icon_path
        self.on_state_updated = on_state_updated
        self._refresh_lock = threading.Lock()
        self._reauth_lock = threading.Lock()
        self._reauth_blocked_until: float = 0.0
        self._last_reauth_error: str = ""
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def has_any_auth_source(self) -> bool:
        return bool(
            self.store.auth.authorization
            or self.store.auth.blade_auth
            or self.store.has_cas_credentials()
        )

    def _try_auto_reauth(self, *, force: bool = False) -> tuple[bool, str]:
        """Attempt silent re-authentication via saved refresh_token or DPAPI CAS credentials."""
        with self._reauth_lock:
            now_mono = time.monotonic()
            if not force and now_mono < self._reauth_blocked_until:
                return False, self._last_reauth_error

            no_proxy = bool(self.store.config.disable_system_proxy)

            # 1) Fast path: try refresh_token first if present
            refresh_token, role_identity = self.store.get_refresh_session()
            if refresh_token:
                try:
                    sess = refresh_ucloud_token(
                        refresh_token,
                        role_identity,
                        disable_system_proxy=no_proxy,
                    )
                    self.store.update_oauth_session(
                        authorization=sess.authorization,
                        blade_auth=sess.access_token,
                        user_id=sess.user_id,
                        refresh_token=sess.refresh_token or refresh_token,
                        role_identity=sess.role_identity or role_identity,
                        source="cas_auto_login",
                    )
                    self._reauth_blocked_until = 0.0
                    self._last_reauth_error = ""
                    return True, ""
                except Exception:
                    pass

            # 2) Full CAS login path if user opted in and saved encrypted credentials
            if not self.store.has_cas_credentials():
                return False, ""

            try:
                username, password = self.store.get_cas_credentials()
                sess = login_ucloud_with_cas(
                    username,
                    password,
                    disable_system_proxy=no_proxy,
                )
                self.store.update_oauth_session(
                    authorization=sess.authorization,
                    blade_auth=sess.access_token,
                    user_id=sess.user_id,
                    refresh_token=sess.refresh_token,
                    role_identity=sess.role_identity,
                    source="cas_auto_login",
                )
                self._reauth_blocked_until = 0.0
                self._last_reauth_error = ""
                return True, ""
            except BuptCasLoginError as exc:
                cooldown = 1800.0 if exc.invalid_credentials else (600.0 if exc.needs_captcha else 120.0)
                self._reauth_blocked_until = time.monotonic() + cooldown
                self._last_reauth_error = str(exc)
                return False, str(exc)
            except Exception as exc:
                self._reauth_blocked_until = time.monotonic() + 120.0
                self._last_reauth_error = f"统一认证自动登录失败：{exc}"
                return False, self._last_reauth_error

    def login_with_cas_now(
        self,
        username: str,
        password: str,
        *,
        save_credentials: bool = True,
    ) -> tuple[bool, str]:
        """Interactive login triggered from Settings; saves DPAPI credentials on success."""
        user = (username or "").strip()
        pwd = password or ""
        if not pwd and self.store.has_cas_credentials():
            saved_user, saved_pwd = self.store.get_cas_credentials()
            if not user:
                user = saved_user
            if user == saved_user:
                pwd = saved_pwd

        if not user or not pwd:
            return False, "请输入完整的学号和统一认证密码"

        try:
            sess = login_ucloud_with_cas(
                user,
                pwd,
                disable_system_proxy=bool(self.store.config.disable_system_proxy),
            )
            if save_credentials:
                self.store.set_cas_credentials(user, pwd, enabled=True)
            self.store.update_oauth_session(
                authorization=sess.authorization,
                blade_auth=sess.access_token,
                user_id=sess.user_id,
                refresh_token=sess.refresh_token,
                role_identity=sess.role_identity,
                source="cas_auto_login",
            )
            with self._reauth_lock:
                self._reauth_blocked_until = 0.0
                self._last_reauth_error = ""
            self.on_state_updated()
            self.refresh_now_async()
            return True, "统一认证登录成功，已启用本地加密自动续期"
        except Exception as exc:
            return False, str(exc)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def _loop(self) -> None:
        # Initial check if we already have saved tokens or CAS auto-login credentials
        if self.has_any_auth_source():
            self.refresh_now_async()
        else:
            # Let local countdown & reminders still tick every 60s
            self.evaluate_reminders()

        ticks = 0
        while not self._stop_event.wait(60.0):
            ticks += 1
            self.evaluate_reminders()
            self.on_state_updated()
            interval = max(1, int(self.store.config.refresh_interval_minutes or 30))
            if ticks >= interval:
                ticks = 0
                if self.has_any_auth_source():
                    self.refresh_now_async()

    def refresh_now_async(self) -> None:
        threading.Thread(target=self.refresh_now, daemon=True).start()

    def refresh_now(self) -> None:
        if not self._refresh_lock.acquire(blocking=False):
            return
        try:
            try:
                assignments = self.client.fetch_undone_assignments()
            except AuthExpiredError as first_exc:
                reauthed, reauth_err = self._try_auto_reauth()
                if not reauthed:
                    if reauth_err:
                        raise AuthExpiredError(reauth_err) from first_exc
                    raise
                assignments = self.client.fetch_undone_assignments()

            self.store.state.assignments = assignments
            self.store.state.last_refresh_at = now_iso()
            self.store.state.last_error = ""

            # Check for newly appeared assignments
            self._handle_new_assignments(assignments)
            self.store.save_state()

            if self.store.auth.auth_state != "ok":
                self.store.auth.auth_state = "ok"
                self.store.auth.auth_expired_notified = False
                self.store.auth.need_renew = False
                self.store.save_auth()

            self.evaluate_reminders()
        except AuthExpiredError as exc:
            self.store.state.last_error = str(exc)
            self.store.save_state()
            self.store.mark_auth_expired(request_renew=True)
        except Exception as exc:
            self.store.state.last_error = f"刷新失败：{exc}"
            self.store.save_state()
        finally:
            self._refresh_lock.release()
            self.on_state_updated()

    def _handle_new_assignments(self, assignments: list[dict[str, Any]]) -> None:
        known = set(self.store.state.known_ids)
        first_bootstrap = len(known) == 0
        new_items: list[dict[str, Any]] = []

        for item in assignments:
            aid = str(item.get("id", ""))
            if aid and aid not in known:
                known.add(aid)
                new_items.append(item)

        self.store.state.known_ids = sorted(known)
        if first_bootstrap or not self.store.config.notify_new_homework or not new_items:
            return

        if len(new_items) == 1:
            one = new_items[0]
            due = one.get("deadline", "")
            due_str = parse_datetime(due).strftime("%m-%d %H:%M") if due and parse_datetime(due) else "未知"
            send_windows_toast(
                f"新作业：{one.get('course', '')}",
                f"{one.get('title', '')}\n截止时间：{due_str}",
                icon_path=self.icon_path,
                launch_url=self.store.auth.home_url or UCLOUD_URL,
                action_label="打开云邮",
            )
        else:
            titles = "、".join(str(x.get("title", "")) for x in new_items[:3])
            send_windows_toast(
                f"发现 {len(new_items)} 项新作业",
                titles + (" 等" if len(new_items) > 3 else ""),
                icon_path=self.icon_path,
                launch_url=self.store.auth.home_url or UCLOUD_URL,
                action_label="打开云邮",
            )

    def evaluate_reminders(self) -> None:
        thresholds = sorted(set(self.store.config.reminder_minutes or []), reverse=True)
        if not thresholds:
            return

        now = datetime.now().astimezone()
        changed = False

        for item in self.store.state.assignments:
            aid = str(item.get("id", ""))
            dl_str = str(item.get("deadline", ""))
            if not aid or not dl_str:
                continue
            dl = parse_datetime(dl_str)
            if not dl:
                continue

            mins_left = (dl - now).total_seconds() / 60.0
            if mins_left <= 0:
                continue

            already = set(self.store.state.notified_thresholds.get(aid, []))
            crossed = [t for t in thresholds if mins_left <= t and t not in already]
            if not crossed:
                continue

            # Only fire the tightest crossed threshold and mark looser ones as handled
            tightest = min(crossed)
            already.update(crossed)
            self.store.state.notified_thresholds[aid] = sorted(already, reverse=True)
            changed = True

            lead_label = format_reminder_spec([tightest])
            course = item.get("course", "")
            title = item.get("title", "")
            send_windows_toast(
                f"作业临近截止（剩余不足 {lead_label}）",
                f"[{course}] {title}\n截止：{dl.strftime('%m-%d %H:%M')}",
                icon_path=self.icon_path,
                launch_url=self.store.auth.home_url or UCLOUD_URL,
                action_label="前往云邮提交",
            )

        if changed:
            self.store.save_state()

    def handle_renew_result(self, status: str, detail: str) -> None:
        if status == "cas_login_required":
            should_notify = self.store.mark_cas_login_required()
            self.on_state_updated()
            if should_notify and self.store.config.notify_auth_expired:
                send_windows_toast(
                    "云邮统一认证已过期",
                    "请点击前往 Firefox 重新登录（支持扫码），登录后将自动恢复作业同步。",
                    icon_path=self.icon_path,
                    launch_url=UCLOUD_URL,
                    action_label="去登录云邮",
                )
        elif status == "renewed":
            self.refresh_now_async()
        else:
            self.store.state.last_error = f"自动续期未完成（{status}），请打开云邮检查"
            self.store.save_state()
            self.on_state_updated()

    def submit_assignment_async(
        self,
        aid: str,
        content: str,
        file_paths: list[Path],
        *,
        on_progress: Callable[[str], None] | None = None,
        on_done: Callable[[bool, str], None],
    ) -> None:
        def _worker() -> None:
            try:
                try:
                    self.client.submit_assignment_with_files(
                        aid,
                        content,
                        file_paths,
                        on_progress=on_progress,
                    )
                except AuthExpiredError:
                    reauthed, _ = self._try_auto_reauth()
                    if not reauthed:
                        raise
                    self.client.submit_assignment_with_files(
                        aid,
                        content,
                        file_paths,
                        on_progress=on_progress,
                    )
                self.store.state.details_cache.pop(aid, None)
                self.refresh_now()
                on_done(True, "作业提交成功")
            except AuthExpiredError:
                self.store.mark_auth_expired(request_renew=True)
                self.on_state_updated()
                on_done(False, "登录凭证已过期，请先在浏览器重新登录云邮")
            except Exception as exc:
                on_done(False, str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def fetch_detail_async(self, aid: str, callback: Callable[[dict[str, Any]], None]) -> None:
        def _worker() -> None:
            try:
                try:
                    detail = self.client.fetch_assignment_detail(aid)
                except AuthExpiredError:
                    reauthed, _ = self._try_auto_reauth()
                    if not reauthed:
                        raise
                    detail = self.client.fetch_assignment_detail(aid)
                callback(detail)
            except AuthExpiredError:
                self.store.mark_auth_expired(request_renew=True)
                self.on_state_updated()
                callback(
                    {
                        "text": "（登录凭证已过期，请先刷新登录）",
                        "images": [],
                        "image_paths": [],
                        "resources": [],
                    }
                )
            except Exception as exc:
                callback(
                    {
                        "text": f"（详情加载失败：{exc}）",
                        "images": [],
                        "image_paths": [],
                        "resources": [],
                    }
                )

        threading.Thread(target=_worker, daemon=True).start()

    def download_resource_async(
        self,
        resource: dict[str, Any],
        dest_path: Path | None,
        on_done: Callable[[Path | None, str | None], None],
    ) -> None:
        def _worker() -> None:
            try:
                try:
                    path = self.client.download_resource(resource, dest_path=dest_path)
                except AuthExpiredError:
                    reauthed, _ = self._try_auto_reauth()
                    if not reauthed:
                        raise
                    path = self.client.download_resource(resource, dest_path=dest_path)
                on_done(path, None)
            except AuthExpiredError:
                self.store.mark_auth_expired(request_renew=True)
                self.on_state_updated()
                on_done(None, "登录凭证已过期，请先刷新登录")
            except Exception as exc:
                on_done(None, str(exc))

        threading.Thread(target=_worker, daemon=True).start()
