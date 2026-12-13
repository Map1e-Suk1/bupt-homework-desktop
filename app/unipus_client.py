from __future__ import annotations

import base64
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import quote, urljoin

import requests

from app.config_store import DataStore
from app.ucloud_client import parse_datetime

UNIPUS_PORTAL_URL = "https://uai.unipus.cn/portal"
UNIPUS_SSO_LOGIN_URL = "https://sso.unipus.cn/sso/login"
UNIPUS_SSO_CIP_LOGIN_URL = "https://sso.unipus.cn/sso/0.1/sso/cip/login"
UNIPUS_CAS_AUTH_SERVICE = (
    "https://ucontent.unipus.cn:443/cas-auth/login/?next="
    + quote(UNIPUS_PORTAL_URL, safe="")
)
UNIPUS_USER_INFO_URL = "https://uai.unipus.cn/api/account/user/info"
UNIPUS_HOMEWORK_AGG_URL = "https://uai.unipus.cn/api/portal/v1/homework/student-aggregation"
UNIPUS_STUDENT_EXAMS_URL = "https://uai.unipus.cn/api/portal/v1/exam/student-exams"
UNIPUS_EXAM_LIST_FALLBACK_URL = "https://itestcloud.unipus.cn/utest/itest/s/exam"

# Unipus SSO frontend AES-128-CBC parameters (PKCS7, uppercase hex)
UNIPUS_AES_KEY = bytes.fromhex("8AD70B641C024C7ADA2ECD082EC0334F")
UNIPUS_AES_IV = bytes.fromhex("0102030405060708090A0B0C0D0E0F10")

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:136.0) "
    "Gecko/20100101 Firefox/136.0"
)

# Standard FIPS-197 AES S-Box and round constants (zero external dependencies)
_SBOX = (
    0x63, 0x7C, 0x77, 0x7B, 0xF2, 0x6B, 0x6F, 0xC5, 0x30, 0x01, 0x67, 0x2B, 0xFE, 0xD7, 0xAB, 0x76,
    0xCA, 0x82, 0xC9, 0x7D, 0xFA, 0x59, 0x47, 0xF0, 0xAD, 0xD4, 0xA2, 0xAF, 0x9C, 0xA4, 0x72, 0xC0,
    0xB7, 0xFD, 0x93, 0x26, 0x36, 0x3F, 0xF7, 0xCC, 0x34, 0xA5, 0xE5, 0xF1, 0x71, 0xD8, 0x31, 0x15,
    0x04, 0xC7, 0x23, 0xC3, 0x18, 0x96, 0x05, 0x9A, 0x07, 0x12, 0x80, 0xE2, 0xEB, 0x27, 0xB2, 0x75,
    0x09, 0x83, 0x2C, 0x1A, 0x1B, 0x6E, 0x5A, 0xA0, 0x52, 0x3B, 0xD6, 0xB3, 0x29, 0xE3, 0x2F, 0x84,
    0x53, 0xD1, 0x00, 0xED, 0x20, 0xFC, 0xB1, 0x5B, 0x6A, 0xCB, 0xBE, 0x39, 0x4A, 0x4C, 0x58, 0xCF,
    0xD0, 0xEF, 0xAA, 0xFB, 0x43, 0x4D, 0x33, 0x85, 0x45, 0xF9, 0x02, 0x7F, 0x50, 0x3C, 0x9F, 0xA8,
    0x51, 0xA3, 0x40, 0x8F, 0x92, 0x9D, 0x38, 0xF5, 0xBC, 0xB6, 0xDA, 0x21, 0x10, 0xFF, 0xF3, 0xD2,
    0xCD, 0x0C, 0x13, 0xEC, 0x5F, 0x97, 0x44, 0x17, 0xC4, 0xA7, 0x7E, 0x3D, 0x64, 0x5D, 0x19, 0x73,
    0x60, 0x81, 0x4F, 0xDC, 0x22, 0x2A, 0x90, 0x88, 0x46, 0xEE, 0xB8, 0x14, 0xDE, 0x5E, 0x0B, 0xDB,
    0xE0, 0x32, 0x3A, 0x0A, 0x49, 0x06, 0x24, 0x5C, 0xC2, 0xD3, 0xAC, 0x62, 0x91, 0x95, 0xE4, 0x79,
    0xE7, 0xC8, 0x37, 0x6D, 0x8D, 0xD5, 0x4E, 0xA9, 0x6C, 0x56, 0xF4, 0xEA, 0x65, 0x7A, 0xAE, 0x08,
    0xBA, 0x78, 0x25, 0x2E, 0x1C, 0xA6, 0xB4, 0xC6, 0xE8, 0xDD, 0x74, 0x1F, 0x4B, 0xBD, 0x8B, 0x8A,
    0x70, 0x3E, 0xB5, 0x66, 0x48, 0x03, 0xF6, 0x0E, 0x61, 0x35, 0x57, 0xB9, 0x86, 0xC1, 0x1D, 0x9E,
    0xE1, 0xF8, 0x98, 0x11, 0x69, 0xD9, 0x8E, 0x94, 0x9B, 0x1E, 0x87, 0xE9, 0xCE, 0x55, 0x28, 0xDF,
    0x8C, 0xA1, 0x89, 0x0D, 0xBF, 0xE6, 0x42, 0x68, 0x41, 0x99, 0x2D, 0x0F, 0xB0, 0x54, 0xBB, 0x16,
)
_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36)


