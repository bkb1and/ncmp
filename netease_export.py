#!/usr/bin/env python3
"""Export NetEase Cloud Music playlists to local JSON/CSV files.

This adapter is read-only. It fetches account/playlist data and writes a local
export that ncmsort.py can sort later.
"""

from __future__ import annotations

import argparse
import base64
import codecs
import csv
import hashlib
import json
import os
import random
import string
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote


MUSIC_HOST = "https://music.163.com"
WORKSPACE_DIR = Path(__file__).resolve().parent
DEFAULT_COOKIE_FILE = Path(".netease_cookies.json")
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/125.0 Safari/537.36"
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read NetEase Cloud Music account and playlist data."
    )
    parser.add_argument(
        "--cookie",
        help="Raw browser cookie string. Prefer --cookie-file or NETEASE_COOKIE for regular use.",
    )
    parser.add_argument(
        "--cookie-file",
        type=Path,
        default=DEFAULT_COOKIE_FILE,
        help=f"Cookie JSON/text file. Default: {DEFAULT_COOKIE_FILE}",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=20.0,
        help="HTTP timeout in seconds. Default: 20.",
    )
    parser.add_argument(
        "--backend",
        choices=("auto", "pyncm", "weapi"),
        default="auto",
        help="API backend. auto tries pyncm first, then built-in weapi. Default: auto.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    login_parser = subparsers.add_parser("login", help="Login via optional pyncm and save cookies.")
    login_parser.add_argument("--phone", default=os.environ.get("NETEASE_PHONE"), help="Phone number.")
    login_parser.add_argument(
        "--password",
        default=os.environ.get("NETEASE_PASSWORD"),
        help="Plain password. Prefer NETEASE_PASSWORD to avoid shell history.",
    )
    login_parser.add_argument(
        "--md5-password",
        default=os.environ.get("NETEASE_MD5_PASSWORD"),
        help="MD5 password hash. Prefer NETEASE_MD5_PASSWORD.",
    )
    login_parser.add_argument("--ctcode", default="86", help="Country code. Default: 86.")

    subparsers.add_parser("me", help="Print current logged-in account profile.")
    subparsers.add_parser("liked", help="Show the current account's liked-songs playlist.")

    playlists_parser = subparsers.add_parser("playlists", help="List user playlists.")
    playlists_parser.add_argument("--uid", type=int, help="User ID. Defaults to current account.")
    playlists_parser.add_argument("--limit", type=int, default=1000, help="Max playlists. Default: 1000.")
    playlists_parser.add_argument("--offset", type=int, default=0, help="Playlist offset. Default: 0.")
    playlists_parser.add_argument("-o", "--output", type=Path, help="Optional JSON output path.")

    export_parser = subparsers.add_parser("export", help="Export one playlist to JSON/CSV.")
    export_parser.add_argument("--id", type=int, required=True, help="Playlist ID.")
    export_parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=WORKSPACE_DIR / "playlist_export.json",
        help="Output .json or .csv path. Default: workspace playlist_export.json",
    )
    export_parser.add_argument(
        "--chunk-size",
        type=int,
        default=500,
        help="Song detail request chunk size. Default: 500.",
    )
    export_parser.add_argument("--preview", type=int, default=10, help="Print first N tracks. Default: 10.")

    args = parser.parse_args(argv)

    if args.command == "login":
        return command_login(args)

    client = NeteaseClient.from_args(args)
    if args.command == "me":
        profile = client.account_profile()
        print_json(profile)
        return 0

    if args.command == "liked":
        profile = client.account_profile()
        playlists = client.user_playlists(uid=int(profile["userId"]))
        liked = find_liked_playlist(playlists, uid=int(profile["userId"]))
        print_json(
            {
                "id": liked.get("id"),
                "name": liked.get("name", ""),
                "specialType": liked.get("specialType"),
                "trackCount": liked.get("trackCount"),
                "creator": (liked.get("creator") or {}).get("nickname", ""),
            }
        )
        return 0

    if args.command == "playlists":
        playlists = client.user_playlists(uid=args.uid, limit=args.limit, offset=args.offset)
        if args.output:
            write_json(args.output, {"playlists": playlists})
            print(f"Wrote {len(playlists)} playlists to {args.output}")
        else:
            print_playlist_table(playlists)
        return 0

    if args.command == "export":
        export = client.export_playlist(args.id, chunk_size=args.chunk_size)
        write_export(args.output, export)
        print_export_preview(export, args.preview)
        print(f"\nWrote {len(export['tracks'])} tracks to {args.output}")
        return 0

    raise SystemExit(f"Unknown command: {args.command}")


