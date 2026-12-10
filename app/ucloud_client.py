from __future__ import annotations

import hashlib
import html
import json
import mimetypes
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import requests

from app.config_store import AuthData, DataStore, infer_user_id_from_jwt

API_BASE = "https://apiucloud.bupt.edu.cn"
UNDONE_ENDPOINT = "/ykt-site/site/student/undone"
COURSE_LIST_ENDPOINT = "/ykt-site/site/list/student/history"
COURSE_WORK_ENDPOINT = "/ykt-site/work/student/list"
WORK_DETAIL_ENDPOINT = "/ykt-site/work/detail"
PORTAL_BASIC = "Basic c3dvcmQ6c3dvcmRfc2VjcmV0"
UPLOAD_ATTACHMENT_ENDPOINT = "/blade-source/resource/upload/biz"
SUBMIT_WORK_ENDPOINT = "/ykt-site/work/submit"

_TITLE_KEYS = ("activityName", "assignmentTitle", "name", "title")
_COURSE_KEYS = (
    "_courseName",
    "courseName",
    "siteName",
    "siteCourseName",
    "courseNatureName",
    "className",
    "course",
    "subjectName",
)
_DEADLINE_KEYS = (
    "deadline",
    "endTime",
    "activityEndTime",
    "activityDeadline",
    "dueDate",
    "expireTime",
)
_CONTENT_KEYS = (
    "_content",
    "content",
    "assignmentContent",
    "assignmentComment",
    "activityContent",
    "workContent",
    "homeworkContent",
    "description",
    "desc",
    "requirement",
    "requirements",
    "notice",
    "remark",
    "remarks",
    "summary",
    "body",
    "text",
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_IMG_SRC_RE = re.compile(r"<img\b[^>]*?\bsrc\s*=\s*['\"]([^'\"]+)['\"][^>]*>", re.IGNORECASE)
_WS_RE = re.compile(r"[ \t\r\f\v]+")


class AuthExpiredError(RuntimeError):
    pass


def _now_local() -> datetime:
    return datetime.now().astimezone()


def parse_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        ts = float(value)
        if ts > 1e12:
            ts /= 1000.0
        return datetime.fromtimestamp(ts, tz=timezone.utc).astimezone()
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.isdigit():
            return parse_datetime(int(text))
        iso_guess = text.replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(iso_guess)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=_now_local().tzinfo)
            return dt.astimezone()
        except ValueError:
            pass
        for fmt in (
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%Y/%m/%d %H:%M:%S",
            "%Y/%m/%d %H:%M",
            "%Y-%m-%d",
            "%Y/%m/%d",
        ):
            try:
                return datetime.strptime(text, fmt).replace(tzinfo=_now_local().tzinfo)
            except ValueError:
                continue
    return None


def _pick_str(item: dict[str, Any], *keys: str, default: str = "") -> str:
    for key in keys:
        val = item.get(key)
        if val is None:
            continue
        text = str(val).strip()
        if text:
            return text
    return default


