import hashlib
import logging
import re
from typing import Dict, Optional, Tuple

from ..utils.logger import Logger

try:
    from pyncm import GetCurrentSession, SetNewSession
    from pyncm.apis.login import (
        GetCurrentLoginStatus,
        LoginRefreshToken,
        LoginViaCellphone,
    )

    PYNCM_AVAILABLE = True
except ImportError:
    PYNCM_AVAILABLE = False


class AuthService:
    MD5_PATTERN = re.compile(r"^[0-9a-fA-F]{32}$")

    def __init__(self, logger: Logger):
        self.logger = logger
        self.last_error = ""

        if not PYNCM_AVAILABLE:
            self.logger.error("pyncm 库未安装，无法使用登录功能")
            raise ImportError("pyncm 库未安装，请执行 pip install pyncm")

        # pyncm 的 DEBUG 日志会打印 passwordHash。该值与密码等价，不应出现在日志中。
        logging.getLogger("pyncm.api").setLevel(logging.WARNING)

    def _hash_password(self, password: str) -> str:
        """将明文密码转换为 MD5 哈希"""
        return hashlib.md5(password.encode()).hexdigest()

    def _fail(self, message: str) -> Tuple[bool, None]:
        self.last_error = message
        self.logger.error(message)
        return False, None

    def _extract_cookies(self) -> Tuple[bool, Optional[Dict[str, str]]]:
        session = GetCurrentSession()

        # RequestsCookieJar 在同名 Cookie 分属不同 domain 时，直接 get 会抛出
        # CookieConflictError。遍历并使用最后一个值可以兼容服务端刷新后的 Cookie。
        def get_cookie(name: str) -> Optional[str]:
            values = [
                cookie.value
                for cookie in session.cookies
                if getattr(cookie, "name", None) == name
            ]
            if values:
                return values[-1]
            try:
                return session.cookies.get(name)
            except Exception:
                return None

        music_u_cookie = get_cookie("MUSIC_U")
        csrf_cookie = get_cookie("__csrf")

        if not music_u_cookie:
            return self._fail("未能从登录会话中获取 MUSIC_U Cookie")
        if not csrf_cookie:
            return self._fail("未能从登录会话中获取 __csrf Cookie")

        self.last_error = ""
        return True, {
            "Cookie_MUSIC_U": music_u_cookie,
            "Cookie___csrf": csrf_cookie,
        }

    def refresh_cookie(
        self, music_u: str, csrf: str
    ) -> Tuple[bool, Optional[Dict[str, str]]]:
        """使用现有登录态刷新令牌，并返回刷新后的 Cookie。"""
        if not music_u or not csrf:
            return self._fail("缺少 MUSIC_U 或 CSRF，无法使用现有登录态刷新")

        try:
            self.logger.info("尝试使用现有 Cookie 刷新登录令牌")
            SetNewSession()
            session = GetCurrentSession()
            session.cookies.update({"MUSIC_U": music_u, "__csrf": csrf})
            session.csrf_token = csrf

            # 刷新前后都验证账号状态，避免把已失效 Cookie 重新写回 Secrets。
            login_status = GetCurrentLoginStatus()
            if login_status.get("code") != 200 or not login_status.get("profile"):
                return self._fail("现有 Cookie 已失效，无法刷新登录令牌")

            result = LoginRefreshToken()
            if result.get("code") != 200:
                error_msg = result.get("message") or result.get("msg") or "未知错误"
                return self._fail(f"刷新登录令牌失败: {error_msg}")

            refreshed_status = GetCurrentLoginStatus()
            if (
                refreshed_status.get("code") != 200
                or not refreshed_status.get("profile")
            ):
                return self._fail("登录令牌刷新后账号状态验证失败")

            success, cookies = self._extract_cookies()
            if success:
                self.logger.info("现有 Cookie 的登录令牌刷新成功")
            return success, cookies
        except Exception as exc:
            return self._fail(f"使用现有 Cookie 刷新失败: {exc}")

    def login(
        self,
        phone: str,
        password: str = None,
        md5_password: str = None,
    ) -> Tuple[bool, Optional[Dict[str, str]]]:
        """
        通过手机号和密码登录获取 Cookie

        Args:
            phone: 手机号
            password: 明文密码（与md5_password二选一）
            md5_password: MD5加密后的密码（与password二选一）

        Returns:
            (成功状态, Cookie字典)
        """
        phone = (phone or "").strip()
        if not phone:
            return self._fail("未提供手机号，无法登录")

        candidates = []
        invalid_md5 = False

        if md5_password:
            normalized_md5 = md5_password.strip()
            if self.MD5_PATTERN.fullmatch(normalized_md5):
                candidates.append(("NETEASE_MD5_PASSWORD", normalized_md5.lower()))
            else:
                invalid_md5 = True
                self.logger.warning(
                    "NETEASE_MD5_PASSWORD 格式无效：必须是当前密码的 32 位十六进制 MD5，且不能带引号"
                )

        if password:
            password_hash = self._hash_password(password)
            if all(candidate_hash != password_hash for _, candidate_hash in candidates):
                candidates.append(("NETEASE_PASSWORD", password_hash))

        if not candidates:
            if invalid_md5:
                return self._fail("NETEASE_MD5_PASSWORD 格式无效，且未提供明文密码作为回退")
            return self._fail("未提供密码，无法登录")

        masked_phone = (
            f"{phone[:3]}****{phone[-4:]}" if len(phone) >= 7 else "****"
        )

        errors = []
        for source, password_hash in candidates:
            try:
                self.logger.info(
                    f"尝试使用 {source} 登录网易云账号: {masked_phone}"
                )
                SetNewSession()
                result = LoginViaCellphone(
                    phone, passwordHash=password_hash, ctcode=86
                )
                if result.get("code") != 200:
                    error_msg = result.get("message") or result.get("msg") or "未知错误"
                    errors.append(f"{source}: {error_msg}")
                    continue

                success, cookies = self._extract_cookies()
                if success:
                    self.logger.info("密码登录成功并获取新 Cookie")
                    return True, cookies
                errors.append(f"{source}: {self.last_error}")
            except Exception as exc:
                errors.append(f"{source}: {exc}")

        return self._fail("密码登录失败（" + "；".join(errors) + "）")