class NeteaseClient:
    def __init__(self, cookies: dict[str, str], timeout: float = 20.0, backend: str = "auto") -> None:
        requests = import_requests()
        self.requests = requests
        self.session = requests.Session()
        self.timeout = timeout
        self.backend = backend
        self.cookies = dict(cookies)
        self.csrf = cookies.get("__csrf", "")
        self._pyncm_modules: dict[str, Any] | None = None
        self._pyncm_import_attempted = False
        self._pyncm_error = ""
        self.session.headers.update(
            {
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                "Connection": "keep-alive",
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": MUSIC_HOST,
                "Referer": f"{MUSIC_HOST}/",
                "User-Agent": USER_AGENT,
            }
        )
        for name, value in cookies.items():
            self.session.cookies.set(name, value, domain=".music.163.com", path="/")

    @classmethod
    def from_args(cls, args: argparse.Namespace) -> "NeteaseClient":
        cookies = load_cookies(cookie=args.cookie, cookie_file=args.cookie_file)
        if not cookies.get("MUSIC_U"):
            raise SystemExit(
                "Missing MUSIC_U cookie. Provide --cookie, NETEASE_COOKIE, or run login."
            )
        return cls(cookies=cookies, timeout=args.timeout, backend=args.backend)

    def account_profile(self) -> dict[str, Any]:
        modules = self.get_pyncm_modules()
        if modules:
            try:
                response = modules["GetCurrentLoginStatus"]()
                profile = response.get("profile")
                if isinstance(profile, dict):
                    return profile
                raise ApiError("pyncm login status did not include a profile.", response)
            except Exception as exc:
                self.handle_pyncm_failure("account profile", exc)

        response = self.post_weapi("/weapi/w/nuser/account/get", {})
        profile = response.get("profile")
        if not isinstance(profile, dict):
            raise ApiError("Login succeeded but account profile was not returned.", response)
        return profile

    def user_playlists(self, uid: int | None = None, limit: int = 1000, offset: int = 0) -> list[dict[str, Any]]:
        if uid is None:
            uid = int(self.account_profile()["userId"])
        modules = self.get_pyncm_modules()
        if modules:
            try:
                response = modules["GetUserPlaylists"](uid, offset=offset, limit=limit)
                playlists = response.get("playlist")
                if isinstance(playlists, list):
                    return playlists
                raise ApiError("pyncm playlist list was not returned.", response)
            except Exception as exc:
                self.handle_pyncm_failure("user playlists", exc)

        response = self.post_weapi(
            "/weapi/user/playlist",
            {
                "uid": uid,
                "limit": limit,
                "offset": offset,
                "includeVideo": True,
            },
        )
        playlists = response.get("playlist")
        if not isinstance(playlists, list):
            raise ApiError("Playlist list was not returned.", response)
        return playlists

    def playlist_detail(self, playlist_id: int) -> dict[str, Any]:
        modules = self.get_pyncm_modules()
        if modules:
            try:
                response = modules["GetPlaylistInfo"](playlist_id, limit=100000)
                playlist = response.get("playlist")
                if isinstance(playlist, dict):
                    return playlist
                raise ApiError("pyncm playlist detail was not returned.", response)
            except Exception as exc:
                self.handle_pyncm_failure("playlist detail", exc)

        response = self.post_weapi(
            "/weapi/v6/playlist/detail",
            {
                "id": playlist_id,
                "n": 100000,
                "s": 8,
            },
        )
        playlist = response.get("playlist")
        if not isinstance(playlist, dict):
            raise ApiError("Playlist detail was not returned.", response)
        return playlist

    def song_details(self, song_ids: list[int]) -> list[dict[str, Any]]:
        if not song_ids:
            return []
        modules = self.get_pyncm_modules()
        if modules:
            try:
                response = modules["GetTrackDetail"](song_ids)
                songs = response.get("songs")
                if isinstance(songs, list):
                    return songs
                raise ApiError("pyncm song details were not returned.", response)
            except Exception as exc:
                self.handle_pyncm_failure("song details", exc)

        response = self.post_weapi(
            "/weapi/v3/song/detail",
            {
                "c": json.dumps([{"id": song_id} for song_id in song_ids], separators=(",", ":")),
                "ids": json.dumps(song_ids, separators=(",", ":")),
            },
        )
        songs = response.get("songs")
        if not isinstance(songs, list):
            raise ApiError("Song details were not returned.", response)
        return songs

    def export_playlist(self, playlist_id: int, chunk_size: int = 500) -> dict[str, Any]:
        if chunk_size <= 0:
            raise SystemExit("--chunk-size must be greater than 0.")

        playlist = self.playlist_detail(playlist_id)
        track_ids = playlist.get("trackIds") or []
        ordered_ids = [int(item["id"]) for item in track_ids if isinstance(item, dict) and item.get("id")]

        songs_by_id: dict[int, dict[str, Any]] = {}
        for chunk in chunks(ordered_ids, chunk_size):
            for song in self.song_details(chunk):
                song_id = song.get("id")
                if song_id is not None:
                    songs_by_id[int(song_id)] = song

        tracks: list[dict[str, Any]] = []
        for index, song_id in enumerate(ordered_ids, 1):
            song = songs_by_id.get(song_id)
            if song:
                tracks.append(normalize_song(song, original_position=index))
            else:
                tracks.append(
                    {
                        "id": song_id,
                        "name": "",
                        "artist": "",
                        "artists": [],
                        "album": {},
                        "album_name": "",
                        "album_art_url": "",
                        "original_position": index,
                        "unavailable_detail": True,
                    }
                )

        return {
            "source": "netease-cloud-music",
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "playlist": normalize_playlist(playlist),
            "tracks": tracks,
        }

    def delete_playlist(self, playlist_id: int) -> dict[str, Any]:
        response = self._delete_playlist_pyncm(playlist_id)
        if isinstance(response, dict) and response.get("code") == 200:
            return response
        return self.post_weapi("/weapi/playlist/delete", {"pid": str(playlist_id)})

    def _delete_playlist_pyncm(self, playlist_id: int) -> dict[str, Any] | None:
        try:
            from pyncm import GetCurrentSession
            from pyncm.apis.playlist import SetRemovePlaylist
        except ImportError:
            return None
        try:
            GetCurrentSession().cookies.update(self.cookies)
            response = SetRemovePlaylist(playlist_id)
        except Exception as exc:
            print(f"Warning: pyncm could not delete playlist {playlist_id}: {exc}", file=sys.stderr)
            return None
        return response if isinstance(response, dict) else None

    def post_weapi(self, path: str, data: dict[str, Any]) -> dict[str, Any]:
        payload_data = dict(data)
        payload_data["csrf_token"] = self.csrf
        payload = build_weapi_payload(payload_data)
        url = f"{MUSIC_HOST}{path}"
        if "csrf_token=" not in url:
            separator = "&" if "?" in url else "?"
            url = f"{url}{separator}csrf_token={self.csrf}"

        response = self.session.post(url, data=payload, timeout=self.timeout)
        response.raise_for_status()
        body = response.json()
        code = body.get("code")
        if code not in (200, None):
            raise ApiError(f"NetEase API returned code {code}.", body)
        return body

    def get_pyncm_modules(self) -> dict[str, Any] | None:
        if self.backend == "weapi":
            return None
        if self._pyncm_import_attempted:
            return self._pyncm_modules

        self._pyncm_import_attempted = True
        try:
            from pyncm import GetCurrentSession
            from pyncm.apis.login import GetCurrentLoginStatus
            from pyncm.apis.playlist import GetPlaylistInfo
            from pyncm.apis.track import GetTrackDetail
            from pyncm.apis.user import GetUserPlaylists
        except ImportError as exc:
            self._pyncm_error = str(exc)
            if self.backend == "pyncm":
                raise SystemExit(
                    "pyncm backend requested, but pyncm is not installed. Run:\n"
                    "python -m pip install -r requirements-pyncm.txt\n\n"
                    "Or use --backend weapi."
                ) from exc
            return None

        pyncm_session = GetCurrentSession()
        pyncm_session.cookies.update(self.cookies)
        self._pyncm_modules = {
            "GetCurrentLoginStatus": GetCurrentLoginStatus,
            "GetPlaylistInfo": GetPlaylistInfo,
            "GetTrackDetail": GetTrackDetail,
            "GetUserPlaylists": GetUserPlaylists,
        }
        return self._pyncm_modules

    def handle_pyncm_failure(self, label: str, exc: Exception) -> None:
        if self.backend == "pyncm":
            raise RuntimeError(f"pyncm failed while fetching {label}: {exc}") from exc
        self._pyncm_modules = None
        self.backend = "weapi"
        print(
            f"Warning: pyncm failed while fetching {label}; falling back to built-in weapi. "
            f"Reason: {exc}",
            file=sys.stderr,
        )