def _normalize_content_text(value: Any) -> str:
    if value is None or isinstance(value, (dict, list)):
        return ""
    text = str(value).strip()
    if not text:
        return ""
    text = html.unescape(text)
    text = re.sub(r"(?i)<\s*br\s*/?\s*>", "\n", text)
    text = re.sub(r"(?i)</\s*p\s*>", "\n", text)
    text = _HTML_TAG_RE.sub("", text)
    lines = [_WS_RE.sub(" ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def _extract_content(payload: Any) -> str:
    if isinstance(payload, list):
        for item in payload:
            c = _extract_content(item)
            if c:
                return c
        return ""
    if not isinstance(payload, dict):
        return ""
    for key in _CONTENT_KEYS:
        c = _normalize_content_text(payload.get(key))
        if c:
            return c
    for nested in ("data", "detail", "record", "work", "activity", "homework"):
        c = _extract_content(payload.get(nested))
        if c:
            return c
    return ""


def _extract_images(payload: Any) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()

    def _scan_str(val: Any) -> None:
        if not isinstance(val, str):
            return
        for raw_url in _IMG_SRC_RE.findall(html.unescape(val)):
            u = raw_url.strip()
            if u and u not in seen:
                seen.add(u)
                urls.append(u)

    def _walk(obj: Any) -> None:
        if isinstance(obj, list):
            for x in obj:
                _walk(x)
            return
        if not isinstance(obj, dict):
            return
        for key in _CONTENT_KEYS:
            _scan_str(obj.get(key))
        for nested in ("data", "detail", "record", "work", "activity", "homework"):
            if nested in obj:
                _walk(obj.get(nested))

    _walk(payload)
    return urls


def _extract_resources(payload: Any) -> list[dict[str, str]]:
    resources: list[dict[str, str]] = []
    seen: set[str] = set()

    def _walk(obj: Any) -> None:
        if isinstance(obj, list):
            for x in obj:
                _walk(x)
            return
        if not isinstance(obj, dict):
            return
        res_list = obj.get("assignmentResource")
        if isinstance(res_list, list):
            for item in res_list:
                if not isinstance(item, dict):
                    continue
                rid = _pick_str(item, "resourceId", "id")
                url = _pick_str(item, "resourceUrl", "fileUrl", "url", "downloadUrl", "path")
                name = _pick_str(item, "resourceName", "fileName", "name", "title", default="附件")
                rtype = _pick_str(item, "resourceType", "ext")
                dedup_key = rid or url
                if dedup_key and dedup_key not in seen:
                    seen.add(dedup_key)
                    resources.append(
                        {
                            "id": rid,
                            "name": name,
                            "type": rtype,
                            "url": url,
                        }
                    )
        for nested in ("data", "detail", "record", "work", "activity", "homework"):
            if nested in obj:
                _walk(obj.get(nested))

    _walk(payload)
    return resources


def normalize_detail_entry(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return {
            "text": str(raw.get("text", "") or "").strip(),
            "images": [str(u) for u in (raw.get("images") or []) if u],
            "resources": [r for r in (raw.get("resources") or []) if isinstance(r, dict)],
        }
    if isinstance(raw, str) and raw.strip():
        return {"text": raw.strip(), "images": [], "resources": []}
    return {"text": "", "images": [], "resources": []}


class UcloudClient:
    def __init__(self, store: DataStore) -> None:
        self.store = store
        self.image_cache_dir = store.data_dir / "image_cache"
        self.image_cache_dir.mkdir(parents=True, exist_ok=True)
        self.attachment_cache_dir = store.data_dir / "attachments_cache"
        self.attachment_cache_dir.mkdir(parents=True, exist_ok=True)

    def _session(self) -> requests.Session:
        s = requests.Session()
        if self.store.config.disable_system_proxy:
            s.trust_env = False
        return s

    @staticmethod
    def _headers(auth: AuthData) -> dict[str, str]:
        headers: dict[str, str] = {}
        if auth.authorization:
            headers["authorization"] = auth.authorization
        if auth.blade_auth:
            headers["blade-auth"] = auth.blade_auth
        if not headers:
            raise AuthExpiredError("尚未同步云邮登录凭证，请在 Firefox 中访问一次云邮。")
        return headers

    @staticmethod
    def _check_auth_response(resp: requests.Response) -> dict[str, Any]:
        if resp.status_code in (401, 403):
            raise AuthExpiredError(f"鉴权失败 ({resp.status_code})")
        resp.raise_for_status()
        payload = resp.json()
        if isinstance(payload, dict) and payload.get("code") in (401, 403):
            raise AuthExpiredError(f"鉴权失败 (code={payload.get('code')})")
        return payload if isinstance(payload, dict) else {}

    @staticmethod
    def _submission_headers(auth: AuthData, *, json_body: bool = False) -> dict[str, str]:
        """Headers for attachment upload / assignment submission.

        The synced ``authorization`` is preferred; when it is absent but a
        ``blade_auth`` token exists, fall back to the portal basic credential
        used by the official Android client.
        """
        headers: dict[str, str] = {}
        authorization = (auth.authorization or "").strip()
        blade_auth = (auth.blade_auth or "").strip()
        if not authorization and blade_auth:
            authorization = PORTAL_BASIC
        if authorization:
            headers["authorization"] = authorization
        if blade_auth:
            headers["blade-auth"] = blade_auth
        if not headers:
            raise AuthExpiredError("尚未同步云邮登录凭证，请在 Firefox 中访问一次云邮。")
        headers["Tenant-Id"] = "000000"
        headers["Referer"] = "https://ucloud.bupt.edu.cn/"
        headers["Accept"] = "application/json"
        if json_body:
            headers["Content-Type"] = "application/json;charset=UTF-8"
        return headers

    def _resolve_user_id(self, auth: AuthData) -> str:
        user_id = (
            auth.user_id
            or infer_user_id_from_jwt(auth.blade_auth)
            or infer_user_id_from_jwt(auth.authorization)
        )
        user_id = str(user_id or "").strip()
        if not user_id:
            raise AuthExpiredError("无法从当前凭证解析学号/userId，请在 Firefox 中重新同步。")
        return user_id

    def _load_cached_course_map(self) -> tuple[dict[str, str], bool]:
        """Return (mapping, is_fresh)."""
        path = self.store.course_map_path
        if not path.exists():
            return {}, False
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            updated = raw.get("_updated", "")
            is_fresh = False
            if updated:
                age = (_now_local() - datetime.fromisoformat(updated)).total_seconds()
                is_fresh = age <= 86400
            mapping = {str(k): str(v) for k, v in raw.items() if not str(k).startswith("_") and v}
            return mapping, is_fresh
        except Exception:
            return {}, False

    def _save_course_map(self, mapping: dict[str, str]) -> None:
        payload = dict(mapping)
        payload["_updated"] = _now_local().isoformat()
        self.store.course_map_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def _fetch_course_works_with_retry(
        self,
        headers: dict[str, str],
        user_id: str,
        site_id: str,
        site_name: str,
    ) -> dict[str, str]:
        result: dict[str, str] = {}
        session = self._session()
        body = {
            "siteId": site_id,
            "userId": user_id,
            "keyword": "",
            "current": 1,
            "size": 200,
            "status": 0,
        }
        for attempt in range(3):
            try:
                rw = session.post(
                    f"{API_BASE}{COURSE_WORK_ENDPOINT}",
                    headers=headers,
                    json=body,
                    timeout=8,
                )
                pw = self._check_auth_response(rw)
                for work in (pw.get("data") or {}).get("records", []):
                    if isinstance(work, dict):
                        aid = str(work.get("activityId", work.get("id", ""))).strip()
                        if aid:
                            result[aid] = site_name
                return result
            except AuthExpiredError:
                raise
            except Exception:
                if attempt == 2:
                    return result
        return result

    def _scan_courses(
        self,
        headers: dict[str, str],
        user_id: str,
        courses: list[tuple[str, str]],
    ) -> dict[str, str]:
        mapping: dict[str, str] = {}
        if not courses:
            return mapping
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [
                pool.submit(self._fetch_course_works_with_retry, headers, user_id, sid, sname)
                for sid, sname in courses
            ]
            for fut in futures:
                mapping.update(fut.result())
        return mapping

    def _get_course_map(
        self,
        session: requests.Session,
        headers: dict[str, str],
        user_id: str,
        needed_ids: set[str] | None = None,
    ) -> dict[str, str]:
        cached, is_fresh = self._load_cached_course_map()
        needed = needed_ids or set()
        if is_fresh and cached and needed.issubset(cached.keys()):
            return cached

        try:
            r1 = session.get(
                f"{API_BASE}{COURSE_LIST_ENDPOINT}",
                headers=headers,
                params={"userId": user_id, "size": 50, "current": 1},
                timeout=12,
            )
            p1 = self._check_auth_response(r1)
            recs1 = (p1.get("data") or {}).get("records", [])
            term_counts: Counter[str] = Counter()
            for rec in recs1:
                if isinstance(rec, dict):
                    tid = str(rec.get("termId", "")).strip()
                    if tid and tid != "-1":
                        term_counts[tid] += 1
            term_id = term_counts.most_common(1)[0][0] if term_counts else ""

            params: dict[str, Any] = {"userId": user_id, "size": 200, "current": 1}
            if term_id:
                params["termId"] = term_id

            r2 = session.get(
                f"{API_BASE}{COURSE_LIST_ENDPOINT}",
                headers=headers,
                params=params,
                timeout=12,
            )
            p2 = self._check_auth_response(r2)
            records = (p2.get("data") or {}).get("records", [])

            courses: list[tuple[str, str]] = []
            seen_site_ids: set[str] = set()
            for rec in records:
                if not isinstance(rec, dict):
                    continue
                site_id = str(rec.get("id", rec.get("siteId", ""))).strip()
                site_name = str(rec.get("siteName", rec.get("name", ""))).strip()
                if site_id and site_name and site_id not in seen_site_ids:
                    seen_site_ids.add(site_id)
                    courses.append((site_id, site_name))

            merged = dict(cached)
            merged.update(self._scan_courses(headers, user_id, courses))

            if not needed.issubset(merged.keys()):
                extra_courses: list[tuple[str, str]] = []
                for rec in recs1:
                    if not isinstance(rec, dict):
                        continue
                    site_id = str(rec.get("id", rec.get("siteId", ""))).strip()
                    site_name = str(rec.get("siteName", rec.get("name", ""))).strip()
                    if site_id and site_name and site_id not in seen_site_ids:
                        seen_site_ids.add(site_id)
                        extra_courses.append((site_id, site_name))
                if extra_courses:
                    merged.update(self._scan_courses(headers, user_id, extra_courses))

            if merged:
                self._save_course_map(merged)
            return merged
        except AuthExpiredError:
            raise
        except Exception:
            return cached

    def fetch_undone_assignments(self) -> list[dict[str, Any]]:
        auth = self.store.auth
        headers = self._headers(auth)
        user_id = self._resolve_user_id(auth)

        session = self._session()
        resp = session.get(
            f"{API_BASE}{UNDONE_ENDPOINT}",
            headers=headers,
            params={"userId": user_id, "size": 100},
            timeout=15,
        )
        payload = self._check_auth_response(resp)
        undone = (payload.get("data") or {}).get("undoneList", [])
        if not isinstance(undone, list):
            undone = []

        needed_ids = {
            _pick_str(item, "activityId", "id", "homeworkId")
            for item in undone
            if isinstance(item, dict) and not _pick_str(item, *_COURSE_KEYS)
        }
        needed_ids.discard("")
        course_map = self._get_course_map(session, headers, user_id, needed_ids=needed_ids)

        normalized: list[dict[str, Any]] = []
        for item in undone:
            if not isinstance(item, dict):
                continue
            aid = _pick_str(item, "activityId", "id", "homeworkId")
            if not aid:
                continue
            if aid in course_map and not item.get("_courseName"):
                item["_courseName"] = course_map[aid]
            title = _pick_str(item, *_TITLE_KEYS, default="未命名作业")
            course = _pick_str(item, *_COURSE_KEYS, default="未分类课程")
            dl: datetime | None = None
            for k in _DEADLINE_KEYS:
                if k in item:
                    dl = parse_datetime(item.get(k))
                    if dl:
                        break

            cached_detail = normalize_detail_entry(self.store.state.details_cache.get(aid))
            text = _extract_content(item) or cached_detail["text"]
            images = _extract_images(item) or cached_detail["images"]
            resources = _extract_resources(item) or cached_detail["resources"]

            site_id = _pick_str(item, "siteId", "courseId")
            normalized.append(
                {
                    "id": aid,
                    "title": title,
                    "course": course,
                    "site_id": site_id,
                    "deadline": dl.isoformat() if dl else "",
                    "content": text,
                    "images": images,
                    "resources": resources,
                }
            )

        normalized.sort(key=lambda x: (0, x["deadline"]) if x["deadline"] else (1, "9999"))
        return normalized

    def upload_attachment(self, file_path: Path) -> dict[str, str]:
        path = Path(file_path)
        if not path.is_file():
            raise FileNotFoundError(f"附件不存在：{path}")

        auth = self.store.auth
        headers = self._submission_headers(auth)
        user_id = self._resolve_user_id(auth)
        mime_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        session = self._session()
        try:
            fh = path.open("rb")
        except OSError as exc:
            raise RuntimeError(f"附件无法读取：{path}") from exc
        with fh:
            resp = session.post(
                f"{API_BASE}{UPLOAD_ATTACHMENT_ENDPOINT}",
                headers=headers,
                data={"userId": user_id, "bizType": "3"},
                files={"file": (path.name, fh, mime_type)},
                timeout=120,
            )
        payload = self._check_auth_response(resp)
        if not payload.get("success", False) and payload.get("code") not in (0, 200):
            raise RuntimeError(
                str(payload.get("msg") or payload.get("message") or "附件上传失败")
            )

        raw_data = payload.get("data")
        if isinstance(raw_data, dict):
            raw_id = raw_data.get("resourceId")
            if raw_id is None or not str(raw_id).strip():
                raw_id = raw_data.get("id")
            resource_id = "" if raw_id is None else str(raw_id).strip()
        elif raw_data is None:
            resource_id = ""
        else:
            resource_id = str(raw_data).strip()
        if not resource_id:
            raise RuntimeError("上传成功但未返回 resourceId")
        return {"id": resource_id, "name": path.name}

    def submit_assignment(
        self,
        assignment_id: str,
        content: str,
        attachment_ids: list[str],
    ) -> dict[str, Any]:
        aid = str(assignment_id or "").strip()
        if not aid:
            raise ValueError("作业 ID 不能为空")
        ids = [str(x).strip() for x in (attachment_ids or []) if str(x).strip()]
        text = content or ""
        if not text.strip() and not ids:
            raise ValueError("请填写作答内容或至少添加一个附件")

        auth = self.store.auth
        headers = self._submission_headers(auth, json_body=True)
        user_id = self._resolve_user_id(auth)
        body = {
            "attachmentIds": ids,
            "assignmentContent": text,
            "assignmentId": aid,
            "assignmentType": 0,
            "userId": user_id,
            "groupId": "",
            "commitId": "",
        }
        session = self._session()
        resp = session.post(
            f"{API_BASE}{SUBMIT_WORK_ENDPOINT}",
            headers=headers,
            json=body,
            timeout=120,
        )
        payload = self._check_auth_response(resp)
        if not payload.get("success", True) and payload.get("code", 200) not in (0, 200):
            raise RuntimeError(
                str(payload.get("msg") or payload.get("message") or "作业提交失败")
            )
        return payload

    def submit_assignment_with_files(
        self,
        assignment_id: str,
        content: str,
        file_paths: list[Path],
        on_progress: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        text = content or ""
        paths = [Path(p) for p in (file_paths or [])]
        if not text.strip() and not paths:
            raise ValueError("请填写作答内容或至少添加一个附件")
        for path in paths:
            if not path.is_file():
                raise FileNotFoundError(f"附件不存在：{path}")

        uploaded: list[dict[str, str]] = []
        total = len(paths)
        for idx, path in enumerate(paths, start=1):
            if on_progress is not None:
                on_progress(f"正在上传附件 ({idx}/{total})：{path.name}")
            uploaded.append(self.upload_attachment(path))

        if on_progress is not None:
            on_progress("正在提交作业...")
        payload = self.submit_assignment(
            assignment_id,
            text,
            [item["id"] for item in uploaded],
        )
        return {"uploaded": uploaded, "response": payload}

    def download_image_cached(self, url: str) -> str | None:
        if not url:
            return None
        parsed = urlparse(url)
        ext = Path(parsed.path).suffix.lower()
        if ext not in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"):
            ext = ".png"
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
        target = self.image_cache_dir / f"{digest}{ext}"
        if target.exists() and target.stat().st_size > 0:
            return str(target)

        session = self._session()
        for attempt in range(2):
            try:
                r = session.get(url, timeout=12)
                if r.status_code == 200 and r.content:
                    target.write_bytes(r.content)
                    return str(target)
            except Exception:
                continue
        return None

    def resolve_detail_media(self, detail: dict[str, Any]) -> dict[str, Any]:
        paths: list[str] = []
        for url in detail.get("images") or []:
            local = self.download_image_cached(url)
            if local:
                paths.append(local)
        return {
            "text": detail.get("text", ""),
            "images": list(detail.get("images") or []),
            "image_paths": paths,
            "resources": list(detail.get("resources") or []),
        }

    def resolve_resource_url(self, resource: dict[str, Any]) -> str:
        direct_url = str(resource.get("url", "") or "").strip()
        if direct_url:
            return direct_url

        rid = str(resource.get("id", "") or "").strip()
        if not rid:
            raise ValueError("附件缺少 resourceId 与下载链接")

        headers = self._headers(self.store.auth)
        session = self._session()
        url = f"{API_BASE}/blade-source/resource/preview-url"
        last_err: Exception | None = None
        for _ in range(3):
            try:
                resp = session.get(url, headers=headers, params={"resourceId": rid}, timeout=10)
                payload = self._check_auth_response(resp)
                data = payload.get("data") or {}
                if isinstance(data, dict):
                    preview_url = str(data.get("previewUrl") or "").strip()
                    if preview_url:
                        resource["url"] = preview_url
                        return preview_url
            except AuthExpiredError:
                raise
            except Exception as exc:
                last_err = exc
        raise RuntimeError(f"获取附件下载地址失败：{last_err or '接口未返回 previewUrl'}")

    def download_resource(self, resource: dict[str, Any], dest_path: Path | None = None) -> Path:
        rid = str(resource.get("id", "") or "").strip()
        raw_name = str(resource.get("name", "") or "attachment").strip()
        safe_name = re.sub(r'[\\/:*?"<>|]+', "_", raw_name) or "attachment"
        if dest_path is None:
            prefix = f"{rid}_" if rid else ""
            target = self.attachment_cache_dir / f"{prefix}{safe_name}"
            if target.exists() and target.stat().st_size > 0:
                return target
        else:
            target = dest_path

        file_url = self.resolve_resource_url(resource)
        session = self._session()
        last_err: Exception | None = None
        for _ in range(2):
            try:
                resp = session.get(file_url, timeout=30)
                resp.raise_for_status()
                if not resp.content:
                    raise RuntimeError("文件内容为空")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(resp.content)
                return target
            except Exception as exc:
                last_err = exc
        raise RuntimeError(f"下载附件失败：{last_err}")

    def fetch_assignment_detail(self, aid: str) -> dict[str, Any]:
        cached_raw = self.store.state.details_cache.get(aid)
        if cached_raw:
            cached = normalize_detail_entry(cached_raw)
            if cached["text"] or cached["images"] or cached["resources"]:
                return self.resolve_detail_media(cached)

        auth = self.store.auth
        headers = self._headers(auth)
        session = self._session()
        url = f"{API_BASE}{WORK_DETAIL_ENDPOINT}"
        for method, kwargs in (
            ("get", {"params": {"assignmentId": aid}}),
            ("get", {"params": {"activityId": aid}}),
            ("post", {"json": {"assignmentId": aid}}),
            ("post", {"json": {"activityId": aid}}),
        ):
            for attempt in range(3):
                try:
                    resp = session.request(method, url, headers=headers, timeout=10, **kwargs)
                    if resp.status_code in (401, 403):
                        raise AuthExpiredError("鉴权已过期")
                    if resp.status_code in (404, 405):
                        break
                    resp.raise_for_status()
                    payload = resp.json()
                    detail = {
                        "text": _extract_content(payload),
                        "images": _extract_images(payload),
                        "resources": _extract_resources(payload),
                    }
                    if detail["text"] or detail["images"] or detail["resources"]:
                        self.store.state.details_cache[aid] = detail
                        self.store.save_state()
                    return self.resolve_detail_media(detail)
                except AuthExpiredError:
                    raise
                except Exception:
                    if attempt == 2:
                        break
        return {"text": "", "images": [], "image_paths": [], "resources": []}
