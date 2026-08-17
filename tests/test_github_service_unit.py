import os
import unittest
from unittest.mock import Mock, patch

from src.utils.github import GitHubService


class FakeLogger:
    def __init__(self):
        self.errors = []
        self.infos = []

    def error(self, message):
        self.errors.append(message)

    def info(self, message):
        self.infos.append(message)


class GitHubServiceTests(unittest.TestCase):
    def create_service(self):
        logger = FakeLogger()
        with patch.dict(
            os.environ,
            {"GH_TOKEN": "test-token", "GH_REPO": "owner/repo"},
            clear=True,
        ):
            service = GitHubService(logger)
        return service, logger

    def test_reports_permission_error_without_exposing_token(self):
        service, logger = self.create_service()
        response = Mock()
        response.status_code = 403
        response.reason = "Forbidden"
        response.json.return_value = {"message": "Resource not accessible by personal access token"}

        with patch("src.utils.github.requests.get", return_value=response):
            self.assertIsNone(service.get_public_key())

        self.assertIn("403 Forbidden", service.last_error)
        self.assertIn("Secrets 的写权限", service.last_error)
        self.assertNotIn("test-token", service.last_error)
        self.assertEqual(logger.errors[-1], service.last_error)

    def test_accepts_created_and_updated_secret_status_codes(self):
        service, _ = self.create_service()
        public_key_response = Mock()
        public_key_response.status_code = 200
        public_key_response.json.return_value = {
            "key": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
            "key_id": "key-id",
        }
        put_response = Mock()
        put_response.status_code = 204

        with (
            patch("src.utils.github.requests.get", return_value=public_key_response),
            patch("src.utils.github.requests.put", return_value=put_response) as put,
            patch.object(service, "encrypt_secret", return_value={
                "encrypted_value": "encrypted",
                "key_id": "key-id",
            }),
        ):
            self.assertTrue(service.update_secret("MUSIC_U", "cookie-value"))

        self.assertEqual(put.call_args.kwargs["timeout"], 30)
        self.assertEqual(put.call_args.kwargs["json"]["key_id"], "key-id")


if __name__ == "__main__":
    unittest.main()
