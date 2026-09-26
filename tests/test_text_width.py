from __future__ import annotations

import contextlib
import io
import json
import math
import os
import sys
import tempfile
import unittest
import unicodedata
from pathlib import Path
from unittest.mock import patch

import ncmsort
from src.utils.text_width import WindowsTextWidth


KOREAN_TITLE = "봄: 별은 노래한다 (Constellation’s Song)"
DECORATIVE_TITLE = (
    "(̸̢̛̼̞̭͋ͅ)̸͚̰͛̔̾̀̿͒͂v̴̢͚͚͎ȯ̶̞̮͖̑̈́OOOOOOOooo☼⃝☼⃝◉࿃ूੂ࿃ूੂੂ "
    "ʅ͡͡͡͡͡͡͡͡͡͡͡()ʃ͡͡͡͡͡͡͡͡͡͡ ꐑ(ఠీੂȯ̶̞̮͖̑̈́̿)̸̳̥̰̜̥̺̐ͅ࿃ूੂ✧⃛✧⃛)̴͎̜͍̱̋̌͋̓̾̚͜ "
    "̷̨̢̥̅͝ͅ(̸̢̛̼̞̭͋ͅ)̸͚̰͛̔̾̀̿͒͂:̴͓̞̑̌̂̆̊͋̀:̸͎̟̯̂̓̌:̶̢͙͙͕̠̩͆(̷̮͍͚̫͚͂̍̒̋̕)̵̳̗̊̍̽́ "
    "̵͍̪̲̀̍ ̴̤̚ ̴̹̙͙̻̓̉̚͝ ̟̞̝̜̙̘̗̖҉̵̴̨̧̢̡̼̻̺̹̳̲̱̰̯̮̭̬̫̪̩"
)


class DisplayTextTests(unittest.TestCase):
    def test_preserves_shaping_characters(self):
        for title in (DECORATIVE_TITLE, "👩\u200d👧", "☀\ufe0f", "क्\u200dष", "☼\u20dd"):
            self.assertEqual(ncmsort.prepare_display_text(title), unicodedata.normalize("NFC", title))

    def test_titles_are_single_line(self):
        self.assertEqual(ncmsort.prepare_display_text(" A\nB\tC\u2028D\x00 "), "A B C D")

    def test_no_silent_cell_width_substitution(self):
        with patch.object(ncmsort.sys, "platform", "linux"):
            with self.assertRaisesRegex(SystemExit, "requires Windows"):
                ncmsort.build_name_metric("display", None, 16, False)
        with ncmsort.build_name_metric("chars", None, 16, False) as metric:
            self.assertEqual(metric.measure("abc"), 3)

    def test_invalid_font_size(self):
        with self.assertRaisesRegex(SystemExit, "greater than 0"):
            ncmsort.build_name_metric("display", None, 0, False)


@unittest.skipUnless(sys.platform == "win32", "Windows DirectWrite integration tests")
class NativeWidthTests(unittest.TestCase):
    def setUp(self):
        self.metric = ncmsort.build_name_metric("display", None, 16, False)
        self.addCleanup(self.metric.close)

    def test_korean_uses_real_fallback_glyphs(self):
        font_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        if not (font_dir / "malgun.ttf").exists():
            self.skipTest("Malgun Gothic is not installed")
        with WindowsTextWidth("Malgun Gothic", 16) as korean:
            # Spaces still use the primary font; compare Korean-only runs.
            for text in ("봄", "별은노래한다"):
                self.assertAlmostEqual(self.metric.measure(text), korean.measure(text), delta=0.05)

    def test_canonical_hangul_equivalence(self):
        self.assertEqual(
            self.metric.measure(KOREAN_TITLE),
            self.metric.measure(unicodedata.normalize("NFD", KOREAN_TITLE)),
        )

    def test_vertical_stacks_do_not_accumulate_advances(self):
        self.assertAlmostEqual(
            self.metric.measure("v\u0301O\u0321"),
            self.metric.measure("v" + "\u0301" * 40 + "O" + "\u0321" * 40),
            delta=0.05,
        )

    def test_enclosing_decoration_has_real_horizontal_extent(self):
        self.assertGreater(self.metric.measure("☼\u20dd"), self.metric.measure("☼"))

    def test_emoji_joiner_is_shaped_as_a_sequence(self):
        self.assertLess(self.metric.measure("👩\u200d👧"), self.metric.measure("👩👧"))

    def test_supplementary_characters_do_not_truncate_following_text(self):
        # Passing len(text) instead of the UTF-16 unit count truncates the final W.
        self.assertGreater(self.metric.measure("😀W"), self.metric.measure("😀") + 10)

    def test_full_decorative_title_is_not_measured_per_codepoint(self):
        width = self.metric.measure(DECORATIVE_TITLE)
        self.assertTrue(math.isfinite(width))
        self.assertGreater(width, self.metric.measure(KOREAN_TITLE))
        self.assertLess(width, self.metric.measure("W" * (len(DECORATIVE_TITLE) // 4)))

    def test_empty_and_invisible_titles(self):
        for text in ("", "  ", "\u200b", "\u200d"):
            self.assertEqual(self.metric.measure(text), 0)

    def test_ignore_spaces_preserves_clusters(self):
        with ncmsort.build_name_metric("display", None, 16, True) as metric:
            self.assertEqual(metric.measure("A 👩\u200d👧 B"), self.metric.measure("A👩\u200d👧B"))

    def test_font_size_scales_visual_width(self):
        with WindowsTextWidth(font_size=32) as larger:
            for text in (KOREAN_TITLE, DECORATIVE_TITLE):
                self.assertAlmostEqual(larger.measure(text), self.metric.measure(text) * 2, delta=0.05)

    def test_unknown_font_is_reported(self):
        with self.assertRaisesRegex(OSError, "not installed"):
            WindowsTextWidth("ncmp nonexistent font 123456")

    def test_close_is_idempotent(self):
        with WindowsTextWidth() as metric:
            self.assertGreater(metric.measure("abc"), 0)
        metric.close()
        with self.assertRaisesRegex(RuntimeError, "closed"):
            metric.measure("abc")

    def test_local_sort_preserves_titles_and_records_visual_widths(self):
        titles = [DECORATIVE_TITLE, KOREAN_TITLE, "W", "I", "👩\u200d👧"]
        tracks = [{"id": i, "name": name} for i, name in enumerate(titles)]
        with tempfile.TemporaryDirectory() as directory:
            source, target = Path(directory) / "input.json", Path(directory) / "sorted.json"
            source.write_text(json.dumps(tracks, ensure_ascii=False), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                result = ncmsort.main([str(source), "--rule", "name-length", "-o", str(target), "--preview", "0"])
            self.assertEqual(result, 0)
            output = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual({row["id"]: row["name"] for row in output}, dict(enumerate(titles)))
        self.assertEqual([row["_sort_position"] for row in output], list(range(1, len(titles) + 1)))
        widths = [self.metric.measure(row["name"]) for row in output]
        self.assertEqual(widths, sorted(widths))
        for row, width in zip(output, widths):
            self.assertEqual(row["_sort_metric"], "display_ink_width_px")
            self.assertEqual(row["_sort_value"], round(width, 3))


if __name__ == "__main__":
    unittest.main()