class ApiError(RuntimeError):
    def __init__(self, message: str, body: dict[str, Any]) -> None:
        detail = body.get("message") or body.get("msg") or body
        super().__init__(f"{message} Detail: {detail}")
        self.body = body


def command_login(args: argparse.Namespace) -> int:
    if not args.phone:
        raise SystemExit("Missing --phone or NETEASE_PHONE.")
    if not args.password and not args.md5_password:
        raise SystemExit("Missing --password, --md5-password, NETEASE_PASSWORD, or NETEASE_MD5_PASSWORD.")

    try:
        from pyncm import GetCurrentSession
        from pyncm.apis.login import LoginViaCellphone
    except ImportError as exc:
        raise SystemExit(
            "pyncm is required for login. Install the fork used by ncmp:\n"
            "python -m pip install -r requirements-pyncm.txt\n\n"
            "Alternative: copy cookies from your browser and use --cookie or NETEASE_COOKIE."
        ) from exc

    password_hash = args.md5_password or hashlib.md5(args.password.encode("utf-8")).hexdigest()
    result = LoginViaCellphone(args.phone, passwordHash=password_hash, ctcode=args.ctcode)
    if result.get("code") != 200:
        raise SystemExit(f"Login failed: {result.get('message') or result}")

    session = GetCurrentSession()
    cookies = {
        "MUSIC_U": session.cookies.get("MUSIC_U", ""),
        "__csrf": session.cookies.get("__csrf", ""),
    }
    if not cookies["MUSIC_U"]:
        raise SystemExit("Login completed but MUSIC_U cookie was not returned.")

    save_cookie_file(args.cookie_file, cookies)
    print(f"Saved cookies to {args.cookie_file}")
    return 0


