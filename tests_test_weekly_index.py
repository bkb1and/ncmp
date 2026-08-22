#!/usr/bin/env python3
from __future__ import annotations

import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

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