def _xtime(a: int) -> int:
    return ((a << 1) ^ 0x1B) & 0xFF if (a & 0x80) else (a << 1)


def _aes128_expand_key(key: bytes) -> list[bytes]:
    if len(key) != 16:
        raise ValueError("AES-128 key must be 16 bytes")
    words = [list(key[i : i + 4]) for i in range(0, 16, 4)]
    for i in range(4, 44):
        temp = list(words[i - 1])
        if i % 4 == 0:
            temp = [_SBOX[temp[1]], _SBOX[temp[2]], _SBOX[temp[3]], _SBOX[temp[0]]]
            temp[0] ^= _RCON[(i // 4) - 1]
        prev = words[i - 4]
        words.append([prev[j] ^ temp[j] for j in range(4)])
    return [
        bytes(words[r * 4] + words[r * 4 + 1] + words[r * 4 + 2] + words[r * 4 + 3])
        for r in range(11)
    ]


def _aes128_encrypt_block(block: bytes, round_keys: list[bytes]) -> bytes:
    s = [block[i] ^ round_keys[0][i] for i in range(16)]
    for r in range(1, 11):
        # SubBytes + ShiftRows (column-major state)
        t = [
            _SBOX[s[0]], _SBOX[s[5]], _SBOX[s[10]], _SBOX[s[15]],
            _SBOX[s[4]], _SBOX[s[9]], _SBOX[s[14]], _SBOX[s[3]],
            _SBOX[s[8]], _SBOX[s[13]], _SBOX[s[2]], _SBOX[s[7]],
            _SBOX[s[12]], _SBOX[s[1]], _SBOX[s[6]], _SBOX[s[11]],
        ]
        if r < 10:
            # MixColumns
            m = [0] * 16
            for c in range(4):
                i = c * 4
                a0, a1, a2, a3 = t[i], t[i + 1], t[i + 2], t[i + 3]
                xor_all = a0 ^ a1 ^ a2 ^ a3
                m[i] = a0 ^ xor_all ^ _xtime(a0 ^ a1)
                m[i + 1] = a1 ^ xor_all ^ _xtime(a1 ^ a2)
                m[i + 2] = a2 ^ xor_all ^ _xtime(a2 ^ a3)
                m[i + 3] = a3 ^ xor_all ^ _xtime(a3 ^ a0)
            t = m
        rk = round_keys[r]
        s = [t[i] ^ rk[i] for i in range(16)]
    return bytes(s)


def aes128_cbc_encrypt_hex(
    plaintext: str,
    *,
    key: bytes = UNIPUS_AES_KEY,
    iv: bytes = UNIPUS_AES_IV,
) -> str:
    """Encrypt UTF-8 text with AES-128-CBC (PKCS7 padding) and return uppercase hex."""
    if len(iv) != 16:
        raise ValueError("AES-128 IV must be 16 bytes")
    data = plaintext.encode("utf-8")
    pad_len = 16 - (len(data) % 16)
    padded = data + bytes([pad_len] * pad_len)
    round_keys = _aes128_expand_key(key)

    prev = iv
    out = bytearray()
    for offset in range(0, len(padded), 16):
        chunk = padded[offset : offset + 16]
        xored = bytes(chunk[i] ^ prev[i] for i in range(16))
        prev = _aes128_encrypt_block(xored, round_keys)
        out.extend(prev)
    return out.hex().upper()


class UnipusAuthError(RuntimeError):
    """Raised when Unipus SSO login or UAI API authentication fails."""

    def __init__(
        self,
        message: str,
        *,
        needs_captcha: bool = False,
        invalid_credentials: bool = False,
    ) -> None:
        super().__init__(message)
        self.needs_captcha = needs_captcha
        self.invalid_credentials = invalid_credentials


@dataclass
class UnipusSession:
    jwt: str
    open_id: str
    school_id: str
    user_name: str = ""


def is_jwt_expired(token: str, *, leeway_seconds: int = 300) -> bool:
    """Return True if JWT is missing, malformed, or expires within leeway_seconds."""
    raw = (token or "").strip()
    if raw.lower().startswith("bearer "):
        raw = raw[7:].strip()
    if not raw:
        return True
    try:
        parts = raw.split(".")
        if len(parts) < 2:
            return True
        payload = parts[1]
        padding = "=" * ((4 - len(payload) % 4) % 4)
        obj = json.loads(base64.urlsafe_b64decode(payload + padding).decode("utf-8"))
        exp = obj.get("exp")
        if exp is None:
            return False
        return float(exp) <= (time.time() + float(leeway_seconds))
    except Exception:
        return True


def resolve_unipus_url(detail_sso_url: str) -> str:
    raw = (detail_sso_url or "").strip()
    if not raw:
        return UNIPUS_PORTAL_URL
    if raw.startswith("http://") or raw.startswith("https://"):
        return raw
    if raw.startswith("/"):
        return f"https://uai.unipus.cn{raw}"
    return f"https://uai.unipus.cn/{raw.lstrip('/')}"


def _extract_jwt_from_response(resp: Any, session: Any) -> str:
    """Extract `jwt` cookie from response headers or session cookie jar."""
    try:
        cookies = getattr(resp, "cookies", None)
        if cookies is not None:
            val = cookies.get("jwt")
            if val and str(val).strip():
                return str(val).strip()
    except Exception:
        pass

    try:
        headers = getattr(resp, "headers", None) or {}
        set_cookie = headers.get("Set-Cookie") or headers.get("set-cookie") or ""
        if set_cookie:
            for part in str(set_cookie).split(","):
                seg = part.strip()
                if seg.startswith("jwt="):
                    val = seg[4:].split(";", 1)[0].strip()
                    if val:
                        return val
    except Exception:
        pass

    try:
        jar = getattr(session, "cookies", None)
        if jar is not None:
            val = jar.get("jwt")
            if val and str(val).strip():
                return str(val).strip()
    except Exception:
        pass
    return ""


def fetch_unipus_user_info(
    jwt: str,
    *,
    session: requests.Session | None = None,
    disable_system_proxy: bool = False,
    timeout: float = 15.0,
) -> tuple[str, str, str]:
    """Fetch (open_id, school_id, user_name) from UAI `/api/account/user/info`."""
    sess = session or requests.Session()
    if session is None and disable_system_proxy:
        sess.trust_env = False
    headers = {
        "User-Agent": _USER_AGENT,
        "Accept": "application/json, text/plain, */*",
        "Referer": UNIPUS_PORTAL_URL,
        "authorization": jwt.strip(),
    }
    resp = sess.get(UNIPUS_USER_INFO_URL, headers=headers, timeout=timeout)
    if resp.status_code in (401, 403):
        raise UnipusAuthError(f"U校园鉴权失败 ({resp.status_code})")
    if resp.status_code >= 400:
        raise RuntimeError(f"获取 U校园用户信息失败 (HTTP {resp.status_code})")
    body = resp.json()
    if not isinstance(body, dict):
        raise RuntimeError("U校园用户信息返回格式异常")
    code = body.get("code")
    if code in (401, 403) or (body.get("success") is False and code != 1):
        msg = str(body.get("msg") or body.get("message") or "登录态已失效")
        raise UnipusAuthError(f"U校园登录态已失效：{msg}")
    val = body.get("value") or {}
    user_info = val.get("userInfo") if isinstance(val, dict) else {}
    if not isinstance(user_info, dict):
        user_info = {}
    open_id = str(user_info.get("ssoId") or "").strip()
    school_id = str(user_info.get("school") or "").strip()
    user_name = str(user_info.get("name") or "").strip()
    return open_id, school_id, user_name


def login_unipus_with_password(
    username: str,
    password: str,
    *,
    disable_system_proxy: bool = False,
    timeout: float = 15.0,
    session: requests.Session | None = None,
) -> UnipusSession:
    """Authenticate against sso.unipus.cn via AES-128-CBC and return UAI session."""
    user = (username or "").strip()
    pwd = password or ""
    if not user or not pwd:
        raise UnipusAuthError("请输入完整的 U校园账号和密码", invalid_credentials=True)

    sess = session or requests.Session()
    if session is None and disable_system_proxy:
        sess.trust_env = False

    login_page_url = (
        f"{UNIPUS_SSO_LOGIN_URL}?service={quote(UNIPUS_CAS_AUTH_SERVICE, safe='')}"
    )

    # 1) Initialize SSO session cookies
    try:
        sess.get(
            login_page_url,
            headers={"User-Agent": _USER_AGENT, "Accept": "text/html,*/*;q=0.8"},
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise RuntimeError(f"无法连接 U校园统一认证：{exc}") from exc

    # 2) Submit AES-encrypted credentials
    payload = {
        "username": aes128_cbc_encrypt_hex(user),
        "password": aes128_cbc_encrypt_hex(pwd),
        "service": UNIPUS_CAS_AUTH_SERVICE,
        "pcFlag": True,
        "bindFlag": True,
        "mfaCode": "",
    }
    try:
        post_resp = sess.post(
            UNIPUS_SSO_CIP_LOGIN_URL,
            json=payload,
            headers={
                "User-Agent": _USER_AGENT,
                "Content-Type": "application/json",
                "Accept": "application/json, text/plain, */*",
                "Origin": "https://sso.unipus.cn",
                "Referer": login_page_url,
            },
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise RuntimeError(f"U校园登录请求失败：{exc}") from exc

    if post_resp.status_code >= 500:
        raise RuntimeError(f"U校园认证服务暂时不可用 (HTTP {post_resp.status_code})")

    try:
        body = post_resp.json()
    except Exception as exc:
        raise UnipusAuthError(f"U校园登录响应解析失败 (HTTP {post_resp.status_code})") from exc

    if not isinstance(body, dict):
        raise UnipusAuthError("U校园登录响应格式异常")

    code = str(body.get("code", "")).strip()
    msg = str(body.get("msg") or body.get("message") or "").strip()
    if code == "1506":
        raise UnipusAuthError(
            "U校园触发安全验证（需要验证码），请稍后再试或先在浏览器登录一次 U校园",
            needs_captcha=True,
        )
    if code != "0":
        invalid = code in {"1501", "1502", "1503", "1504", "1505"} or any(
            k in msg for k in ("密码", "账号", "用户名", "不存在", "错误")
        )
        raise UnipusAuthError(
            msg or f"U校园登录失败 (code={code})",
            invalid_credentials=invalid,
        )

    rs = body.get("rs") or {}
    if not isinstance(rs, dict):
        rs = {}
    ticket = str(rs.get("serviceTicket") or "").strip()
    openid_hint = str(rs.get("openid") or "").strip()
    if not ticket:
        raise UnipusAuthError("U校园登录未返回 serviceTicket")

    # 3) Follow CAS ticket redirect chain to obtain the `.unipus.cn` jwt cookie
    sep = "&" if "?" in UNIPUS_CAS_AUTH_SERVICE else "?"
    next_url = f"{UNIPUS_CAS_AUTH_SERVICE}{sep}ticket={quote(ticket, safe='')}"
    jwt_token = ""
    for _ in range(10):
        try:
            hop = sess.get(
                next_url,
                headers={"User-Agent": _USER_AGENT, "Accept": "text/html,*/*;q=0.8"},
                allow_redirects=False,
                timeout=timeout,
            )
        except requests.RequestException as exc:
            raise RuntimeError(f"U校园票据跳转失败：{exc}") from exc

        jwt_token = _extract_jwt_from_response(hop, sess) or jwt_token
        loc = (hop.headers or {}).get("Location") or (hop.headers or {}).get("location") or ""
        if hop.status_code in (301, 302, 303, 307, 308) and loc:
            next_url = urljoin(next_url, str(loc))
            if jwt_token and "uai.unipus.cn" in next_url:
                break
            continue
        break

    if not jwt_token:
        raise UnipusAuthError("U校园登录成功但未获取到 jwt 凭证")

    # 4) Fetch u-openid & u-school
    open_id, school_id, user_name = fetch_unipus_user_info(
        jwt_token,
        session=sess,
        disable_system_proxy=disable_system_proxy,
        timeout=timeout,
    )
    resolved_open_id = open_id or openid_hint
    if not resolved_open_id:
        raise UnipusAuthError("未能获取 U校园用户 openId")

    return UnipusSession(
        jwt=jwt_token,
        open_id=resolved_open_id,
        school_id=school_id,
        user_name=user_name,
    )


def _sort_unipus_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def _sort_key(it: dict[str, Any]) -> tuple[int, float, str, str]:
        dt = parse_datetime(it.get("deadline"))
        if dt is None:
            return (1, float("inf"), str(it.get("course", "")), str(it.get("title", "")))
        return (0, dt.timestamp(), str(it.get("course", "")), str(it.get("title", "")))

    items.sort(key=_sort_key)
    return items


def _extract_exam_course(exam_name: str, tag_names: list[str]) -> str:
    m = re.search(r"《([^》]+)》", exam_name)
    if m and m.group(1).strip():
        return f"{m.group(1).strip()} · 考试"
    if tag_names:
        return f"U校园 · {tag_names[0]}"
    return "U校园 · 考试"


def _format_exam_duration(raw_limit: Any) -> str:
    text = str(raw_limit or "").strip()
    if not text:
        return ""
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        return f"{text}分钟"
    return text


def parse_unipus_exam_payload(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize `/api/portal/v1/exam/student-exams` JSON into board items."""
    data = payload.get("data") or {}
    raw_items = data.get("items") if isinstance(data, dict) else []
    list_url = str(data.get("listUrl") or "").strip() if isinstance(data, dict) else ""
    if not isinstance(raw_items, list):
        return []

    normalized: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        raw_id = str(item.get("examId") or item.get("id") or "").strip()
        if not raw_id:
            continue
        aid = f"unipus-exam:{raw_id}"
        if aid in seen_ids:
            continue
        seen_ids.add(aid)

        exam_name = str(item.get("examName") or item.get("title") or "未命名考试").strip()
        exam_status = item.get("examStatus")
        status_label = "考试中" if exam_status == 2 else "未开始"
        tag_names = [str(t).strip() for t in (item.get("tagNames") or []) if str(t).strip()]
        terminals = [str(t).strip() for t in (item.get("terminals") or []) if str(t).strip()]
        duration = _format_exam_duration(item.get("examLimit"))
        venue = str(item.get("venueName") or "").strip()

        start_dt = parse_datetime(item.get("examStartTime"))
        end_dt = parse_datetime(item.get("examEndTime"))
        deadline = end_dt.isoformat() if end_dt else (start_dt.isoformat() if start_dt else "")

        raw_url = str(item.get("examUrl") or list_url or UNIPUS_EXAM_LIST_FALLBACK_URL).strip()
        url = resolve_unipus_url(raw_url) if raw_url else UNIPUS_EXAM_LIST_FALLBACK_URL

        meta_parts: list[str] = [f"状态：{status_label}"]
        if tag_names:
            meta_parts.append(f"标签：{' / '.join(tag_names)}")
        if duration:
            meta_parts.append(f"时长：{duration}")
        if terminals:
            meta_parts.append(f"终端：{' / '.join(terminals)}")
        if venue:
            meta_parts.append(f"地点：{venue}")
        if start_dt and end_dt:
            meta_parts.append(
                f"考试时间：{start_dt.strftime('%m-%d %H:%M')} — {end_dt.strftime('%m-%d %H:%M')}"
            )

        homework_type = (
            f"{status_label} · {' / '.join(tag_names)}" if tag_names else f"考试（{status_label}）"
        )
        normalized.append(
            {
                "id": aid,
                "course": _extract_exam_course(exam_name, tag_names),
                "title": exam_name,
                "deadline": deadline,
                "source": "unipus",
                "source_label": "U校园",
                "item_kind": "exam",
                "platform": "iTest",
                "homework_type": homework_type,
                "teacher": "",
                "meta_text": " · ".join(meta_parts),
                "url": url,
                "can_submit": False,
            }
        )

    return _sort_unipus_items(normalized)


def parse_unipus_homework_payload(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize `/api/portal/v1/homework/student-aggregation` JSON into board items."""
    data = payload.get("data") or {}
    homework = data.get("homework") if isinstance(data, dict) else {}
    raw_items = homework.get("items") if isinstance(homework, dict) else []
    if not isinstance(raw_items, list):
        return []

    normalized: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        raw_id = str(item.get("assignmentId") or item.get("id") or "").strip()
        if not raw_id:
            continue
        aid = f"unipus:{raw_id}"
        if aid in seen_ids:
            continue
        seen_ids.add(aid)

        classes = item.get("classes") or []
        course = ""
        if isinstance(classes, list) and classes:
            first_cls = classes[0]
            if isinstance(first_cls, dict):
                course = str(first_cls.get("className") or "").strip()
        if not course:
            course = "U校园"

        end_dt = parse_datetime(item.get("endTime"))
        deadline = end_dt.isoformat() if end_dt else ""
        url = resolve_unipus_url(str(item.get("detailSsoUrl") or "").strip())

        normalized.append(
            {
                "id": aid,
                "course": course,
                "title": str(item.get("title") or "未命名作业").strip(),
                "deadline": deadline,
                "source": "unipus",
                "source_label": "U校园",
                "item_kind": "homework",
                "platform": str(item.get("platform") or "UAI").strip(),
                "homework_type": str(item.get("type") or "").strip(),
                "teacher": str(item.get("teacherName") or "").strip(),
                "url": url,
                "can_submit": False,
            }
        )

    return _sort_unipus_items(normalized)


class UnipusClient:
    """HTTP client for U校园 5.0 (uai.unipus.cn) student homework aggregation."""

    def __init__(self, store: DataStore, timeout: float = 15.0) -> None:
        self.store = store
        self.timeout = timeout

    def _session(self) -> requests.Session:
        sess = requests.Session()
        if self.store.config.disable_system_proxy:
            sess.trust_env = False
        return sess

    def fetch_undone_assignments(self) -> list[dict[str, Any]]:
        jwt, open_id, school_id = self.store.get_unipus_session()
        if not jwt or is_jwt_expired(jwt):
            raise UnipusAuthError("U校园登录凭证已过期或未配置")

        sess = self._session()
        if not open_id or not school_id:
            open_id, school_id, _ = fetch_unipus_user_info(
                jwt,
                session=sess,
                disable_system_proxy=bool(self.store.config.disable_system_proxy),
                timeout=self.timeout,
            )
            if not open_id:
                raise UnipusAuthError("未能获取 U校园 openId")
            self.store.update_unipus_session(
                jwt=jwt,
                open_id=open_id,
                school_id=school_id,
            )

        headers = {
            "User-Agent": _USER_AGENT,
            "Accept": "application/json, text/plain, */*",
            "Referer": UNIPUS_PORTAL_URL,
            "authorization": jwt,
            "u-openid": open_id,
            "u-school": school_id,
        }
        resp = sess.get(UNIPUS_HOMEWORK_AGG_URL, headers=headers, timeout=self.timeout)
        if resp.status_code in (401, 403):
            raise UnipusAuthError(f"U校园鉴权失败 ({resp.status_code})")
        if resp.status_code >= 400:
            raise RuntimeError(f"U校园作业接口请求失败 (HTTP {resp.status_code})")

        payload = resp.json()
        if not isinstance(payload, dict):
            raise RuntimeError("U校园作业接口返回格式异常")

        code = payload.get("code")
        msg = str(payload.get("message") or payload.get("msg") or "").strip()
        if code in (401, 403) or (payload.get("success") is False and code != 1):
            if any(k in msg.lower() for k in ("token", "auth", "login", "登录", "过期", "失效", "权限")):
                raise UnipusAuthError(f"U校园登录态失效：{msg or code}")
            raise RuntimeError(f"U校园作业接口返回错误：{msg or code}")

        homework_items = parse_unipus_homework_payload(payload)
        exam_items = self._fetch_exams_safely(sess, headers)
        if not exam_items:
            return homework_items

        merged: list[dict[str, Any]] = []
        seen: set[str] = set()
        for it in homework_items + exam_items:
            aid = str(it.get("id") or "")
            if aid and aid not in seen:
                seen.add(aid)
                merged.append(it)
        return _sort_unipus_items(merged)

    def _fetch_exams_safely(
        self,
        sess: requests.Session,
        headers: dict[str, str],
    ) -> list[dict[str, Any]]:
        try:
            resp = sess.get(UNIPUS_STUDENT_EXAMS_URL, headers=headers, timeout=self.timeout)
        except Exception:
            return []
        if resp.status_code in (401, 403):
            raise UnipusAuthError(f"U校园考试接口鉴权失败 ({resp.status_code})")
        if resp.status_code >= 400:
            return []
        try:
            payload = resp.json()
        except Exception:
            return []
        if not isinstance(payload, dict):
            return []
        code = payload.get("code")
        msg = str(payload.get("message") or payload.get("msg") or "").strip()
        if code in (401, 403):
            raise UnipusAuthError(f"U校园登录态失效：{msg or code}")
        if payload.get("success") is False and code != 1:
            if any(k in msg.lower() for k in ("token", "auth", "login", "登录", "过期", "失效", "权限")):
                raise UnipusAuthError(f"U校园登录态失效：{msg or code}")
            return []
        return parse_unipus_exam_payload(payload)