def build_weapi_payload(data: dict[str, Any]) -> dict[str, str]:
    try:
        from Crypto.Cipher import AES
    except ImportError as exc:
        raise SystemExit(
            "NetEase weapi requests require pycryptodome. Run:\n"
            "python -m pip install -r requirements.txt"
        ) from exc

    random_key = random_string(16)
    first_key = "0CoJUm6Qyw8W8jud"
    iv = "0102030405060708"
    text = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
    params = aes_encrypt(aes_encrypt(text, first_key, iv, AES), random_key, iv, AES)
    return {
        "params": params,
        "encSecKey": rsa_encrypt(random_key),
    }


def aes_encrypt(text: str, key: str, iv: str, aes_module: Any) -> str:
    cipher = aes_module.new(key.encode("utf-8"), aes_module.MODE_CBC, iv.encode("utf-8"))
    encrypted = cipher.encrypt(pkcs7_pad(text.encode("utf-8")))
    return base64.b64encode(encrypted).decode("utf-8")


def pkcs7_pad(data: bytes) -> bytes:
    pad = 16 - len(data) % 16
    return data + bytes([pad]) * pad


def rsa_encrypt(text: str) -> str:
    pub_key = "010001"
    modulus = (
        "00e0b509f6259df8642dbc35662901477df22677ec152b5ff68ace615bb7b725152"
        "b3ab17a876aea8a5aa76d2e417629ec4ee341f56135fccf695280104e0312ecb"
        "da92557c93870114af6c9d05c4f7f0c3685b7a46bee255932575cce10b424d"
        "813cfe4875d3e82047b97ddef52741d546b8e289dc6935b3ece0462db0a22b8e7"
    )
    reversed_text = text[::-1]
    number = int(codecs.encode(reversed_text.encode("utf-8"), "hex_codec"), 16)
    encrypted = pow(number, int(pub_key, 16), int(modulus, 16))
    return format(encrypted, "x").zfill(256)


