from __future__ import annotations

import base64
import ctypes
import html
import re
import sys
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, urlparse

import requests

CAS_SERVICE = "https://ucloud.bupt.edu.cn"
CAS_LOGIN_URL = f"https://auth.bupt.edu.cn/authserver/login?service={CAS_SERVICE}"
UCLOUD_OAUTH_TOKEN_URL = "https://apiucloud.bupt.edu.cn/ykt-basics/oauth/token"
UCLOUD_USER_ROLES_URL = (
    "https://apiucloud.bupt.edu.cn/ykt-basics/userroledomaindept/listByUserId"
)
CAS_OAUTH_BASIC = "Basic cG9ydGFsOnBvcnRhbF9zZWNyZXQ="
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_DPAPI_PREFIX = "dpapi:"
_CRYPTPROTECT_UI_FORBIDDEN = 0x01

_EXECUTION_RE_1 = re.compile(
    r"""<input[^>]*\bname\s*=\s*["']execution["'][^>]*\bvalue\s*=\s*["']([^"']+)["']""",
    re.IGNORECASE,
)
_EXECUTION_RE_2 = re.compile(
    r"""<input[^>]*\bvalue\s*=\s*["']([^"']+)["'][^>]*\bname\s*=\s*["']execution["']""",
    re.IGNORECASE,
)
_CAPTCHA_RE = re.compile(
    r"""config\.captcha[^{]*\{[^}]*id\s*:\s*['"]([^'"]+)['"]""",
    re.IGNORECASE | re.DOTALL,
)
_ERROR_DIV_RE = re.compile(
    r"""<div[^>]*\bid\s*=\s*["']errorDiv["'][^>]*>.*?<p[^>]*>(.*?)</p>.*?</div>""",
    re.IGNORECASE | re.DOTALL,
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


class BuptCasLoginError(RuntimeError):
    """Raised when BUPT CAS login or UCloud OAuth exchange fails."""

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
class UcloudOAuthSession:
    access_token: str
    refresh_token: str = ""
    user_id: str = ""
    role_identity: str = ""
    authorization: str = CAS_OAUTH_BASIC
    expires_in: int = 0


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def dpapi_encrypt(plaintext: str) -> str:
    """Encrypt a UTF-8 string using Windows DPAPI (current Windows user scope)."""
    if not plaintext:
        return ""
    if sys.platform != "win32":
        raise RuntimeError("当前运行环境不支持 Windows DPAPI 本地加密")

    raw = plaintext.encode("utf-8")
    buf = ctypes.create_string_buffer(raw, len(raw))
    in_blob = _DATA_BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DATA_BLOB()

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise RuntimeError(f"Windows DPAPI 加密失败 (err={ctypes.GetLastError()})")

    try:
        encrypted = ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)

    return _DPAPI_PREFIX + base64.b64encode(encrypted).decode("ascii")


def dpapi_decrypt(encoded: str) -> str:
    """Decrypt a string produced by dpapi_encrypt using Windows DPAPI."""
    text = (encoded or "").strip()
    if not text:
        return ""
    if sys.platform != "win32":
        raise RuntimeError("当前运行环境不支持 Windows DPAPI 本地解密")

    if text.startswith(_DPAPI_PREFIX):
        text = text[len(_DPAPI_PREFIX) :]
    try:
        raw = base64.b64decode(text.encode("ascii"))
    except Exception as exc:
        raise ValueError("本地加密凭证格式无效，请重新输入账号密码") from exc
    if not raw:
        return ""

    buf = ctypes.create_string_buffer(raw, len(raw))
    in_blob = _DATA_BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DATA_BLOB()

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise ValueError("本地加密凭证无法解密（可能更换了系统用户），请重新输入账号密码")

    try:
        decrypted = ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)

    return decrypted.decode("utf-8")


def _new_session(*, disable_system_proxy: bool = False) -> requests.Session:
    s = requests.Session()
    if disable_system_proxy:
        s.trust_env = False
    return s


def _extract_execution(page_html: str) -> str:
    for pattern in (_EXECUTION_RE_1, _EXECUTION_RE_2):
        match = pattern.search(page_html)
        if match:
            val = match.group(1).strip()
            if val:
                return val
    return ""


def _extract_cas_error(page_html: str) -> str:
    match = _ERROR_DIV_RE.search(page_html or "")
    if not match:
        return ""
    raw = _HTML_TAG_RE.sub("", match.group(1))
    return html.unescape(raw).strip()


