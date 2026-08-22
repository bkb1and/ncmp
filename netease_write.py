#!/usr/bin/env python3
"""Write a sorted local export to a NetEase Cloud Music playlist.

By default this script creates a new playlist and adds tracks in the order they
appear in the input JSON. With --replace-target it can also clear an existing
playlist and write the sorted order back into that playlist.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import netease_export


DEFAULT_COOKIE_FILE = Path(".netease_cookies.json")
WORKSPACE_DIR = Path(__file__).resolve().parent


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Create or update a NetEase playlist from a sorted JSON export."
    )
    parser.add_argument("input", type=Path, help="Sorted playlist JSON from ncmsort.py.")
    parser.add_argument(
        "--name",
        help="New playlist name. Default: derived from input file name.",
    )
    parser.add_argument(
        "--target-playlist-id",
        type=int,
        help="Add tracks to an existing playlist instead of creating another one.",
    )
    parser.add_argument(
        "--replace-target",
        action="store_true",
        help=(
            "Delete all existing tracks from --target-playlist-id before adding "
            "the sorted tracks. Use only when you intentionally want to rewrite "
            "that playlist in place."
        ),
    )
    parser.add_argument(
        "--private",
        action="store_true",
        help="Create a private playlist.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually create the playlist and add tracks. Without this, dry-run only.",
    )
    parser.add_argument(
        "--cookie",
        help="Raw browser cookie string. Prefer env vars or --cookie-file.",
    )
    parser.add_argument(
        "--cookie-file",
        type=Path,
        default=DEFAULT_COOKIE_FILE,
        help=f"Cookie JSON/text file. Default: {DEFAULT_COOKIE_FILE}",
    )
    parser.add_argument(
        "--chunk-size",
        type=int,
        default=200,
        help="Max tracks per add request. Default: 200.",
    )
    parser.add_argument(
        "--write-order",
        choices=("netease-prepend", "reverse-chunks-and-tracks", "reverse-chunks", "forward"),
        default="netease-prepend",
        help=(
            "Order used for add requests. netease-prepend compensates for NetEase "
            "placing newly added batches above older additions and reversing each "
            "batch internally. Default: netease-prepend."
        ),
    )
    parser.add_argument(
        "--result",
        type=Path,
        help="Optional JSON file for write result metadata.",
    )
    parser.add_argument(
        "--no-verify",
        action="store_true",
        help="Skip reading the destination playlist after writing.",
    )
    parser.add_argument(
        "--verify-attempts",
        type=int,
        default=5,
        help="Verification attempts after writing. Default: 5.",
    )
    parser.add_argument(
        "--preview",
        type=int,
        default=10,
        help="Print the first N tracks. Default: 10.",
    )
    args = parser.parse_args(argv)

    tracks = load_track_items(args.input)
    planned = build_track_plan(tracks)
    name = args.name or default_playlist_name(args.input)

    if args.replace_target and args.target_playlist_id is None:
        raise SystemExit("--replace-target requires --target-playlist-id.")
    if args.chunk_size <= 0:
        raise SystemExit("--chunk-size must be greater than 0.")
    write_chunks = chunks_for_write(planned.track_ids, args.chunk_size, args.write_order)
    if planned.track_ids and not write_chunks:
        raise SystemExit("Internal safety check failed: no chunks were prepared for non-empty input.")
    print_plan(
        name=name,
        planned=planned,
        private=args.private,
        target_playlist_id=args.target_playlist_id,
        preview=args.preview,
        write_order=args.write_order,
        chunk_size=args.chunk_size,
        chunk_count=len(write_chunks),
        replace_target=args.replace_target,
    )
    if not args.apply:
        print("\nDry-run only. Add --apply to create or update the playlist.")
        return 0

    cookies = netease_export.load_cookies(cookie=args.cookie, cookie_file=args.cookie_file)
    if not cookies.get("MUSIC_U"):
        raise SystemExit(
            "Missing MUSIC_U cookie. Set NETEASE_MUSIC_U, pass --cookie, or use --cookie-file."
        )

    writer = PyncmPlaylistWriter(cookies)
    result = writer.create_playlist_from_plan(
        name=name,
        track_ids=planned.track_ids,
        private=args.private,
        chunks=write_chunks,
        target_playlist_id=args.target_playlist_id,
        replace_target=args.replace_target,
        delete_chunk_size=args.chunk_size,
        verify=not args.no_verify,
        verify_attempts=args.verify_attempts,
    )

    mode = write_mode(args.target_playlist_id, args.replace_target)
    output = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "input": str(args.input),
        "mode": mode,
        "playlist": {
            "id": result.playlist_id,
            "name": name,
            "private": args.private,
        },
        "track_count": len(planned.track_ids),
        "duplicate_ids_skipped": planned.duplicate_ids,
        "deleted_chunks": result.deleted_chunks,
        "chunks": result.chunks,
        "verification": result.verification,
    }
    result_path = write_result_metadata(args.result, result.playlist_id, output)

    if mode == "create":
        print(f"\nCreated playlist: {name} ({result.playlist_id})")
    elif mode == "replace-target":
        print(f"\nRewrote playlist: {result.playlist_id}")
    else:
        print(f"\nUpdated playlist: {result.playlist_id}")
    if result.deleted_chunks:
        print(f"Deleted {sum(record['count'] for record in result.deleted_chunks)} existing tracks.")
    print(f"Added {len(planned.track_ids)} sorted tracks.")
    print(f"Wrote result metadata to {result_path}")
    if result.verification and not result.verification.get("order_matches", False):
        print("Warning: destination playlist verification did not match the sorted JSON.")
        print(f"Last verification: {json.dumps(result.verification, ensure_ascii=False)}")
        return 2
    return 0


class TrackPlan:
    def __init__(self, track_ids: list[int], rows: list[dict[str, Any]], duplicate_ids: list[int]) -> None:
        self.track_ids = track_ids
        self.rows = rows
        self.duplicate_ids = duplicate_ids


class WriteResult:
    def __init__(
        self,
        playlist_id: int,
        chunks: list[dict[str, Any]],
        deleted_chunks: list[dict[str, Any]] | None = None,
        verification: dict[str, Any] | None = None,
    ) -> None:
        self.playlist_id = playlist_id
        self.chunks = chunks
        self.deleted_chunks = deleted_chunks or []
        self.verification = verification or {}


class PyncmPlaylistWriter:
    def __init__(self, cookies: dict[str, str]) -> None:
        try:
            from pyncm import GetCurrentSession
            from pyncm.apis.login import LoginViaCookie
            from pyncm.apis.playlist import (
                GetPlaylistInfo,
                SetCreatePlaylist,
                SetManipulatePlaylistTracks,
            )
        except ImportError as exc:
            raise SystemExit(
                "Writing requires pyncmfork. Install it with:\n"
                "python -m pip install -r requirements-pyncm.txt"
            ) from exc

        session = GetCurrentSession()
        session.cookies.update(cookies)
        login_result = LoginViaCookie(cookies.get("MUSIC_U", ""), __csrf=cookies.get("__csrf", ""))
        if login_result.get("code") != 200:
            raise RuntimeError(f"Login via cookie failed: {brief_response(login_result)}")
        self._create_playlist = SetCreatePlaylist
        self._playlist_info = GetPlaylistInfo
        self._manipulate_tracks = SetManipulatePlaylistTracks

    def create_playlist_from_plan(
        self,
        name: str,
        track_ids: list[int],
        private: bool,
        chunks: list[list[int]],
        target_playlist_id: int | None = None,
        replace_target: bool = False,
        delete_chunk_size: int = 200,
        verify: bool = True,
        verify_attempts: int = 5,
    ) -> WriteResult:
        if track_ids and not chunks:
            raise RuntimeError("Refusing to create/write because no add chunks were prepared.")
        if replace_target and target_playlist_id is None:
            raise RuntimeError("replace_target requires target_playlist_id.")

        if target_playlist_id is not None:
            playlist_id = target_playlist_id
            print(f"Using existing target playlist: {playlist_id}")
        else:
            create_response = self._create_playlist(name, privacy=private)
            if create_response.get("code") != 200:
                raise RuntimeError(f"Create playlist failed: {brief_response(create_response)}")

            playlist_id = extract_playlist_id(create_response)
            if playlist_id is None:
                raise RuntimeError(f"Create playlist response did not include id: {brief_response(create_response)}")

        deleted_records: list[dict[str, Any]] = []
        if replace_target:
            existing_track_ids = self.get_playlist_track_ids(playlist_id)
            delete_chunks = chunked(existing_track_ids, max(1, delete_chunk_size))
            if existing_track_ids:
                print(f"Deleting existing tracks from playlist {playlist_id}: {len(existing_track_ids)} tracks")
            for index, chunk in enumerate(delete_chunks, 1):
                response = self._manipulate_tracks(chunk, playlist_id, op="del")
                code = response.get("code")
                if code != 200:
                    raise RuntimeError(
                        f"Delete tracks failed at chunk {index}: {brief_response(response)}"
                    )
                deleted_records.append(
                    {
                        "chunk": index,
                        "count": len(chunk),
                        "first_id": chunk[0] if chunk else None,
                        "last_id": chunk[-1] if chunk else None,
                        "code": code,
                    }
                )
                print(f"Deleted chunk {index}: {len(chunk)} tracks")
            if existing_track_ids:
                clear_check = self.wait_for_playlist_count(
                    playlist_id=playlist_id,
                    expected_count=0,
                    attempts=verify_attempts,
                )
                if not clear_check.get("count_matches", False):
                    raise RuntimeError(
                        "Target playlist did not become empty after deletion. "
                        f"Last check: {json.dumps(clear_check, ensure_ascii=False)}"
                    )

        chunk_records: list[dict[str, Any]] = []
        for index, chunk in enumerate(chunks, 1):
            response = self._manipulate_tracks(chunk, playlist_id, op="add")
            code = response.get("code")
            if code != 200:
                raise RuntimeError(
                    f"Add tracks failed at chunk {index}: {brief_response(response)}"
                )
            chunk_records.append(
                {
                    "chunk": index,
                    "count": len(chunk),
                    "first_id": chunk[0] if chunk else None,
                    "last_id": chunk[-1] if chunk else None,
                    "source_order": "json-order" if chunk == track_ids[: len(chunk)] else "write-order",
                    "code": code,
                }
            )
            print(f"Added chunk {index}: {len(chunk)} tracks")

        verification: dict[str, Any] = {}
        if verify:
            verification = self.verify_playlist_order(
                playlist_id=playlist_id,
                expected_track_ids=track_ids,
                attempts=verify_attempts,
            )

        return WriteResult(
            playlist_id=playlist_id,
            chunks=chunk_records,
            deleted_chunks=deleted_records,
            verification=verification,
        )

    def get_playlist_track_ids(self, playlist_id: int) -> list[int]:
        response = self._playlist_info(playlist_id, limit=100000)
        playlist = response.get("playlist") if isinstance(response, dict) else None
        if not isinstance(playlist, dict):
            return []
        raw_ids = playlist.get("trackIds") or []
        return [
            int(item["id"])
            for item in raw_ids
            if isinstance(item, dict) and item.get("id") not in (None, "")
        ]

    def wait_for_playlist_count(
        self,
        playlist_id: int,
        expected_count: int,
        attempts: int = 5,
    ) -> dict[str, Any]:
        attempts = max(1, attempts)
        last_result: dict[str, Any] = {}
        for attempt in range(1, attempts + 1):
            track_ids = self.get_playlist_track_ids(playlist_id)
            last_result = {
                "attempt": attempt,
                "expected_count": expected_count,
                "actual_count": len(track_ids),
                "count_matches": len(track_ids) == expected_count,
                "actual_first_ids": track_ids[:10],
            }
            if last_result["count_matches"]:
                return last_result
            if attempt < attempts:
                time.sleep(2)
        return last_result

    def verify_playlist_order(
        self,
        playlist_id: int,
        expected_track_ids: list[int],
        attempts: int = 5,
    ) -> dict[str, Any]:
        attempts = max(1, attempts)
        last_result: dict[str, Any] = {}
        for attempt in range(1, attempts + 1):
            track_ids = self.get_playlist_track_ids(playlist_id)

            actual_prefix = track_ids[: len(expected_track_ids)]
            count_matches = len(track_ids) == len(expected_track_ids)
            order_matches = count_matches and actual_prefix == expected_track_ids
            last_result = {
                "attempt": attempt,
                "expected_count": len(expected_track_ids),
                "actual_count": len(track_ids),
                "count_matches": count_matches,
                "order_matches": order_matches,
                "actual_first_ids": actual_prefix[:10],
                "expected_first_ids": expected_track_ids[:10],
            }
            if count_matches and order_matches:
                print("Verified destination playlist order.")
                return last_result
            if attempt < attempts:
                time.sleep(2)

        last_result["error"] = "destination playlist content did not match the sorted JSON"
        return last_result


def load_track_items(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise SystemExit(f"Input file does not exist: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))

    if isinstance(data, list):
        return ensure_track_dicts(data)
    if isinstance(data, dict):
        for key in ("tracks", "songs", "playlist"):
            value = data.get(key)
            if isinstance(value, list):
                return ensure_track_dicts(value)
        playlist = data.get("playlist")
        if isinstance(playlist, dict) and isinstance(playlist.get("tracks"), list):
            return ensure_track_dicts(playlist["tracks"])
    raise SystemExit("Input JSON must be a track list or contain tracks/songs/playlist.tracks.")


def ensure_track_dicts(items: list[Any]) -> list[dict[str, Any]]:
    tracks: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise SystemExit(f"Track at index {index} is not an object.")
        tracks.append(item)
    return tracks


def build_track_plan(tracks: list[dict[str, Any]]) -> TrackPlan:
    ids: list[int] = []
    rows: list[dict[str, Any]] = []
    seen: set[int] = set()
    duplicate_ids: list[int] = []

    for index, track in enumerate(tracks, 1):
        track_id = extract_track_id(track)
        if track_id is None:
            raise SystemExit(f"Track at position {index} does not include an id.")
        if track_id in seen:
            duplicate_ids.append(track_id)
            continue
        seen.add(track_id)
        ids.append(track_id)
        rows.append(track)

    if not ids:
        raise SystemExit("No track ids found in input.")
    return TrackPlan(track_ids=ids, rows=rows, duplicate_ids=duplicate_ids)


def extract_track_id(track: dict[str, Any]) -> int | None:
    for key in ("id", "trackId", "song_id", "songId"):
        value = track.get(key)
        if value in (None, ""):
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return None


def extract_playlist_id(response: dict[str, Any]) -> int | None:
    for key in ("id", "playlistId"):
        value = response.get(key)
        if value not in (None, ""):
            return int(value)
    playlist = response.get("playlist")
    if isinstance(playlist, dict) and playlist.get("id") not in (None, ""):
        return int(playlist["id"])
    return None


def default_playlist_name(path: Path) -> str:
    timestamp = datetime.now().strftime("%Y%m%d-%H%M")
    return f"{path.stem} sorted {timestamp}"


def write_result_metadata(result_path: Path | None, playlist_id: int, output: dict[str, Any]) -> Path:
    path = result_path or WORKSPACE_DIR / f"write_result_{playlist_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def write_mode(target_playlist_id: int | None, replace_target: bool) -> str:
    if replace_target:
        return "replace-target"
    if target_playlist_id is not None:
        return "append-target"
    return "create"


def print_plan(
    name: str,
    planned: TrackPlan,
    private: bool,
    target_playlist_id: int | None,
    preview: int,
    write_order: str,
    chunk_size: int,
    chunk_count: int,
    replace_target: bool = False,
) -> None:
    if target_playlist_id is None:
        print(f"New playlist: {name}")
    else:
        print(f"Target playlist id: {target_playlist_id}")
        print(f"Display name label: {name}")
    print(f"Mode: {write_mode(target_playlist_id, replace_target)}")
    if replace_target:
        print("Warning: this mode will delete all existing tracks in the target playlist before rewriting it.")
    print(f"Private: {'yes' if private else 'no'}")
    print(f"Tracks to add: {len(planned.track_ids)}")
    print(f"Write order: {write_order}")
    print(f"Chunk size: {chunk_size}; chunks: {chunk_count}")
    if planned.duplicate_ids:
        print(f"Duplicate track ids skipped: {len(planned.duplicate_ids)}")

    if preview <= 0:
        return
    print("\nPreview:")
    for position, track in enumerate(planned.rows[:preview], 1):
        title = pick_text(track, "name", "title", "song_name", "songName")
        artist = pick_text(track, "artist")
        print(f"{position:>4}. {extract_track_id(track)}  {title} - {artist}")


def pick_text(track: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = track.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return ""


def chunked(items: list[int], size: int) -> list[list[int]]:
    return [items[index : index + size] for index in range(0, len(items), size)]


def chunks_for_write(items: list[int], size: int, write_order: str) -> list[list[int]]:
    chunks = chunked(items, size)
    if write_order in ("netease-prepend", "reverse-chunks-and-tracks"):
        return [list(reversed(chunk)) for chunk in reversed(chunks)]
    if write_order == "reverse-chunks":
        return list(reversed(chunks))
    if write_order == "forward":
        return chunks
    raise SystemExit(f"Unsupported write order: {write_order}")


def brief_response(response: dict[str, Any]) -> str:
    clean = {
        key: value
        for key, value in response.items()
        if key in ("code", "message", "msg", "id", "playlistId", "trackIds")
    }
    return json.dumps(clean or response, ensure_ascii=False)[:800]


if __name__ == "__main__":
    raise SystemExit(main())