def random_string(length: int) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(random.choice(alphabet) for _ in range(length))


def load_cookies(cookie: str | None, cookie_file: Path | None) -> dict[str, str]:
    sources = [
        cookie,
        os.environ.get("NETEASE_COOKIE"),
        read_cookie_file(cookie_file),
    ]
    raw = next((source for source in sources if source), "")
    cookies = parse_cookie_payload(raw)

    music_u = first_env("NETEASE_MUSIC_U", "MUSIC_U")
    csrf = first_env("NETEASE_CSRF", "CSRF")
    if music_u:
        cookies["MUSIC_U"] = music_u
    if csrf:
        cookies["__csrf"] = csrf

    return cookies


def first_env(*names: str) -> str:
    for name in names:
        value = os.environ.get(name)
        if value and value.strip():
            return value.strip()
    return ""


def read_cookie_file(path: Path | None) -> str:
    if not path or not path.exists():
        return ""
    return path.read_text(encoding="utf-8").strip()


def parse_cookie_payload(raw: str | dict[str, Any]) -> dict[str, str]:
    if isinstance(raw, dict):
        return normalize_cookie_dict(raw)

    text = raw.strip()
    if not text:
        return {}

    if text.startswith("{"):
        data = json.loads(text)
        if not isinstance(data, dict):
            raise SystemExit("Cookie JSON must be an object.")
        return normalize_cookie_dict(data)

    return normalize_cookie_dict(parse_cookie_string(text))


def normalize_cookie_dict(data: dict[str, Any]) -> dict[str, str]:
    if isinstance(data.get("cookie"), str):
        parsed = parse_cookie_string(data["cookie"])
        parsed.update({key: value for key, value in data.items() if key != "cookie"})
        data = parsed

    aliases = {
        "Cookie_MUSIC_U": "MUSIC_U",
        "music_u": "MUSIC_U",
        "Cookie___csrf": "__csrf",
        "csrf": "__csrf",
        "CSRF": "__csrf",
    }
    cookies: dict[str, str] = {}
    for key, value in data.items():
        normalized_key = aliases.get(str(key), str(key))
        if value is None:
            continue
        text = unquote(str(value).strip())
        if text:
            cookies[normalized_key] = text
    return cookies


def parse_cookie_string(raw_cookie: str) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for part in raw_cookie.split(";"):
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key:
            cookies[key] = value
    return cookies


