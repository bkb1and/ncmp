#!/usr/bin/env python3
"""Export, sort, and publish a weekly public index of liked songs.

This is the non-interactive pipeline used by GitHub Actions. It is designed to
run after ncmp's Refresh Cookie workflow has written the latest MUSIC_U / CSRF
values into repository secrets.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import ncmsort
import netease_export
import netease_write


WORKSPACE_DIR = Path(__file__).resolve().parent
DEFAULT_WORK_DIR = WORKSPACE_DIR / ".weekly_index"
DEFAULT_RULE = "name-length"
ALLOWED_RULES = ("name-length", "album-color", "shuffle")
BEIJING = timezone(timedelta(hours=8))


def configure_stdio() -> None:
    """Use UTF-8 for logs. Windows runners default to cp1252 and crash on 中文."""
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    os.environ.setdefault("PYTHONUTF8", "1")
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    parser = argparse.ArgumentParser(
        description=(
            "Create a public NetEase playlist from the current 我喜欢的音乐, "
            "sorted locally. Default is dry-run; pass --apply to write."
        )
    )
    parser.add_argument(
        "--playlist-id",
        type=int,
        default=env_int("PLAYLIST_ID"),
        help="Source playlist ID. Default: auto-detect 我喜欢的音乐, or PLAYLIST_ID.",
    )
    parser.add_argument(
        "--rule",
        choices=ALLOWED_RULES,
        default=env_choice("SORT_RULE", ALLOWED_RULES, DEFAULT_RULE),
        help="Sort rule. Default: name-length, or SORT_RULE.",
    )
    parser.add_argument(
        "--name",
        default=os.environ.get("INDEX_NAME", "").strip() or None,
        help="New playlist name. Default: Index YYYY-Www, or INDEX_NAME.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Create the public playlist. Without this, export and sort only.",
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=DEFAULT_WORK_DIR,
        help=f"Directory for temporary export/sort files. Default: {DEFAULT_WORK_DIR}",
    )
    parser.add_argument(
        "--cookie",
        help="Raw browser cookie string. Prefer MUSIC_U / CSRF env vars.",
    )
    parser.add_argument(
        "--cookie-file",
        type=Path,
        default=netease_export.DEFAULT_COOKIE_FILE,
        help="Cookie JSON/text file.",
    )
    parser.add_argument(
        "--length-metric",
        choices=("display", "chars"),
        default=os.environ.get("LENGTH_METRIC", "display").strip() or "display",
        help="Metric for --rule name-length. Default: display.",
    )
    parser.add_argument(
        "--font-family",
        default=os.environ.get("FONT_FAMILY", "").strip() or None,
        help="Installed Windows font family for display width. Default: Microsoft YaHei, or FONT_FAMILY.",
    )
    parser.add_argument("--font-size", type=int, default=16, help="Display font size. Default: 16.")
    parser.add_argument(
        "--shuffle-seed",
        default=os.environ.get("SHUFFLE_SEED", "").strip() or None,
        help="Optional seed for --rule shuffle.",
    )
    parser.add_argument("--preview", type=int, default=10, help="Preview size. Default: 10.")
    args = parser.parse_args(argv)

    cookies = netease_export.load_cookies(cookie=args.cookie, cookie_file=args.cookie_file)
    if not cookies.get("MUSIC_U"):
        raise SystemExit(
            "Missing MUSIC_U cookie. Set MUSIC_U / CSRF (ncmp) or "
            "NETEASE_MUSIC_U / NETEASE_CSRF, or pass --cookie."
        )

    args.work_dir.mkdir(parents=True, exist_ok=True)
    client = netease_export.NeteaseClient(cookies)
    profile = client.account_profile()
    uid = int(profile["userId"])
    nickname = str(profile.get("nickname") or uid)
    print(f"Account: {nickname} ({uid})")

    source = resolve_source_playlist(client, uid=uid, playlist_id=args.playlist_id)
    source_id = int(source["id"])
    source_name = str(source.get("name") or source_id)
    print(f"Source playlist: {source_name} ({source_id})")

    export_path = args.work_dir / f"liked_{source_id}.json"
    sorted_path = args.work_dir / f"liked_{source_id}_{args.rule.replace('-', '_')}.json"
    export = client.export_playlist(source_id)
    netease_export.write_export(export_path, export)
    track_count = len(export["tracks"])
    print(f"Exported {track_count} tracks to {export_path}")

    sort_argv = [
        str(export_path),
        "--rule",
        args.rule,
        "-o",
        str(sorted_path),
        "--preview",
        str(args.preview),
    ]
    if args.rule == "name-length":
        sort_argv.extend(["--length-metric", args.length_metric])
        sort_argv.extend(["--font-size", str(args.font_size)])
        if args.font_family:
            sort_argv.extend(["--font-family", args.font_family])
    if args.rule == "album-color":
        sort_argv.append("--fetch-colors")
    if args.rule == "shuffle" and args.shuffle_seed:
        sort_argv.extend(["--shuffle-seed", args.shuffle_seed])
    sort_code = ncmsort.main(sort_argv)
    if sort_code:
        return sort_code

    playlist_name = args.name or default_index_name()
    print(f"Public index name: {playlist_name}")
    write_argv = [
        str(sorted_path),
        "--name",
        playlist_name,
        "--preview",
        str(args.preview),
        "--result",
        str(args.work_dir / "write_result.json"),
    ]
    if args.apply:
        write_argv.append("--apply")
    write_code = netease_write.main(write_argv)
    if write_code:
        return write_code

    if args.apply:
        result = read_write_result(args.work_dir / "write_result.json")
        playlist_id = ((result or {}).get("playlist") or {}).get("id")
        if playlist_id:
            print(f"Public playlist URL: https://music.163.com/#/playlist?id={playlist_id}")
            remove_previous_index_playlists(
                client,
                uid=uid,
                playlist_name=playlist_name,
                keep_id=int(playlist_id),
            )
    return 0


def resolve_source_playlist(
    client: netease_export.NeteaseClient,
    uid: int,
    playlist_id: int | None,
) -> dict[str, Any]:
    if playlist_id:
        detail = client.playlist_detail(playlist_id)
        return {
            "id": detail.get("id", playlist_id),
            "name": detail.get("name", ""),
            "specialType": detail.get("specialType"),
            "trackCount": detail.get("trackCount"),
        }

    playlists = client.user_playlists(uid=uid)
    return netease_export.find_liked_playlist(playlists, uid=uid)


def index_name_prefix(name: str) -> str | None:
    match = re.fullmatch(r"(.+) \d{4}-W\d{2}", name.strip())
    if not match:
        return None
    prefix = match.group(1).strip()
    return prefix or None


def select_previous_index_playlists(
    playlists: list[dict[str, Any]],
    uid: int | None,
    prefix: str,
    keep_id: int,
) -> list[dict[str, Any]]:
    pattern = re.compile(rf"^{re.escape(prefix)} \d{{4}}-W\d{{2}}$")
    selected: list[dict[str, Any]] = []
    for item in playlists:
        if not netease_export.playlist_owned_by(item, uid):
            continue
        if netease_export.is_liked_special_type(item.get("specialType")):
            continue
        try:
            playlist_id = int(item.get("id"))
        except (TypeError, ValueError):
            continue
        if playlist_id == int(keep_id):
            continue
        if pattern.fullmatch(str(item.get("name") or "").strip()):
            selected.append(item)
    return selected


def remove_previous_index_playlists(
    client: netease_export.NeteaseClient,
    uid: int,
    playlist_name: str,
    keep_id: int,
) -> list[dict[str, Any]]:
    prefix = index_name_prefix(playlist_name)
    if not prefix:
        print("Playlist name is not a weekly index name; older playlists were left untouched.")
        return []

    playlists = client.user_playlists(uid=uid)
    stale = select_previous_index_playlists(playlists, uid, prefix, keep_id)
    if not stale:
        print("No previous weekly index playlists to delete.")
        return []

    removed: list[dict[str, Any]] = []
    for item in stale:
        playlist_id = int(item["id"])
        name = str(item.get("name") or playlist_id)
        client.delete_playlist(playlist_id)
        removed.append(item)
        print(f"Deleted previous index playlist: {name} ({playlist_id})")
    return removed


def default_index_name(now: datetime | None = None, prefix: str | None = None) -> str:
    current = now or datetime.now(BEIJING)
    iso = current.isocalendar()
    label = (prefix or os.environ.get("INDEX_NAME_PREFIX", "").strip() or "Index").strip()
    return f"{label} {iso.year}-W{iso.week:02d}"


def env_int(name: str) -> int | None:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError as exc:
        raise SystemExit(f"{name} must be an integer, got: {raw}") from exc


def env_choice(name: str, allowed: tuple[str, ...], default: str) -> str:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    if raw not in allowed:
        raise SystemExit(f"{name} must be one of {', '.join(allowed)}. Got: {raw}")
    return raw


def read_write_result(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    import json

    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else None


if __name__ == "__main__":
    raise SystemExit(main())
