#!/usr/bin/env python3
"""Sort NetEase Cloud Music playlist exports locally.

The script intentionally works on local JSON/CSV files first. A later adapter
can plug in NetEase login/read/write behavior without changing the sort rules.
"""

from __future__ import annotations

import argparse
import colorsys
import csv
import math
import io
import json
import os
import random
import secrets
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable


RAINBOW_FAMILIES = (
    ("red", (345.0, 360.0), (0.0, 15.0)),
    ("orange", (15.0, 45.0)),
    ("yellow", (45.0, 75.0)),
    ("green", (75.0, 160.0)),
    ("cyan", (160.0, 200.0)),
    ("blue", (200.0, 260.0)),
    ("purple", (260.0, 310.0)),
    ("magenta", (310.0, 345.0)),
)
COLOR_FAMILY_ORDER = (
    "black",
    "gray",
    "white",
    "beige",
    "brown",
    "red",
    "coral",
    "orange",
    "gold",
    "yellow",
    "yellow-green",
    "green",
    "teal",
    "cyan",
    "sky-blue",
    "blue",
    "indigo",
    "purple",
    "magenta",
    "pink",
    "multi",
    "unknown",
)
COLOR_FAMILY_INDEX = {name: index for index, name in enumerate(COLOR_FAMILY_ORDER)}
WORKSPACE_DIR = Path(__file__).resolve().parent


@dataclass(frozen=True)
class TrackView:
    raw: dict[str, Any]
    index: int
    track_id: str
    name: str
    album_name: str
    album_art_url: str
    album_color: str