def save_cookie_file(path: Path, cookies: dict[str, str]) -> None:
    path.write_text(
        json.dumps(
            {
                "MUSIC_U": cookies.get("MUSIC_U", ""),
                "__csrf": cookies.get("__csrf", ""),
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def find_liked_playlist(
    playlists: list[dict[str, Any]],
    uid: int | None = None,
) -> dict[str, Any]:
    """Return the account's 我喜欢的音乐 playlist.

    NetEase marks that special playlist with specialType == 5. If that field is
    missing, fall back to an owned playlist whose name ends with 喜欢的音乐.
    """
    owned = [item for item in playlists if playlist_owned_by(item, uid)]

    for item in owned:
        if is_liked_special_type(item.get("specialType")):
            return item

    for item in owned:
        name = str(item.get("name") or "").strip()
        if name == "我喜欢的音乐" or name.endswith("喜欢的音乐"):
            return item

    raise SystemExit(
        "Could not find the liked-songs playlist. "
        "Pass --playlist-id, or confirm the account can see 我喜欢的音乐."
    )


def playlist_owned_by(playlist: dict[str, Any], uid: int | None) -> bool:
    if uid is None:
        return True
    creator = playlist.get("creator")
    if not isinstance(creator, dict):
        return True
    creator_id = creator.get("userId")
    if creator_id in (None, ""):
        return True
    try:
        return int(creator_id) == int(uid)
    except (TypeError, ValueError):
        return True


def is_liked_special_type(value: Any) -> bool:
    try:
        return int(value) == 5
    except (TypeError, ValueError):
        return False


def normalize_playlist(playlist: dict[str, Any]) -> dict[str, Any]:
    creator = playlist.get("creator") if isinstance(playlist.get("creator"), dict) else {}
    return {
        "id": playlist.get("id"),
        "name": playlist.get("name", ""),
        "description": playlist.get("description", ""),
        "trackCount": playlist.get("trackCount"),
        "playCount": playlist.get("playCount"),
        "coverImgUrl": playlist.get("coverImgUrl", ""),
        "creator": {
            "userId": creator.get("userId"),
            "nickname": creator.get("nickname", ""),
        },
    }


def normalize_song(song: dict[str, Any], original_position: int) -> dict[str, Any]:
    album = song.get("al") or song.get("album") or {}
    artists = song.get("ar") or song.get("artists") or []
    normalized_artists = [
        {
            "id": artist.get("id"),
            "name": artist.get("name", ""),
        }
        for artist in artists
        if isinstance(artist, dict)
    ]
    album_name = album.get("name", "") if isinstance(album, dict) else ""
    album_art_url = album.get("picUrl", "") if isinstance(album, dict) else ""
    return {
        "id": song.get("id"),
        "name": song.get("name", ""),
        "duration_ms": song.get("dt") or song.get("duration"),
        "artist": " / ".join(artist["name"] for artist in normalized_artists if artist["name"]),
        "artists": normalized_artists,
        "album": {
            "id": album.get("id") if isinstance(album, dict) else None,
            "name": album_name,
            "picUrl": album_art_url,
            "pic": album.get("pic") if isinstance(album, dict) else None,
            "pic_str": album.get("pic_str") if isinstance(album, dict) else None,
        },
        "album_name": album_name,
        "album_art_url": album_art_url,
        "publish_time": song.get("publishTime"),
        "fee": song.get("fee"),
        "popularity": song.get("pop"),
        "original_position": original_position,
    }


def chunks(items: list[int], size: int) -> list[list[int]]:
    return [items[index : index + size] for index in range(0, len(items), size)]


def write_export(path: Path, export: dict[str, Any]) -> None:
    if path.suffix.lower() == ".csv":
        write_tracks_csv(path, export["tracks"])
    else:
        write_json(path, export)


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def write_tracks_csv(path: Path, tracks: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "original_position",
        "id",
        "name",
        "artist",
        "album_name",
        "album_art_url",
        "duration_ms",
        "publish_time",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=fields)
        writer.writeheader()
        for track in tracks:
            writer.writerow({field: track.get(field, "") for field in fields})


def print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def print_playlist_table(playlists: list[dict[str, Any]]) -> None:
    print(f"{'id':<14} {'tracks':>6}  name")
    for item in playlists:
        print(f"{str(item.get('id', '')):<14} {str(item.get('trackCount', '')):>6}  {item.get('name', '')}")


def print_export_preview(export: dict[str, Any], limit: int) -> None:
    playlist = export.get("playlist", {})
    print(f"Playlist: {playlist.get('name', '')} ({playlist.get('id', '')})")
    for track in export["tracks"][: max(0, limit)]:
        print(
            f"{track.get('original_position', ''):>4}. "
            f"{track.get('name', '')} - {track.get('artist', '')} "
            f"[{track.get('album_name', '')}]"
        )


def import_requests() -> Any:
    try:
        import requests
    except ImportError as exc:
        raise SystemExit("requests is required. Run: python -m pip install -r requirements.txt") from exc
    return requests


if __name__ == "__main__":
    raise SystemExit(main())
