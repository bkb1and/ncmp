import os
from typing import Optional

from ...utils.auth import AuthService
from ...utils.github import GitHubService
from ...utils.logger import Logger
from ...utils.notification import NotificationService


class CookieRefreshTask:
    def __init__(
        self,
        logger: Logger,
        notifier: Optional[NotificationService] = None,
        auth_service: Optional[AuthService] = None,
        github_service: Optional[GitHubService] = None,
    ):
        self.logger = logger
        self.notifier = notifier
        self.auth_service = auth_service or AuthService(logger)
        self.github_service = github_service or GitHubService(logger)

    def _notify(self, subject: str, content: str) -> None:
        if self.notifier:
            self.notifier.send_notification(subject, content)

    def execute(self) -> bool:
        """执行Cookie刷新任务"""
        try:
            self.logger.info("开始执行Cookie刷新任务")

            # 优先使用现有登录态续期，避免每周重新进行容易触发风控的密码登录。
            music_u = os.environ.get("MUSIC_U")
            csrf = os.environ.get("CSRF")
            phone = os.environ.get("NETEASE_PHONE")
            password = os.environ.get("NETEASE_PASSWORD")
            md5_password = os.environ.get("NETEASE_MD5_PASSWORD")

            success = False
            cookies = None
            refresh_error = ""

            if music_u and csrf:
                success, cookies = self.auth_service.refresh_cookie(music_u, csrf)
                refresh_error = self.auth_service.last_error
            else:
                refresh_error = "未同时配置 MUSIC_U 和 CSRF"
                self.logger.warning(f"{refresh_error}，跳过现有登录态刷新")

            if not success:
                self.logger.warning("现有登录态刷新不可用，回退到手机号密码登录")

                if not phone:
                    message = "未设置 NETEASE_PHONE，无法执行密码登录回退"
                    self.logger.error(message)
                    self._notify(
                        "网易云音乐合伙人 - Cookie刷新失败",
                        f"{refresh_error}\n{message}",
                    )
                    return False

                if not md5_password and not password:
                    message = (
                        "未设置 NETEASE_MD5_PASSWORD 或 NETEASE_PASSWORD，"
                        "无法执行密码登录回退"
                    )
                    self.logger.error(message)
                    self._notify(
                        "网易云音乐合伙人 - Cookie刷新失败",
                        f"{refresh_error}\n{message}",
                    )
                    return False

                success, cookies = self.auth_service.login(
                    phone=phone,
                    password=password,
                    md5_password=md5_password,
                )

            if not success or not cookies:
                login_error = self.auth_service.last_error or "未知登录错误"
                self.logger.error("无法获取可用的新 Cookie")
                self._notify(
                    "网易云音乐合伙人 - Cookie刷新失败",
                    (
                        f"现有登录态刷新失败: {refresh_error}\n"
                        f"密码登录回退失败: {login_error}\n"
                        "请确认密码最近是否变更；NETEASE_MD5_PASSWORD 必须是"
                        "当前密码的 32 位十六进制 MD5，且不能带引号或空格。"
                    ),
                )
                return False

            # 更新GitHub Secrets
            secrets_to_update = {
                "MUSIC_U": cookies.get("Cookie_MUSIC_U", ""),
                "CSRF": cookies.get("Cookie___csrf", ""),
            }

            update_success = self.github_service.update_cookies(secrets_to_update)

            if update_success:
                self.logger.info("成功更新GitHub Secrets中的Cookie")
                self._notify(
                    "网易云音乐合伙人 - Cookie更新成功",
                    "已成功刷新登录态并更新 GitHub Secrets 中的 Cookie",
                )
                return True

            self.logger.error("更新GitHub Secrets失败")
            github_error = getattr(
                self.github_service, "last_error", "至少一个 GitHub Secret 更新失败"
            )
            self._notify(
                "网易云音乐合伙人 - Cookie更新失败",
                f"登录态刷新成功，但更新 GitHub Secrets 时失败:\n{github_error}",
            )
            return False

        except Exception as exc:
            error_message = f"Cookie刷新任务执行异常: {exc}"
            self.logger.error(error_message)
            self._notify("网易云音乐合伙人 - Cookie刷新异常", error_message)
            return False