def _pick_preferred_role_id(roles_payload: Any) -> str:
    roles: list[dict[str, Any]] = []
    if isinstance(roles_payload, dict) and isinstance(roles_payload.get("data"), list):
        roles = [r for r in roles_payload["data"] if isinstance(r, dict)]
    elif isinstance(roles_payload, list):
        roles = [r for r in roles_payload if isinstance(r, dict)]

    if not roles:
        return ""

    for role in roles:
        role_name = str(role.get("roleName") or "").strip()
        role_alias = str(role.get("roleAliase") or role.get("roleAlias") or "").strip().lower()
        if role_name == "学生" or role_alias == "student":
            rid = str(role.get("id") or "").strip()
            if rid:
                return rid

    return str(roles[0].get("id") or "").strip()


def _parse_oauth_response(resp: requests.Response, *, fallback_role_id: str = "") -> UcloudOAuthSession:
    if resp.status_code != 200:
        detail = ""
        try:
            err_obj = resp.json()
            if isinstance(err_obj, dict):
                detail = str(
                    err_obj.get("error_description")
                    or err_obj.get("msg")
                    or err_obj.get("message")
                    or ""
                ).strip()
        except Exception:
            pass
        raise BuptCasLoginError(
            f"云邮 OAuth 换取令牌失败（HTTP {resp.status_code}"
            + (f"：{detail}" if detail else "")
            + "）"
        )

    try:
        data = resp.json()
    except Exception as exc:
        raise BuptCasLoginError("云邮 OAuth 返回格式异常") from exc

    if not isinstance(data, dict):
        raise BuptCasLoginError("云邮 OAuth 返回数据无效")

    access_token = str(data.get("access_token") or "").strip()
    if not access_token:
        msg = str(
            data.get("error_description") or data.get("msg") or data.get("message") or ""
        ).strip()
        raise BuptCasLoginError(f"云邮未返回访问令牌{f'：{msg}' if msg else ''}")

    refresh_token = str(data.get("refresh_token") or "").strip()
    user_id = str(data.get("user_id") or data.get("userId") or "").strip()
    expires_in = 0
    try:
        expires_in = int(data.get("expires_in") or 0)
    except (TypeError, ValueError):
        expires_in = 0

    return UcloudOAuthSession(
        access_token=access_token,
        refresh_token=refresh_token,
        user_id=user_id,
        role_identity=fallback_role_id,
        authorization=CAS_OAUTH_BASIC,
        expires_in=expires_in,
    )


def refresh_ucloud_token(
    refresh_token: str,
    role_identity: str = "",
    *,
    disable_system_proxy: bool = False,
    session: requests.Session | None = None,
    timeout: int = 15,
) -> UcloudOAuthSession:
    """Refresh an active UCloud OAuth session using refresh_token (+ optional role identity)."""
    token = (refresh_token or "").strip()
    if not token:
        raise BuptCasLoginError("缺少 refresh_token，无法直接刷新会话")

    s = session or _new_session(disable_system_proxy=disable_system_proxy)
    headers = {
        "accept": "application/json, text/plain, */*",
        "authorization": CAS_OAUTH_BASIC,
        "tenant-id": "000000",
        "Referer": "https://ucloud.bupt.edu.cn/",
        "User-Agent": BROWSER_UA,
    }
    form: dict[str, str] = {
        "grant_type": "refresh_token",
        "refresh_token": token,
    }
    if role_identity.strip():
        form["identity"] = role_identity.strip()

    resp = s.post(UCLOUD_OAUTH_TOKEN_URL, headers=headers, data=form, timeout=timeout)
    return _parse_oauth_response(resp, fallback_role_id=role_identity.strip())


