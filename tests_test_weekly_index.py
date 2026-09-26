#!/usr/bin/env python3
from __future__ import annotations

import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import ncmsort
import netease_export
import weekly_index

BEIJING = timezone(timedelta(hours=8))


class LikedPlaylistTests(unittest.TestCase):
    def test_prefers_special_type_five(self) -> None:
        playlists = [
            playlist(1, "日常", special_type=0, uid=11),
            playlist(2, "别人喜欢的音乐", special_type=5, uid=99),
            playlist(3, "rrrepeat111喜欢的音乐", special_type=5, uid=11),
        ]
        liked = netease_export.find_liked_playlist(playlists, uid=11)
        self.assertEqual(liked["id"], 3)

    def test_falls_back_to_owned_liked_name(self) -> None:
        playlists = [
            playlist(8, "收藏", special_type=0, uid=11),
            playlist(9, "rrrepeat111喜欢的音乐", special_type=0, uid=11),
        ]
        liked = netease_export.find_liked_playlist(playlists, uid=11)
        self.assertEqual(liked["id"], 9)

    def test_accepts_string_special_type(self) -> None:
        playlists = [playlist(4, "我喜欢的音乐", special_type="5", uid=11)]
        liked = netease_export.find_liked_playlist(playlists, uid=11)
        self.assertEqual(liked["id"], 4)

    def test_missing_liked_playlist_raises(self) -> None:
        playlists = [playlist(1, "日常", special_type=0, uid=11)]
        with self.assertRaises(SystemExit):
            netease_export.find_liked_playlist(playlists, uid=11)


class CookieEnvTests(unittest.TestCase):
    def test_accepts_ncmp_secret_names(self) -> None:
        env = {
            "MUSIC_U": "ncmp-music-u",
            "CSRF": "ncmp-csrf",
        }
        with patch.dict(os.environ, env, clear=False):
            for key in ("NETEASE_MUSIC_U", "NETEASE_CSRF", "NETEASE_COOKIE"):
                os.environ.pop(key, None)
            cookies = netease_export.load_cookies(cookie=None, cookie_file=Path("missing.json"))
        self.assertEqual(cookies["MUSIC_U"], "ncmp-music-u")
        self.assertEqual(cookies["__csrf"], "ncmp-csrf")

    def test_prefers_netease_prefixed_names(self) -> None:
        env = {
            "MUSIC_U": "ncmp-music-u",
            "CSRF": "ncmp-csrf",
            "NETEASE_MUSIC_U": "local-music-u",
            "NETEASE_CSRF": "local-csrf",
        }
        with patch.dict(os.environ, env, clear=False):
            cookies = netease_export.load_cookies(cookie=None, cookie_file=Path("missing.json"))
        self.assertEqual(cookies["MUSIC_U"], "local-music-u")
        self.assertEqual(cookies["__csrf"], "local-csrf")


class StdioTests(unittest.TestCase):
    def test_configure_stdio_accepts_chinese(self) -> None:
        weekly_index.configure_stdio()
        weekly_index.configure_stdio()
        encoding = getattr(sys.stdout, "encoding", "") or ""
        self.assertTrue(encoding.lower().replace("-", "").startswith("utf8"))


class PreviousIndexTests(unittest.TestCase):
    def test_selects_older_weekly_indexes_only(self) -> None:
        playlists = [
            {"id": 1, "name": "Index 2026-W33", "creator": {"userId": 11}},
            {"id": 2, "name": "Index 2026-W34", "creator": {"userId": 11}},
            {"id": 3, "name": "Index 2026-W34 extra", "creator": {"userId": 11}},
            {"id": 4, "name": "我喜欢的音乐", "specialType": 5, "creator": {"userId": 11}},
            {"id": 5, "name": "Index 2026-W30", "creator": {"userId": 99}},
            {"id": 6, "name": "日常", "creator": {"userId": 11}},
        ]
        selected = weekly_index.select_previous_index_playlists(
            playlists,
            uid=11,
            prefix="Index",
            keep_id=2,
        )
        self.assertEqual([item["id"] for item in selected], [1])

    def test_index_prefix_requires_week_suffix(self) -> None:
        self.assertEqual(weekly_index.index_name_prefix("Index 2026-W34"), "Index")
        self.assertIsNone(weekly_index.index_name_prefix("Index"))


class NameLengthSortTests(unittest.TestCase):
    def test_equal_width_prefers_fewer_characters(self) -> None:
        shorter = ncmsort.name_length_sort_key(50, "DAWN", 2)
        longer = ncmsort.name_length_sort_key(50, "Battery", 1)
        self.assertLess(shorter, longer)

    def test_ui_font_measures_han_wider_than_narrow_latin(self) -> None:
        if sys.platform != "win32" or ncmsort.resolve_ui_font_path() is None:
            self.skipTest("Microsoft YaHei is not installed")
        metric = ncmsort.build_name_metric("display", None, 16, False)
        self.addCleanup(metric.close)
        self.assertGreater(metric.measure("乖"), metric.measure("I"))
        self.assertAlmostEqual(metric.measure("W"), metric.measure("乖"), delta=2)

    def test_format_characters_do_not_add_width(self) -> None:
        if sys.platform != "win32" or ncmsort.resolve_ui_font_path() is None:
            self.skipTest("Microsoft YaHei is not installed")
        metric = ncmsort.build_name_metric("display", None, 16, False)
        self.addCleanup(metric.close)
        self.assertEqual(metric.measure("AB"), metric.measure("A\u00adB"))

    def test_stacked_marks_do_not_make_a_title_longest(self) -> None:
        if sys.platform != "win32" or ncmsort.resolve_ui_font_path() is None:
            self.skipTest("Microsoft YaHei is not installed")
        metric = ncmsort.build_name_metric("display", None, 16, False)
        self.addCleanup(metric.close)
        decorative = "v" + ("\u0301" * 40) + "O" + ("\u0321" * 40)
        # One layer may extend horizontally. Repeating the same vertical stack
        # must not add another character's advance for each combining mark.
        self.assertAlmostEqual(metric.measure(decorative), metric.measure("v\u0301O\u0321"), delta=0.01)
        zalgo = (
            "(̸̢̛̼̞̭͋ͅ)̸͚̰͛̔̾̀̿͒͂v̴̢͚͚͎ȯ̶̞̮͖̑̈́OOOOOOOooo☼⃝☼⃝◉"
            "࿃ूੂ࿃ूੂੂ ʅ͡͡͡͡͡͡͡͡͡͡͡()ʃ͡͡͡͡͡͡͡͡͡͡"
        )
        ordinary = "Close to the Edge (I. The Solid Time of Change)"
        self.assertLess(metric.measure(zalgo), metric.measure(ordinary))


class WeeklyIndexNameTests(unittest.TestCase):
    def test_uses_beijing_iso_week(self) -> None:
        now = datetime(2026, 8, 24, 10, 0, tzinfo=BEIJING)
        self.assertEqual(weekly_index.default_index_name(now), "Index 2026-W35")

    def test_custom_prefix(self) -> None:
        now = datetime(2026, 1, 5, tzinfo=BEIJING)
        self.assertEqual(weekly_index.default_index_name(now, prefix="公开索引"), "公开索引 2026-W02")


def playlist(playlist_id: int, name: str, special_type: int | str, uid: int) -> dict:
    return {
        "id": playlist_id,
        "name": name,
        "specialType": special_type,
        "creator": {"userId": uid},
    }


if __name__ == "__main__":
    unittest.main()