@dataclass(frozen=True)
class ColorAnalysis:
    hex_color: str
    family: str
    lightness: float
    chroma: float
    hue: float
    saturation: float
    value: float
    source: str = ""
    confidence: float = 1.0
    palette: tuple[dict[str, Any], ...] = field(default_factory=tuple)

    @property
    def family_index(self) -> int:
        return COLOR_FAMILY_INDEX.get(self.family, COLOR_FAMILY_INDEX["unknown"])

    def sort_key(self, original_index: int) -> tuple[Any, ...]:
        if self.family in ("multi", "unknown"):
            return (
                self.family_index,
                self.hex_color,
                original_index,
            )
        if self.family in ("black", "gray", "white"):
            return (
                self.family_index,
                self.lightness,
                -self.chroma,
                original_index,
            )
        return (
            self.family_index,
            self.lightness,
            hue_position_in_family(self.family, self.hue),
            -self.chroma,
            original_index,
        )

    def metadata(self) -> dict[str, Any]:
        data = {
            "hex": self.hex_color,
            "family": self.family,
            "lightness": round(self.lightness, 4),
            "chroma": round(self.chroma, 4),
            "hue": round(self.hue, 2),
            "saturation": round(self.saturation, 4),
            "value": round(self.value, 4),
            "source": self.source,
            "confidence": round(self.confidence, 4),
        }
        if self.palette:
            data["palette"] = list(self.palette)
        return data

    def cache_payload(self) -> dict[str, Any]:
        return self.metadata()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Sort a NetEase Cloud Music playlist export without writing back."
    )
    parser.add_argument("input", type=Path, help="Input JSON or CSV playlist export.")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=WORKSPACE_DIR / "sorted_playlist.json",
        help="Output path. Use .json or .csv. Default: workspace sorted_playlist.json",
    )
    parser.add_argument(
        "--rule",
        choices=("name-length", "album-color", "shuffle"),
        required=True,
        help="Sorting rule.",
    )
    parser.add_argument(
        "--shuffle-seed",
        help=(
            "Optional seed for --rule shuffle. Use the same seed to reproduce "
            "the same randomized order. Default: generate a new random seed."
        ),
    )
    parser.add_argument(
        "--fetch-colors",
        action="store_true",
        help="Fetch album covers and extract dominant colors when album_color is absent.",
    )
    parser.add_argument(
        "--color-cache",
        type=Path,
        default=WORKSPACE_DIR / ".album_color_cache.json",
        help="JSON file used to read/write album cover color cache. Default: workspace .album_color_cache.json",
    )
    parser.add_argument(
        "--ignore-spaces",
        action="store_true",
        help="Ignore whitespace when calculating name length.",
    )
    parser.add_argument(
        "--length-metric",
        choices=("display", "chars"),
        default="display",
        help="Metric for --rule name-length. display measures rendered text width; chars uses character count. Default: display.",
    )
    font_options = parser.add_mutually_exclusive_group()
    font_options.add_argument(
        "--font-file",
        type=Path,
        help="Use a single font file via Pillow (approximate; no system font fallback).",
    )
    font_options.add_argument(
        "--font-family",
        help="Installed Windows font family for native text layout. Default: Microsoft YaHei.",
    )
    parser.add_argument(
        "--font-size",
        type=int,
        default=16,
        help="Font size used by --length-metric display. Default: 16.",
    )
    parser.add_argument(
        "--preview",
        type=int,
        default=20,
        help="Print the first N sorted rows. Default: 20.",
    )
    args = parser.parse_args(argv)

    tracks = load_tracks(args.input)
    views = [to_track_view(track, i) for i, track in enumerate(tracks)]

    color_cache = load_color_cache(args.color_cache)
    changed_cache = False

    if args.rule == "name-length":
        with build_name_metric(
            metric=args.length_metric,
            font_file=args.font_file,
            font_size=args.font_size,
            ignore_spaces=args.ignore_spaces,
            font_family=args.font_family,
        ) as name_metric:
            sort_values = {item.index: name_metric.measure(item.name) for item in views}
            metric_name = name_metric.metadata_name
        sorted_views = sorted(
            views,
            key=lambda item: name_length_sort_key(
                sort_values[item.index],
                item.name,
                item.index,
            ),
        )
    elif args.rule == "album-color":
        resolver = ColorResolver(
            cache=color_cache,
            fetch_missing=args.fetch_colors,
        )
        color_analyses = {item.index: resolver.resolve(item) for item in views}
        sorted_views = sorted(
            views,
            key=lambda item: album_color_sort_key(item, color_analyses[item.index]),
        )
        changed_cache = resolver.changed
        sort_values = {index: analysis.metadata() for index, analysis in color_analyses.items()}
        metric_name = "album_color_perceptual"
    else:
        shuffle_seed = args.shuffle_seed or secrets.token_hex(16)
        sorted_views = shuffled_track_views(views, shuffle_seed)
        sort_values = {
            item.index: {
                "seed": shuffle_seed,
                "random_rank": position,
            }
            for position, item in enumerate(sorted_views, 1)
        }
        metric_name = "shuffle"

    output_tracks = [
        with_sort_metadata(
            view.raw,
            position,
            sort_metric=metric_name,
            sort_value=sort_values.get(view.index),
        )
        for position, view in enumerate(sorted_views, 1)
    ]
    save_tracks(args.output, output_tracks)

    if changed_cache:
        save_color_cache(args.color_cache, color_cache)

    print_preview(
        sorted_views,
        args.rule,
        args.preview,
        metric_label=lambda view: preview_metric_label(metric_name, sort_values.get(view.index)),
    )
    print(f"\nWrote {len(sorted_views)} tracks to {args.output}")
    if args.rule == "album-color" and not args.fetch_colors:
        print("Tip: use --fetch-colors to derive album_color from album cover URLs.")
    if args.rule == "shuffle":
        print(f"Shuffle seed: {sort_values[sorted_views[0].index]['seed'] if sorted_views else args.shuffle_seed}")
    return 0