def login_ucloud_with_cas(
    username: str,
    password: str,
    *,
    disable_system_proxy: bool = False,
    session: requests.Session | None = None,
    timeout: int = 15,
) -> UcloudOAuthSession:
    """Authenticate against BUPT CAS (auth.bupt.edu.cn) and exchange for UCloud OAuth tokens."""
    user = (username or "").strip()
    pwd = password or ""
    if not user or not pwd:
        raise BuptCasLoginError("请输入完整的北邮学号与统一认证密码", invalid_credentials=True)

    s = session or _new_session(disable_system_proxy=disable_system_proxy)

    # Step 1: Fetch CAS login page, session cookie, and hidden execution token
    page_resp = s.get(
        CAS_LOGIN_URL,
        headers={
            "User-Agent": BROWSER_UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
        timeout=timeout,
    )
    page_html = page_resp.text or ""

    if _CAPTCHA_RE.search(page_html):
        raise BuptCasLoginError(
            "北邮统一认证当前要求图形验证码，请暂时使用 Firefox 浏览器登录后同步",
            needs_captcha=True,
        )

    execution = _extract_execution(page_html)
    if not execution:
        raise BuptCasLoginError("未能从北邮统一认证页面解析登录参数（execution），请稍后重试")

    # Step 2: Submit credentials to CAS and capture 302 Location?ticket=...
    post_resp = s.post(
        CAS_LOGIN_URL,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Referer": CAS_LOGIN_URL,
            "User-Agent": BROWSER_UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
        data={
            "username": user,
            "password": pwd,
            "submit": "登录",
            "type": "username_password",
            "execution": execution,
            "_eventId": "submit",
        },
        allow_redirects=False,
        timeout=timeout,
    )

    location = str(post_resp.headers.get("Location") or post_resp.headers.get("location") or "").strip()
    ticket = ""
    if post_resp.status_code in (301, 302, 303, 307, 308) and location:
        qs = parse_qs(urlparse(location).query)
        vals = qs.get("ticket") or []
        if vals:
            ticket = vals[0].strip()

    if not ticket:
        err_text = _extract_cas_error(post_resp.text or "")
        low = err_text.lower()
        if (
            post_resp.status_code == 401
            or "invalid credentials" in low
            or "用户名或密码" in err_text
            or "密码错误" in err_text
            or "账号或密码" in err_text
        ):
            raise BuptCasLoginError(
                "学号或统一认证密码错误，请在设置中核对后重试",
                invalid_credentials=True,
            )
        if "验证码" in err_text or "captcha" in low or _CAPTCHA_RE.search(post_resp.text or ""):
            raise BuptCasLoginError(
                "北邮统一认证当前要求图形验证码，请暂时使用 Firefox 浏览器登录后同步",
                needs_captcha=True,
            )
        raise BuptCasLoginError(
            f"北邮统一认证登录失败：{err_text or f'未获取到登录票据 (HTTP {post_resp.status_code})'}"
        )

    # Step 3: Exchange CAS ticket for initial UCloud OAuth tokens
    oauth_headers = {
        "accept": "application/json, text/plain, */*",
        "authorization": CAS_OAUTH_BASIC,
        "content-type": "application/x-www-form-urlencoded",
        "tenant-id": "000000",
        "Referer": "https://ucloud.bupt.edu.cn/",
        "User-Agent": BROWSER_UA,
    }
    token_resp = s.post(
        UCLOUD_OAUTH_TOKEN_URL,
        headers=oauth_headers,
        data={"ticket": ticket, "grant_type": "third"},
        timeout=timeout,
    )
    initial_session = _parse_oauth_response(token_resp)

    # Step 4: Query user roles and prefer student identity
    role_identity = ""
    try:
        roles_resp = s.get(
            UCLOUD_USER_ROLES_URL,
            headers={
                "accept": "application/json, text/plain, */*",
                "authorization": CAS_OAUTH_BASIC,
                "Blade-Auth": initial_session.refresh_token or initial_session.access_token,
                "tenant-id": "000000",
                "Referer": "https://ucloud.bupt.edu.cn/",
                "User-Agent": BROWSER_UA,
            },
            timeout=timeout,
        )
        if roles_resp.status_code == 200:
            role_identity = _pick_preferred_role_id(roles_resp.json())
    except Exception:
        role_identity = ""

    # Step 5: Bind role identity via refresh_token to obtain the active portal access_token
    if role_identity and initial_session.refresh_token:
        try:
            bound = refresh_ucloud_token(
                initial_session.refresh_token,
                role_identity,
                disable_system_proxy=disable_system_proxy,
                session=s,
                timeout=timeout,
            )
            if not bound.user_id:
                bound.user_id = initial_session.user_id
            if not bound.refresh_token:
                bound.refresh_token = initial_session.refresh_token
            return bound
        except BuptCasLoginError:
            # Fall back to initial session if role refresh fails unexpectedly
            initial_session.role_identity = role_identity
            return initial_session

    initial_session.role_identity = role_identity
    return initial_session
