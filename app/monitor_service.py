from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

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
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def _loop(self) -> None:
        # Initial check if we already have saved tokens
        if self.store.auth.authorization or self.store.auth.blade_auth:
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
                if self.store.auth.authorization or self.store.auth.blade_auth:
                    self.refresh_now_async()

    def refresh_now_async(self) -> None:
        threading.Thread(target=self.refresh_now, daemon=True).start()

    def refresh_now(self) -> None:
        if not self._refresh_lock.acquire(blocking=False):
            return
        try:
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
                    launch_url=self.store.auth.home_url or UCLOUD_URL,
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
                path = self.client.download_resource(resource, dest_path=dest_path)
                on_done(path, None)
            except AuthExpiredError:
                self.store.mark_auth_expired(request_renew=True)
                self.on_state_updated()
                on_done(None, "登录凭证已过期，请先刷新登录")
            except Exception as exc:
                on_done(None, str(exc))

        threading.Thread(target=_worker, daemon=True).start()
