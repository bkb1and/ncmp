import importlib
import os
import unittest
from unittest.mock import Mock, patch

import requests

import src.utils.auth as auth_module
from src.core.tasks.cookie_refresh import CookieRefreshTask
from src.utils.auth import AuthService


class FakeLogger:
    def debug(self, message):
        pass

    def info(self, message):
        pass

    def warning(self, message):
        pass

    def error(self, message):
        pass


class FakeAuthService:
    def __init__(self, refresh_result, login_result=(False, None)):
        self.refresh_result = refresh_result
        self.login_result = login_result
        self.last_error = "模拟认证失败"
        self.login_calls = []

    def refresh_cookie(self, music_u, csrf):
        return self.refresh_result

    def login(self, **kwargs):
        self.login_calls.append(kwargs)
        return self.login_result


class FakeGitHubService:
    def __init__(self, result=True):
        self.result = result
        self.cookies = None

    def update_cookies(self, cookies):
        self.cookies = cookies
        return self.result


class AuthServiceTests(unittest.TestCase):
    def setUp(self):
        self.logger = FakeLogger()
        self.session = Mock()
        self.session.cookies = requests.cookies.RequestsCookieJar()

    def create_service(self):
        with patch.object(auth_module, "PYNCM_AVAILABLE", True):
            return AuthService(self.logger)

    def test_refreshes_existing_cookie_and_returns_rotated_values(self):
        service = self.create_service()

        def refresh_token():
            self.session.cookies.set("MUSIC_U", "new-music-u")
            self.session.cookies.set("__csrf", "new-csrf")
            return {"code": 200}

        with (
            patch.object(
                auth_module, "SetNewSession", create=True
            ) as set_new_session,
            patch.object(
                auth_module,
                "GetCurrentSession",
                return_value=self.session,
                create=True,
            ),
            patch.object(
                auth_module,
                "GetCurrentLoginStatus",
                side_effect=[
                    {"code": 200, "profile": {"userId": 1}},
                    {"code": 200, "profile": {"userId": 1}},
                ],
                create=True,
            ),
            patch.object(
                auth_module, "LoginRefreshToken", side_effect=refresh_token, create=True
            ),
        ):
            success, cookies = service.refresh_cookie("old-music-u", "old-csrf")

        self.assertTrue(success)
        self.assertEqual(cookies["Cookie_MUSIC_U"], "new-music-u")
        self.assertEqual(cookies["Cookie___csrf"], "new-csrf")
        set_new_session.assert_called_once_with()

    def test_rejects_invalid_md5_without_calling_login_api(self):
        service = self.create_service()

        with patch.object(
            auth_module, "LoginViaCellphone", create=True
        ) as login_api:
            success, cookies = service.login("18800000000", md5_password="not-md5")

        self.assertFalse(success)
        self.assertIsNone(cookies)
        self.assertIn("格式无效", service.last_error)
        login_api.assert_not_called()


class CookieRefreshTaskTests(unittest.TestCase):
    def setUp(self):
        self.logger = FakeLogger()
        self.cookies = {
            "Cookie_MUSIC_U": "new-music-u",
            "Cookie___csrf": "new-csrf",
        }

    def test_uses_cookie_refresh_without_password_login(self):
        auth = FakeAuthService((True, self.cookies))
        github = FakeGitHubService()
        task = CookieRefreshTask(
            self.logger, auth_service=auth, github_service=github
        )

        with patch.dict(
            os.environ, {"MUSIC_U": "old-music-u", "CSRF": "old-csrf"}, clear=True
        ):
            success = task.execute()

        self.assertTrue(success)
        self.assertEqual(auth.login_calls, [])
        self.assertEqual(
            github.cookies, {"MUSIC_U": "new-music-u", "CSRF": "new-csrf"}
        )

    def test_falls_back_to_password_login(self):
        auth = FakeAuthService((False, None), (True, self.cookies))
        github = FakeGitHubService()
        task = CookieRefreshTask(
            self.logger, auth_service=auth, github_service=github
        )

        with patch.dict(
            os.environ,
            {
                "MUSIC_U": "expired-music-u",
                "CSRF": "expired-csrf",
                "NETEASE_PHONE": "18800000000",
                "NETEASE_MD5_PASSWORD": "0" * 32,
            },
            clear=True,
        ):
            success = task.execute()

        self.assertTrue(success)
        self.assertEqual(len(auth.login_calls), 1)
        self.assertEqual(auth.login_calls[0]["md5_password"], "0" * 32)


class RefreshCookieEntrypointTests(unittest.TestCase):
    def test_failed_task_returns_nonzero_exit_code(self):
        entrypoint = importlib.import_module("refresh_cookie")
        task = Mock()
        task.execute.return_value = False

        with (
            patch.object(entrypoint, "Config", return_value=Mock()),
            patch.object(entrypoint, "Logger", return_value=FakeLogger()),
            patch.object(entrypoint, "NotificationService", return_value=Mock()),
            patch.object(entrypoint, "CookieRefreshTask", return_value=task),
        ):
            self.assertEqual(entrypoint.main(), 1)


if __name__ == "__main__":
    unittest.main()
