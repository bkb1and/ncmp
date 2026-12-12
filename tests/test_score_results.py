import unittest
from unittest.mock import Mock, patch

import main
from src.core.signer import Signer
from src.core.tasks.daily import DailyTask
from src.core.tasks.extra import ExtraTask


class ScoreExitTests(unittest.TestCase):
    def setUp(self):
        self.config = self.enterContext(patch.object(main, "Config"))
        self.enterContext(patch.object(main, "Logger"))
        self.enterContext(patch.object(main.requests, "Session"))
        self.enterContext(patch.object(main, "NotificationService"))
        self.validator = self.enterContext(patch.object(main, "CookieValidator")).return_value
        self.validator.validate.return_value = (True, "ok")
        self.bot = self.enterContext(patch.object(main, "MusicPartnerBot")).return_value

    def test_bad_config(self):
        self.config.side_effect = ValueError("missing")
        self.assertEqual(main.main(), 1)

    def test_expired_cookie(self):
        self.validator.validate.return_value = (False, "expired")
        self.assertEqual(main.main(), 1)
        self.bot.run.assert_not_called()

    def test_failure_or_exception(self):
        self.bot.run.return_value = False
        self.assertEqual(main.main(), 1)
        self.bot.run.side_effect = RuntimeError("offline")
        self.assertEqual(main.main(), 1)

    def test_success(self):
        self.bot.run.return_value = True
        self.assertEqual(main.main(), 0)


def daily_response(completed):
    response = Mock()
    response.json.return_value = {
        "code": 200,
        "data": {"id": "day", "count": 5, "completedCount": completed, "works": []},
    }
    return response


class TaskResultTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        self.config = Mock()
        self.config.get.return_value = False
        self.config.get_wait_time.return_value = 0
        self.daily = DailyTask(self.session, Mock(), self.config)
        self.extra = ExtraTask(self.session, Mock(), self.config)
        self.work = {"id": 1, "name": "song", "authorName": "artist"}

    def test_completed_daily_work_is_not_repeated(self):
        self.session.get.return_value = daily_response(5)
        with patch.object(self.daily, "_process_tasks") as process:
            self.assertEqual(self.daily.complete_daily_tasks(), "day")
            process.assert_not_called()

    def test_recheck_after_scoring(self):
        self.session.get.side_effect = [daily_response(4), daily_response(5)]
        with patch.object(self.daily, "_process_tasks") as process:
            self.assertEqual(self.daily.complete_daily_tasks(), "day")
            process.assert_called_once()

    def test_unconfirmed_or_invalid_daily_work_fails(self):
        self.session.get.return_value = daily_response(4)
        self.assertFalse(self.daily.execute())
        self.session.get.return_value.json.return_value = {"code": 500}
        self.assertFalse(self.daily.execute())

    def test_extra_shortfall_fails_but_replacement_can_succeed(self):
        task = {"work": self.work}
        with patch.object(self.extra, "_get_extra_tasks", return_value=([task, task], 6)), \
                patch.object(self.extra, "_process_single_task") as score:
            score.side_effect = [RuntimeError(), None]
            self.extra.process_extra_tasks("day")
            self.assertEqual(score.call_count, 2)
            score.side_effect = RuntimeError()
            with self.assertRaises(RuntimeError):
                self.extra.process_extra_tasks("day")

    def test_already_completed_extra_work(self):
        with patch.object(self.extra, "_get_extra_tasks", return_value=([{}], 7)), \
                patch.object(self.extra, "_process_single_task") as score:
            self.extra.process_extra_tasks("day")
            score.assert_not_called()

    def test_resource_error_and_bounded_throttling(self):
        self.session.cookies = {"__csrf": "test"}
        signer = Signer(self.session, "day", Mock(), self.config)
        for message, attempts in [("资源状态异常", 1), ("频繁", 3)]:
            self.session.post.reset_mock()
            self.session.post.return_value.json.return_value = {"code": 405, "msg": message}
            with self.assertRaises(RuntimeError):
                signer.sign(self.work, is_extra=True)
            self.assertEqual(self.session.post.call_count, attempts)


if __name__ == "__main__":
    unittest.main()