def load_tracks(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise SystemExit(f"Input file does not exist: {path}")

    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return ensure_dict_items(data)
        if isinstance(data, dict):
            for key in ("tracks", "songs", "playlist"):
                value = data.get(key)
                if isinstance(value, list):
                    return ensure_dict_items(value)
            if isinstance(data.get("playlist"), dict) and isinstance(data["playlist"].get("tracks"), list):
                return ensure_dict_items(data["playlist"]["tracks"])
        raise SystemExit("JSON input must be a list or contain tracks/songs/playlist.tracks.")

    if path.suffix.lower() == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as fp:
            return [dict(row) for row in csv.DictReader(fp)]

    raise SystemExit("Unsupported input format. Use .json or .csv.")


def ensure_dict_items(items: Iterable[Any]) -> list[dict[str, Any]]:
    tracks: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise SystemExit(f"Track at index {index} is not an object.")
        tracks.append(item)
    return tracks


def save_tracks(path: Path, tracks: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix.lower() == ".csv":
        fieldnames = collect_fieldnames(tracks)
        with path.open("w", encoding="utf-8-sig", newline="") as fp:
            writer = csv.DictWriter(fp, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(flatten_track_for_csv(track) for track in tracks)
        return

    path.write_text(json.dumps(tracks, ensure_ascii=False, indent=2), encoding="utf-8")


def collect_fieldnames(tracks: list[dict[str, Any]]) -> list[str]:
    preferred = [
        "_sort_position",
        "id",
        "name",
        "title",
        "album_name",
        "album_color",
        "album_art_url",
        "artist",
    ]
    seen = set(preferred)
    names = list(preferred)
    for track in tracks:
        flat = flatten_track_for_csv(track)
        for key in flat:
            if key not in seen:
                seen.add(key)
                names.append(key)
    return names


def flatten_track_for_csv(track: dict[str, Any]) -> dict[str, Any]:
    flat = dict(track)
    album = pick_album(track)
    if album:
        flat.setdefault("album_name", pick_text(album, "name", "title"))
        flat.setdefault("album_color", pick_text(album, "color", "dominantColor"))
        flat.setdefault("album_art_url", pick_text(album, "picUrl", "cover", "coverUrl", "imageUrl"))
    for key, value in list(flat.items()):
        if isinstance(value, (dict, list)):
            flat[key] = json.dumps(value, ensure_ascii=False)
    return flat


def with_sort_metadata(
    track: dict[str, Any],
    position: int,
    sort_metric: str = "",
    sort_value: Any = None,
) -> dict[str, Any]:
    copied = dict(track)
    copied["_sort_position"] = position
    if sort_metric:
        copied["_sort_metric"] = sort_metric
    if sort_value is not None:
        copied["_sort_value"] = round(sort_value, 3) if isinstance(sort_value, float) else sort_value
    return copied


def to_track_view(track: dict[str, Any], index: int) -> TrackView:
    album = pick_album(track)
    return TrackView(
        raw=track,
        index=index,
        track_id=pick_text(track, "id", "trackId", "song_id", "songId"),
        name=pick_text(track, "name", "title", "song_name", "songName"),
        album_name=pick_text(track, "album_name", "albumName") or pick_text(album, "name", "title"),
        album_art_url=pick_text(track, "album_art_url", "albumArtUrl", "cover", "coverUrl")
        or pick_text(album, "picUrl", "cover", "coverUrl", "imageUrl"),
        album_color=pick_text(track, "album_color", "albumColor", "dominant_color", "dominantColor")
        or pick_text(album, "color", "dominantColor"),
    )


def pick_album(track: dict[str, Any]) -> dict[str, Any]:
    for key in ("album", "al"):
        value = track.get(key)
        if isinstance(value, dict):
            return value
    return {}


def pick_text(obj: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = obj.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return ""


def name_length(name: str, ignore_spaces: bool = False) -> int:
    text = normalize_display_text(name)
    if ignore_spaces:
        text = "".join(text.split())
    return len(text)


def name_length_sort_key(width: int | float, name: str, index: int) -> tuple[Any, ...]:
    """Shorter rendered width first. Equal widths break toward fewer characters."""
    return (width, name_length(name), name.casefold(), index)


def shuffled_track_views(views: list[TrackView], seed: str) -> list[TrackView]:
    shuffled = list(views)
    random.Random(seed).shuffle(shuffled)
    return shuffled


class NameMetric:
    metadata_name = "chars"

    def __init__(self, ignore_spaces: bool = False) -> None:
        self.ignore_spaces = ignore_spaces

    def measure(self, name: str) -> int | float:
        return name_length(name, ignore_spaces=self.ignore_spaces)

    def close(self) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class DisplayWidthMetric(NameMetric):
    metadata_name = "display_width_px"

    def __init__(
        self, font_file: Path | None, font_size: int, ignore_spaces: bool = False,
        font_family: str | None = None,
    ) -> None:
        super().__init__(ignore_spaces=ignore_spaces)
        if font_size <= 0:
            raise SystemExit("--font-size must be greater than 0.")
        if font_file and font_family:
            raise SystemExit("Use either --font-file or --font-family, not both.")
        self._native = None
        self._cache: dict[str, float] = {}
        if sys.platform == "win32" and not font_file:
            from src.utils.text_width import WindowsTextWidth

            try:
                self._native = WindowsTextWidth(font_family or "Microsoft YaHei", font_size)
            except OSError as exc:
                raise SystemExit(f"Cannot measure titles using Windows DirectWrite: {exc}") from exc
            self.metadata_name = "display_ink_width_px"
            return
        if font_family:
            raise SystemExit("--font-family requires Windows DirectWrite.")
        if not font_file:
            raise SystemExit(
                "Display-width sorting with system font fallback requires Windows. "
                "Use --font-file for approximate single-font measurement, or --length-metric chars."
            )
        try:
            from PIL import Image, ImageDraw, ImageFont
        except ImportError as exc:
            raise SystemExit(
                "Display-width sorting requires Pillow. Run: "
                "python -m pip install Pillow"
            ) from exc

        self.font = load_truetype_font(ImageFont, font_file, font_size)
        print(
            "Warning: --font-file uses approximate single-font measurement without system "
            "font fallback. Missing glyphs and complex text may have incorrect widths.",
            file=sys.stderr,
        )
        self._image = Image.new("RGB", (1, 1))
        self._draw = ImageDraw.Draw(self._image)

    def measure(self, name: str) -> float:
        text = prepare_display_text(name)
        if self.ignore_spaces:
            text = "".join(text.split())
        if text not in self._cache:
            self._cache[text] = self._measure_uncached(text)
        return self._cache[text]

    def _measure_uncached(self, text: str) -> float:
        if self._native is not None:
            return self._native.measure(text)
        return float(self._draw.textlength(text, font=self.font))

    def close(self) -> None:
        if self._native is not None:
            self._native.close()


def build_name_metric(
    metric: str,
    font_file: Path | None,
    font_size: int,
    ignore_spaces: bool,
    font_family: str | None = None,
) -> NameMetric:
    if metric == "chars":
        return NameMetric(ignore_spaces=ignore_spaces)
    return DisplayWidthMetric(
        font_file=font_file, font_size=font_size, ignore_spaces=ignore_spaces,
        font_family=font_family,
    )


def prepare_display_text(text: str) -> str:
    """Prepare a single-line title without destroying Unicode shaping context."""
    normalized = unicodedata.normalize("NFC", text.strip().replace("\u00a0", " "))
    # Preserve marks, variation selectors, joiners and bidi controls. Removing
    # those changes the visible text (especially Indic scripts and emoji).
    return "".join(
        " " if char.isspace() else char
        for char in normalized
        if unicodedata.category(char) != "Cc" or char.isspace()
    )


def resolve_font_file(font_file: Path | None) -> Path | None:
    if font_file:
        if not font_file.exists():
            raise SystemExit(f"Font file does not exist: {font_file}")
        return font_file

    windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    candidates = [
        windir / "Fonts" / "msyh.ttc",
        windir / "Fonts" / "msyhbd.ttc",
        windir / "Fonts" / "segoeui.ttf",
        windir / "Fonts" / "simsun.ttc",
        windir / "Fonts" / "arial.ttf",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def normalize_display_text(text: str) -> str:
    """Legacy character-count normalization; never use this for text layout."""
    normalized = unicodedata.normalize("NFC", text.strip().replace("\u00a0", " "))
    return "".join(
        char
        for char in normalized
        if unicodedata.category(char) not in {"Cf", "Cc", "Mn", "Me"}
    )


def resolve_ui_font_path() -> Path | None:
    """Font used by the NetEase Windows client for a whole song title."""
    windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    font_dir = windir / "Fonts"
    for name in ("msyh.ttc", "msyh.ttf", "NotoSansSC-VF.ttf", "simsun.ttc"):
        path = font_dir / name
        if path.exists():
            return path
    return None


def cell_display_width(text: str) -> float:
    """Fallback width when no CJK UI font is installed. Fullwidth cells count as 2."""
    total = 0.0
    for char in text:
        if unicodedata.category(char) in {"Mn", "Me"}:
            continue
        width = unicodedata.east_asian_width(char)
        if width in {"F", "W", "A"}:
            total += 2
        else:
            total += 1
    return total


def load_truetype_font(image_font: Any, font_file: Path, font_size: int) -> Any:
    if not font_file.exists():
        raise SystemExit(f"Font file does not exist: {font_file}")
    return image_font.truetype(str(font_file), font_size)


def resolve_display_fonts(image_font: Any, font_size: int) -> dict[str, Any]:
    windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    font_dir = windir / "Fonts"
    loaded: dict[str, Any] = {}

    candidates = {
        "latin": ("arial.ttf", "segoeui.ttf", "SegUIVar.ttf", "msyh.ttc"),
        "chinese": ("msyh.ttc", "NotoSansSC-VF.ttf", "simsun.ttc", "arial.ttf"),
        "japanese": ("YuGothM.ttc", "meiryo.ttc", "msgothic.ttc", "msyh.ttc"),
        "korean": ("malgun.ttf", "msyh.ttc", "YuGothM.ttc"),
    }
    for key, names in candidates.items():
        loaded[key] = load_first_available_font(image_font, font_dir, names, font_size)
    return loaded


def load_first_available_font(
    image_font: Any,
    font_dir: Path,
    names: tuple[str, ...],
    font_size: int,
) -> Any:
    for name in names:
        path = font_dir / name
        if path.exists():
            return image_font.truetype(str(path), font_size)
    return image_font.load_default()


def display_font_runs(text: str) -> list[tuple[str, str]]:
    if not text:
        return []

    cjk_context = cjk_context_font(text)
    runs: list[tuple[str, str]] = []
    current_key = ""
    current_text: list[str] = []

    for index, char in enumerate(text):
        key = display_font_key(char, cjk_context)
        if char.isspace():
            key = space_font_key(text, index, cjk_context)

        if key != current_key and current_text:
            runs.append((current_key, "".join(current_text)))
            current_text = []
        current_key = key
        current_text.append(char)

    if current_text:
        runs.append((current_key, "".join(current_text)))
    return runs


def cjk_context_font(text: str) -> str:
    has_japanese = any(is_japanese_kana(char) for char in text)
    has_korean = any(is_hangul(char) for char in text)
    if has_japanese:
        return "japanese"
    if has_korean:
        return "korean"
    return "chinese"


def display_font_key(char: str, cjk_context: str) -> str:
    if is_hangul(char):
        return "korean"
    if is_japanese_kana(char):
        return "japanese"
    if is_cjk_ideograph(char) or is_fullwidth_form(char):
        return cjk_context
    if unicodedata.east_asian_width(char) in ("W", "F"):
        return cjk_context
    return "latin"


def space_font_key(text: str, index: int, cjk_context: str) -> str:
    previous_key = ""
    next_key = ""
    for previous in reversed(text[:index]):
        if not previous.isspace():
            previous_key = display_font_key(previous, cjk_context)
            break
    for next_char in text[index + 1 :]:
        if not next_char.isspace():
            next_key = display_font_key(next_char, cjk_context)
            break
    if previous_key == next_key and previous_key:
        return previous_key
    if previous_key == "latin" or next_key == "latin":
        return "latin"
    return previous_key or next_key or "latin"


def is_hangul(char: str) -> bool:
    code = ord(char)
    return (
        0x1100 <= code <= 0x11FF
        or 0x3130 <= code <= 0x318F
        or 0xAC00 <= code <= 0xD7AF
    )


def is_japanese_kana(char: str) -> bool:
    code = ord(char)
    return 0x3040 <= code <= 0x30FF or 0x31F0 <= code <= 0x31FF


def is_cjk_ideograph(char: str) -> bool:
    code = ord(char)
    return (
        0x3400 <= code <= 0x4DBF
        or 0x4E00 <= code <= 0x9FFF
        or 0xF900 <= code <= 0xFAFF
    )


def is_fullwidth_form(char: str) -> bool:
    code = ord(char)
    return 0xFF00 <= code <= 0xFFEF


def metric_preview_label(metric_name: str, value: Any) -> str:
    if metric_name in {"display_width_px", "display_ink_width_px"} and value is not None:
        return f"px={float(value):.1f}"
    if metric_name == "chars" and value is not None:
        return f"len={value}"
    return ""


class ColorResolver:
    def __init__(self, cache: dict[str, Any], fetch_missing: bool) -> None:
        self.cache = cache
        self.fetch_missing = fetch_missing
        self.changed = False

    def resolve(self, track: TrackView) -> ColorAnalysis:
        explicit = normalize_hex_color(track.album_color)
        if explicit:
            return analyze_album_color(explicit, source="track")

        cache_key = track.album_art_url or f"album:{track.album_name}"
        cached = analysis_from_cache(self.cache.get(cache_key))
        if cached:
            return cached

        if self.fetch_missing and track.album_art_url:
            try:
                color = fetch_album_color_analysis(track.album_art_url)
            except Exception as exc:
                print(
                    f"Warning: failed to fetch album cover color for {track.name}: {exc}",
                    file=sys.stderr,
                )
                return unknown_color_analysis()
            else:
                self.cache[cache_key] = color.cache_payload()
                self.changed = True
                return color

        return unknown_color_analysis()


def album_color_sort_key(track: TrackView, analysis_or_resolver: ColorAnalysis | ColorResolver) -> tuple[Any, ...]:
    if isinstance(analysis_or_resolver, ColorResolver):
        analysis = analysis_or_resolver.resolve(track)
    else:
        analysis = analysis_or_resolver

    return analysis.sort_key(track.index) + (
        track.album_name.casefold(),
        track.name.casefold(),
    )


def analyze_album_color(hex_color: str, source: str = "", palette: tuple[dict[str, Any], ...] = ()) -> ColorAnalysis:
    normalized = normalize_hex_color(hex_color)
    if not normalized:
        return unknown_color_analysis()

    rgb = parse_hex_color(normalized)
    if rgb is None:
        return unknown_color_analysis()

    lightness, chroma, hue = rgb_to_oklch(rgb)
    _, saturation, value = rgb_to_hsv_degrees(rgb)
    family = classify_color_family(rgb, lightness, chroma, hue, saturation, value)
    return ColorAnalysis(
        hex_color=normalized,
        family=family,
        lightness=lightness,
        chroma=chroma,
        hue=hue,
        saturation=saturation,
        value=value,
        source=source,
        palette=palette,
    )


def unknown_color_analysis() -> ColorAnalysis:
    return ColorAnalysis(
        hex_color="",
        family="unknown",
        lightness=1.0,
        chroma=0.0,
        hue=0.0,
        saturation=0.0,
        value=0.0,
        source="missing",
        confidence=0.0,
    )


def analysis_from_cache(value: Any) -> ColorAnalysis | None:
    if isinstance(value, str):
        color = normalize_hex_color(value)
        return analyze_album_color(color, source="cache") if color else None
    if isinstance(value, dict):
        color = normalize_hex_color(str(value.get("hex", "")))
        if not color:
            return None
        palette = value.get("palette")
        palette_items = tuple(item for item in palette if isinstance(item, dict)) if isinstance(palette, list) else ()
        family = str(value.get("family", "")).strip()
        analysis = analyze_album_color(color, source="cache", palette=palette_items)
        if family in COLOR_FAMILY_INDEX:
            return ColorAnalysis(
                hex_color=analysis.hex_color,
                family=family,
                lightness=analysis.lightness,
                chroma=analysis.chroma,
                hue=analysis.hue,
                saturation=analysis.saturation,
                value=analysis.value,
                source="cache",
                confidence=float(value.get("confidence", 1.0) or 1.0),
                palette=palette_items,
            )
        return analysis
    return None


def classify_color_family(
    rgb: tuple[int, int, int],
    lightness: float,
    chroma: float,
    hue: float,
    saturation: float,
    value: float,
) -> str:
    if value < 0.11 or lightness < 0.17:
        return "black"
    if chroma < 0.035 or saturation < 0.12:
        if lightness > 0.9 or value > 0.92:
            return "white"
        return "gray"
    if lightness > 0.93 and saturation < 0.22:
        return "white"

    if 72 <= hue < 112 and lightness >= 0.67 and chroma < 0.12:
        return "beige"
    if 45 <= hue < 100 and (lightness < 0.62 or chroma < 0.13):
        return "brown"

    if is_pink(lightness, chroma, hue):
        return "pink"
    if hue >= 345 or hue < 34:
        return "red"
    if hue < 50:
        return "coral"
    if hue < 78:
        return "orange"
    if hue < 96:
        return "gold"
    if hue < 118:
        return "yellow"
    if hue < 135:
        return "yellow-green"
    if hue < 168:
        return "green"
    if hue < 190:
        return "teal"
    if hue < 215:
        return "cyan"
    if hue < 255:
        return "sky-blue"
    if hue < 275:
        return "blue"
    if hue < 292:
        return "indigo"
    if hue < 318:
        return "purple"
    return "magenta"


def is_pink(lightness: float, chroma: float, hue: float) -> bool:
    return lightness >= 0.72 and chroma >= 0.06 and (hue >= 332 or hue < 18)


def hue_position_in_family(family: str, hue: float) -> float:
    ranges = {
        "red": (345.0, 394.0),
        "coral": (34.0, 50.0),
        "orange": (50.0, 78.0),
        "gold": (78.0, 96.0),
        "yellow": (96.0, 118.0),
        "yellow-green": (118.0, 135.0),
        "green": (135.0, 168.0),
        "teal": (168.0, 190.0),
        "cyan": (190.0, 215.0),
        "sky-blue": (215.0, 255.0),
        "blue": (255.0, 275.0),
        "indigo": (275.0, 292.0),
        "purple": (292.0, 318.0),
        "magenta": (318.0, 345.0),
        "pink": (332.0, 378.0),
    }
    start, end = ranges.get(family, (0.0, 360.0))
    adjusted = hue
    if adjusted < start:
        adjusted += 360.0
    return max(0.0, min(1.0, (adjusted - start) / (end - start)))


def rgb_to_hsv_degrees(rgb: tuple[int, int, int]) -> tuple[float, float, float]:
    red, green, blue = (channel / 255.0 for channel in rgb)
    hue, saturation, value = colorsys.rgb_to_hsv(red, green, blue)
    return hue * 360.0, saturation, value


def rgb_to_oklch(rgb: tuple[int, int, int]) -> tuple[float, float, float]:
    red, green, blue = (srgb_to_linear(channel / 255.0) for channel in rgb)
    l_value = 0.4122214708 * red + 0.5363325363 * green + 0.0514459929 * blue
    m_value = 0.2119034982 * red + 0.6806995451 * green + 0.1073969566 * blue
    s_value = 0.0883024619 * red + 0.2817188376 * green + 0.6299787005 * blue

    l_root = math.copysign(abs(l_value) ** (1 / 3), l_value)
    m_root = math.copysign(abs(m_value) ** (1 / 3), m_value)
    s_root = math.copysign(abs(s_value) ** (1 / 3), s_value)

    lightness = 0.2104542553 * l_root + 0.7936177850 * m_root - 0.0040720468 * s_root
    a_value = 1.9779984951 * l_root - 2.4285922050 * m_root + 0.4505937099 * s_root
    b_value = 0.0259040371 * l_root + 0.7827717662 * m_root - 0.8086757660 * s_root
    chroma = math.hypot(a_value, b_value)
    hue = math.degrees(math.atan2(b_value, a_value)) % 360.0
    return lightness, chroma, hue


def srgb_to_linear(value: float) -> float:
    if value <= 0.04045:
        return value / 12.92
    return ((value + 0.055) / 1.055) ** 2.4


def rainbow_position(hue: float) -> tuple[int, float]:
    normalized = hue % 360.0
    for index, family in enumerate(RAINBOW_FAMILIES):
        ranges = family[1:]
        for start, end in ranges:
            if start <= normalized < end:
                if family[0] == "red" and start >= 345.0:
                    return index, normalized - 360.0
                return index, normalized
    return len(RAINBOW_FAMILIES), normalized


def normalize_hex_color(value: str) -> str:
    text = value.strip()
    if not text:
        return ""
    if text.startswith("0x"):
        text = text[2:]
    if text.startswith("#"):
        text = text[1:]
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    if len(text) != 6:
        return ""
    try:
        int(text, 16)
    except ValueError:
        return ""
    return f"#{text.lower()}"


def parse_hex_color(value: str) -> tuple[int, int, int] | None:
    color = normalize_hex_color(value)
    if not color:
        return None
    raw = color[1:]
    return int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)


def fetch_album_dominant_color(url: str) -> str:
    return fetch_album_color_analysis(url).hex_color


def fetch_album_color_analysis(url: str) -> ColorAnalysis:
    try:
        import requests
        from PIL import Image
    except ImportError as exc:
        raise SystemExit(
            "Fetching album colors requires optional dependencies. Run: "
            "python -m pip install -r requirements-color.txt"
        ) from exc

    response = requests.get(
        album_cover_thumbnail_url(url),
        headers={"User-Agent": "ncmsort/0.1"},
        timeout=20,
    )
    response.raise_for_status()
    with Image.open(io.BytesIO(response.content)) as image:
        return dominant_color_analysis_from_image(image)


def album_cover_thumbnail_url(url: str) -> str:
    if "music.126.net" not in url or "param=" in url:
        return url
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}param=128y128"


def dominant_color_from_image(image: Any) -> str:
    return dominant_color_analysis_from_image(image).hex_color


def dominant_color_analysis_from_image(image: Any) -> ColorAnalysis:
    palette = extract_palette(image)
    if not palette:
        return analyze_album_color("#000000", source="image")

    if is_multicolor_palette(palette):
        dominant = max(palette, key=lambda item: item["score"])
        base = analyze_album_color(dominant["hex"], source="image", palette=tuple(palette))
        return ColorAnalysis(
            hex_color=base.hex_color,
            family="multi",
            lightness=base.lightness,
            chroma=base.chroma,
            hue=base.hue,
            saturation=base.saturation,
            value=base.value,
            source="image",
            confidence=dominant["weight"],
            palette=tuple(palette),
        )

    dominant = max(palette, key=lambda item: item["score"])
    analysis = analyze_album_color(dominant["hex"], source="image", palette=tuple(palette))
    return ColorAnalysis(
        hex_color=analysis.hex_color,
        family=analysis.family,
        lightness=analysis.lightness,
        chroma=analysis.chroma,
        hue=analysis.hue,
        saturation=analysis.saturation,
        value=analysis.value,
        source="image",
        confidence=dominant["weight"],
        palette=tuple(palette),
    )


def extract_palette(image: Any) -> list[dict[str, Any]]:
    # Median-cut quantization is deterministic and works well for album-cover thumbnails.
    rgb_image = image.convert("RGB")
    rgb_image.thumbnail((128, 128))
    palette_image = rgb_image.quantize(colors=8, method=0).convert("RGB")
    colors = palette_image.getcolors(maxcolors=128 * 128) or []
    if not colors:
        return []

    total = sum(count for count, _ in colors)
    rows: list[dict[str, Any]] = []
    has_chromatic = False
    for count, rgb in colors:
        weight = count / total
        if weight < 0.012:
            continue
        hex_color = "#{:02x}{:02x}{:02x}".format(*rgb)
        analysis = analyze_album_color(hex_color, source="palette")
        if analysis.family not in ("black", "gray", "white"):
            has_chromatic = True
        vivid_boost = 0.65 + min(analysis.chroma * 5.5, 1.7)
        value_boost = 0.55 + analysis.value * 0.65
        score = weight * vivid_boost * value_boost
        rows.append(
            {
                "hex": hex_color,
                "weight": round(weight, 4),
                "family": analysis.family,
                "lightness": round(analysis.lightness, 4),
                "chroma": round(analysis.chroma, 4),
                "hue": round(analysis.hue, 2),
                "score": round(score, 6),
            }
        )

    if has_chromatic:
        for row in rows:
            if row["family"] in ("black", "gray", "white"):
                row["score"] = round(float(row["score"]) * 0.58, 6)

    return sorted(rows, key=lambda item: item["score"], reverse=True)


def is_multicolor_palette(palette: list[dict[str, Any]]) -> bool:
    chromatic = [
        item
        for item in palette
        if item["family"] not in ("black", "gray", "white", "beige", "brown")
        and float(item["weight"]) >= 0.16
        and float(item["chroma"]) >= 0.08
    ]
    if len(chromatic) < 3:
        return False

    families = {str(item["family"]) for item in chromatic}
    if len(families) < 3:
        return False

    top_score = max(float(item["score"]) for item in chromatic)
    close = [item for item in chromatic if float(item["score"]) >= top_score * 0.68]
    return len({str(item["family"]) for item in close}) >= 3


def load_color_cache(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"Invalid color cache JSON: {path}") from exc
    if not isinstance(data, dict):
        raise SystemExit(f"Color cache must be a JSON object: {path}")
    return {str(key): value for key, value in data.items()}


def save_color_cache(path: Path, cache: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")


def print_preview(
    tracks: list[TrackView],
    rule: str,
    limit: int,
    metric_label: Any = None,
) -> None:
    if limit <= 0:
        return

    print(f"Preview: {rule}")
    for position, track in enumerate(tracks[:limit], 1):
        if rule == "name-length":
            marker = metric_label(track) if metric_label else f"len={name_length(track.name)}"
        elif rule == "shuffle":
            marker = metric_label(track) if metric_label else f"rank={position}"
        else:
            marker = metric_label(track) if metric_label else track.album_color or "no-color"
        print(f"{position:>3}. {marker:<12} {track.name} - {track.album_name}")


def preview_metric_label(metric_name: str, value: Any) -> str:
    if metric_name == "album_color_perceptual" and isinstance(value, dict):
        color = value.get("hex") or "no-color"
        family = value.get("family") or "unknown"
        return f"{color}/{family}"
    if metric_name == "shuffle" and isinstance(value, dict):
        return f"rank={value.get('random_rank')}"
    return metric_preview_label(metric_name, value)


if __name__ == "__main__":
    raise SystemExit(main())
