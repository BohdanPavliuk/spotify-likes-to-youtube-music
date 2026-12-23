# /// script
# requires-python = ">=3.10"
# dependencies = ["ytmusicapi==1.12.4", "requests>=2.31"]
# ///
"""Turn Spotify liked songs into real likes on YouTube Music.

    uv run likes.py test            match your 20 oldest likes, show them, ask before liking
    uv run likes.py run             do everything that is left (safe to stop and restart)
    uv run likes.py review          decide the doubtful matches one by one
    uv run likes.py hidden          list likes that Spotify says you cannot play, and choose what to do
    uv run likes.py status          show counts
    uv run likes.py verify          compare with what YouTube Music shows as liked
    uv run likes.py login-spotify   redo the Spotify login
    uv run likes.py login-youtube   redo the YouTube Music login

Logins and progress are kept in ~/spotify-to-ytmusic on this computer only.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import random
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import time
import unicodedata
import webbrowser
from collections import Counter
from difflib import SequenceMatcher
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import requests
from ytmusicapi import YTMusic
from ytmusicapi import setup as ytm_setup
from ytmusicapi.exceptions import YTMusicError, YTMusicGatedError

HOME = Path.home() / "spotify-to-ytmusic"
PORT = 8888
REDIRECT = f"http://127.0.0.1:{PORT}/callback"
PAUSE = (1.0, 2.5)  # seconds between songs, picked at random
RATE_LIMIT_WAITS = (60, 300, 900)  # seconds
MAX_FAILURES_IN_A_ROW = 5


class Stop(Exception):
    """End the run with a message the user can act on. Progress is already saved."""


class SongFailed(Exception):
    """This one song did not work. Try it again on the next run."""


# ---------------------------------------------------------------- files

def save_json(name: str, data) -> None:
    HOME.mkdir(mode=0o700, exist_ok=True)
    tmp = HOME / (name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, HOME / name)  # atomic, so stopping mid-write loses nothing


def load_json(name: str, default=None):
    path = HOME / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


# ---------------------------------------------------------------- Spotify

def spotify_login() -> dict:
    old = load_json("spotify_login.json", {})
    print("\n--- Spotify login ---")
    if old.get("client_id"):
        client_id = input(f"Client ID [Enter keeps {old['client_id'][:6]}...]: ").strip() or old["client_id"]
    else:
        client_id = input("Paste the Client ID of your Spotify developer app: ").strip()
    if not re.fullmatch(r"[0-9a-f]{32}", client_id):
        raise Stop("That is not a Client ID. It is 32 characters, digits and letters a to f.")

    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    answer: dict = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlparse(self.path)
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            ok = url.path == "/callback" and query.get("state") == state
            if ok:
                answer.update(query)
            self.send_response(200 if ok else 404)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Done. You can close this tab and go back to Terminal." if ok else b"Not found")

        def log_message(self, *args):
            pass

    try:
        server = HTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        raise Stop(f"Port {PORT} is in use by another program. Close it and try again.")
    url = "https://accounts.spotify.com/authorize?" + urlencode({
        "client_id": client_id, "response_type": "code", "redirect_uri": REDIRECT,
        "scope": "user-library-read", "state": state,
        "code_challenge_method": "S256", "code_challenge": challenge,
    })
    print("Opening Spotify in your browser. If nothing opens, use this link:\n" + url)
    webbrowser.open(url)
    server.timeout = 5
    deadline = time.time() + 300
    try:
        while not answer and time.time() < deadline:
            server.handle_request()
    finally:
        server.server_close()
    if "code" not in answer:
        raise Stop("Spotify login did not finish: " + answer.get("error", "no answer within 5 minutes"))
    return spotify_token(client_id, {
        "grant_type": "authorization_code", "code": answer["code"],
        "redirect_uri": REDIRECT, "code_verifier": verifier,
    })


def spotify_token(client_id: str, form: dict, old_refresh: str = "") -> dict:
    r = requests.post("https://accounts.spotify.com/api/token", data={**form, "client_id": client_id}, timeout=30)
    if r.status_code in (400, 401):
        raise Stop(f"Spotify refused the login ({r.text[:200]}).\nRun: uv run likes.py login-spotify")
    r.raise_for_status()
    body = r.json()
    login = {
        "client_id": client_id, "access_token": body["access_token"],
        "refresh_token": body.get("refresh_token") or old_refresh,
        "expires_at": time.time() + body["expires_in"] - 60,
    }
    save_json("spotify_login.json", login)
    return login


def fetch_spotify_likes(check_playable: bool = False) -> list[dict]:
    """All liked songs, oldest like first.

    check_playable adds "playable" (True, False or None if Spotify does not say). Spotify may then
    answer with the id of a replacement track, so do not use those ids to look up progress.
    """
    login = load_json("spotify_login.json")
    if not login or "refresh_token" not in login:
        login = spotify_login()
    elif login["expires_at"] < time.time():
        login = spotify_token(login["client_id"], {
            "grant_type": "refresh_token", "refresh_token": login["refresh_token"]}, login["refresh_token"])

    songs, url = [], "https://api.spotify.com/v1/me/tracks?limit=50"
    if check_playable:
        url += "&market=from_token"
    tries = 0
    while url:
        r = requests.get(url, headers={"Authorization": "Bearer " + login["access_token"]}, timeout=30)
        if r.status_code == 429 or r.status_code >= 500:
            wait = int(r.headers.get("Retry-After", 5 * (tries + 1)))
            tries += 1
            if tries > 5 or wait > 120:
                raise Stop(f"Spotify asks us to wait {wait} seconds. Run the same command again later.")
            time.sleep(wait + 1)
            continue
        if r.status_code == 401:
            raise Stop("The Spotify login has expired. Run: uv run likes.py login-spotify")
        if r.status_code == 403:
            raise Stop("Spotify refused access. Check that the developer app belongs to the same account "
                       f"and that the account has Premium.\nSpotify said: {r.text[:200]}")
        r.raise_for_status()
        tries = 0
        page = r.json()
        for item in page["items"]:
            t = item.get("track")
            if not t or not t.get("name"):
                continue
            songs.append({
                "id": t.get("id") or t.get("uri"),
                "title": t["name"],
                "artists": [a["name"] for a in t["artists"] if a.get("name")],
                "album": (t.get("album") or {}).get("name") or "",
                "seconds": round(t["duration_ms"] / 1000),
                "explicit": bool(t.get("explicit")),
                "added_at": item["added_at"],
                **({"playable": t.get("is_playable")} if check_playable else {}),
            })
        print(f"\r{'Checking which ones you can play' if check_playable else 'Reading Spotify likes'}: "
              f"{len(songs)} of {page['total']}", end="", flush=True)
        url = page.get("next")
    print()
    songs.reverse()  # Spotify returns the newest first
    return songs


# ---------------------------------------------------------------- YouTube Music login

# Clipboard commands per system: (read, clear). The first one that exists is used.
CLIPBOARD = {
    "darwin": [(["pbpaste"], ["pbcopy"])],
    "win32": [(["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
               ["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value $null"])],
    "linux": [(["wl-paste", "--no-newline"], ["wl-copy", "--clear"]),
              (["xclip", "-selection", "clipboard", "-o"], ["xclip", "-selection", "clipboard", "-i"]),
              (["xsel", "--clipboard", "--output"], ["xsel", "--clipboard", "--clear"])],
}


def clipboard_tools() -> tuple[list[str], list[str]] | None:
    for read, clear in CLIPBOARD.get(sys.platform, []):
        if shutil.which(read[0]):
            return read, clear
    return None


def read_clipboard() -> str:
    tools = clipboard_tools()
    if tools:
        try:
            return subprocess.run(tools[0], capture_output=True, text=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError):
            pass
    print("Could not read the clipboard. Paste the copied request here, then press Enter on an empty line:")
    lines = []
    while (line := input()).strip():
        lines.append(line)
    return "\n".join(lines)


def clear_clipboard() -> None:
    tools = clipboard_tools()
    if tools:
        try:
            subprocess.run(tools[1], input="", text=True, check=False, capture_output=True)
        except OSError:
            pass


def headers_from_copied(text: str) -> dict:
    """Read headers from 'Copy as cURL' or from copied raw request headers."""
    headers: dict[str, str] = {}
    if text.lstrip().startswith("curl"):
        try:
            words = shlex.split(text.replace("\\\n", " ").replace(" $'", " '"))
        except ValueError:
            raise Stop("The copied text looks cut off. Copy the request again.")
        for flag, value in zip(words, words[1:]):
            if flag in ("-H", "--header") and ":" in value:
                name, _, content = value.partition(":")
                headers[name.strip().lower()] = content.strip()
            elif flag in ("-b", "--cookie"):
                headers["cookie"] = value.strip()
    else:
        for line in text.splitlines():
            name, sep, content = line.partition(": ")
            if sep and not name.startswith(":"):
                headers[name.strip().lower()] = content.strip()
    return headers


def clean_cookie(raw: str) -> str:
    """Drop cookies Python cannot parse. One bad cookie would hide the ones after it."""
    good = []
    for part in raw.split(";"):
        jar = SimpleCookie()
        try:
            jar.load(part.strip().replace('"', ""))
        except CookieError:
            continue
        if jar:
            good.append(part.strip())
    return "; ".join(good)


def youtube_login() -> YTMusic:
    print("""
--- YouTube Music login ---
1. In Chrome, open a new Incognito window, go to https://music.youtube.com and sign in.
2. Open the developer tools (F12, or Option+Command+I on a Mac), choose the Network tab,
   and type  browse  in the filter box.
3. Click Library in YouTube Music. Lines starting with "browse" appear.
4. Right-click one of them, choose Copy, then "Copy as cURL" ("Copy as cURL (bash)" on Windows).
5. Close the Incognito window right away. Do not sign out in it, because that ends this login.
   A window left open keeps refreshing its cookies, and the copied login stops working within hours.
Do not paste the copied text into a chat or share it. It works like a password.
""")
    input("Press Enter here once it is copied... ")
    copied = headers_from_copied(read_clipboard())
    cookie = clean_cookie(copied.get("cookie", ""))
    if "__Secure-3PAPISID=" not in cookie:
        raise Stop("The clipboard has no signed-in YouTube Music request. Check that you are signed in, "
                   "copy a \"browse\" line, then run: uv run likes.py login-youtube")
    wanted = {"cookie": cookie, "x-goog-authuser": copied.get("x-goog-authuser", "0"),
              "authorization": "SAPISIDHASH filled-in-by-ytmusicapi"}
    if copied.get("x-goog-pageid"):  # set when a brand channel is selected
        wanted["x-goog-pageid"] = copied["x-goog-pageid"]
    auth = json.loads(ytm_setup(headers_raw="\n".join(f"{k}: {v}" for k, v in wanted.items())))
    yt = open_youtube(auth)
    save_json("youtube_login.json", auth)
    clear_clipboard()
    return yt


def open_youtube(auth: dict | None = None) -> YTMusic:
    auth = auth or load_json("youtube_login.json")
    if not auth:
        return youtube_login()
    try:
        yt = YTMusic(auth)
        name = yt.get_account_info()["accountName"]
    except requests.RequestException as e:
        raise Stop(f"Could not reach YouTube Music: {e}")
    except (YTMusicError, KeyError, TypeError, ValueError, IndexError):
        raise Stop("YouTube Music did not accept the login. It has probably expired.\n"
                   "Run: uv run likes.py login-youtube")
    print(f"Signed in to YouTube Music as {name}")
    return yt


def call_youtube(func, *args, **kwargs):
    """Call YouTube Music, waiting out rate limits and short outages."""
    slow = quick = 0
    while True:
        try:
            return func(*args, **kwargs)
        except YTMusicGatedError as e:
            raise Stop(f"YouTube Music wants you to confirm something first. Open it in the browser.\n{e}")
        except (YTMusicError, requests.RequestException, ValueError) as e:
            code = re.search(r"HTTP (\d+)", str(e))
            status = int(code.group(1)) if code else 0
            if status in (401, 403):
                raise Stop("The YouTube Music login has expired.\nRun: uv run likes.py login-youtube")
            if status == 429:
                if slow == len(RATE_LIMIT_WAITS):
                    raise Stop("YouTube Music is still limiting us. Run the same command again in a few hours.")
                wait = RATE_LIMIT_WAITS[slow]
                slow += 1
                print(f"\n  YouTube Music asks us to slow down. Waiting {wait // 60} min.")
                time.sleep(wait)
            elif status == 0 or status >= 500:  # network trouble, server error or a broken answer
                if quick == 3:
                    raise SongFailed(str(e).splitlines()[0])
                quick += 1
                time.sleep(5 * quick)
            else:
                raise SongFailed(str(e).splitlines()[0])
        except (KeyError, TypeError, IndexError, AttributeError) as e:
            raise SongFailed(f"ytmusicapi could not read the answer ({type(e).__name__}: {e})")


# ---------------------------------------------------------------- matching

CYRILLIC = {
    "а": "a", "б": "b", "в": "v", "г": "h", "ґ": "g", "д": "d", "е": "e", "є": "ie", "ж": "zh", "з": "z",
    "и": "y", "і": "i", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s",
    "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch", "ъ": "",
    "ы": "y", "ь": "", "э": "e", "ю": "iu", "я": "ia",
}
# A different version of a song is a different song, so these must agree on both sides.
VERSION_WORDS = re.compile(
    r"\b(live|remix|rmx|mix|acoustic|instrumental|karaoke|cover|demo|sped up|slowed|nightcore|reverb|"
    r"orchestral|unplugged|a ?cappella|edit|extended|rework|bootleg|vip|8d|tribute|"
    r"ремикс|ремікс|кавер|караоке|акустика|наживо)\b")
SAME_VERSION = re.compile(r"\b(original mix|album version|single version|original version)\b")
NOISE = re.compile(
    r"\b(\d{4} )?(digital(ly)? )?remaster(ed)?( version)?( \d{4})?\b|\b(official|lyrics?|music) (video|audio)\b|"
    r"\bofficial music video\b|\bofficial\b|\blyrics?\b|\bvisuali[sz]er\b|\boriginal motion picture soundtrack\b")
FEATURED = re.compile(r"[\(\[]\s*(feat\.?|ft\.?|featuring|with)\s[^\)\]]*[\)\]]|\s(feat\.?|ft\.|featuring)\s[^\(\[\-]*", re.I)


def plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"['’`ʼ]", "", text).replace("&", " and ")
    return " ".join(re.sub(r"[^\w]+|_", " ", text).split())


# One artist under different names: YouTube Music often writes Boombox in Cyrillic.
ARTIST_ALIASES = {"бумбокс": "boombox"}
# Bump when matching changes, so run searches again the songs an older version left for review.
MATCHER = 2


def plain_artist(name: str) -> str:
    return " ".join(ARTIST_ALIASES.get(w, w) for w in plain(name).split())


def plain_title(title: str) -> str:
    text = plain(FEATURED.sub(" ", title))
    cleaned = " ".join(NOISE.sub(" ", SAME_VERSION.sub(" ", text)).split())
    return cleaned or text or title.casefold()


def latin(text: str) -> str:
    return "".join(CYRILLIC.get(c, c) for c in text)


def similar(a: str, b: str) -> float:
    if a == b:
        return 1.0
    score = SequenceMatcher(None, a, b, autojunk=False).ratio()
    la, lb = latin(a), latin(b)
    if (la, lb) != (a, b):
        score = max(score, SequenceMatcher(None, la, lb, autojunk=False).ratio())
    # Different numbers mean different songs: "Part 1" is not "Part 2".
    if re.findall(r"\d+", a) != re.findall(r"\d+", b):
        score = min(score, 0.8)
    return score


def versions(title: str) -> Counter:
    return Counter(m.group(1) for m in VERSION_WORDS.finditer(plain_title(title)))


def compare(song: dict, found: dict) -> tuple[float, bool]:
    """Return a score for ranking, and whether the match is safe to like without asking."""
    names = [a["name"] for a in found.get("artists") or [] if a.get("name")]
    found_title = found.get("title") or ""
    if found.get("resultType") == "video" and " - " in found_title:  # "Artist - Title"
        left, right = found_title.split(" - ", 1)
        if any(similar(plain_artist(left), plain_artist(a)) > 0.85 for a in song["artists"]):
            found_title = right
    title = similar(plain_title(song["title"]), plain_title(found_title))

    wanted = [plain_artist(a) for a in song["artists"]] or [""]
    offered = [plain_artist(n) for n in names] + [plain_artist(" ".join(names))]
    artist = max(similar(w, o) for w in wanted for o in offered)

    seconds = found.get("duration_seconds")
    gap = abs(seconds - song["seconds"]) if seconds else None
    length = 0.0 if gap is None else max(0.0, 1 - max(0, gap - 2) / 20)

    album = plain((found.get("album") or {}).get("name") or "")
    same_album = bool(album) and similar(album, plain(song["album"])) > 0.85
    same_version = versions(song["title"]) == versions(found_title)
    live_album = "live" in album.split() and "live" not in plain(song["title"] + " " + song["album"]).split()

    score = 0.45 * title + 0.35 * artist + 0.2 * length + 0.05 * same_album
    score += 0.02 * (bool(found.get("isExplicit")) == song["explicit"])
    score -= 0.2 * (not same_version) + 0.1 * live_album
    trusted = found.get("resultType") != "video" or found.get("videoType") in (
        "MUSIC_VIDEO_TYPE_OMV", "MUSIC_VIDEO_TYPE_ATV")
    sure = (title >= 0.9 and artist >= 0.85 and gap is not None and gap <= 7
            and same_version and not live_album and trusted)
    return round(score, 3), sure


def find_match(yt: YTMusic, song: dict) -> tuple[dict | None, list[dict]]:
    """Return (confident match or None, best candidates)."""
    if not song["artists"]:
        return None, []
    title = " ".join(FEATURED.sub(" ", song["title"]).split())
    seen: dict[str, dict] = {}
    for query, kind in ((f"{title} {song['artists'][0]}", "songs"),
                        (f"{song['artists'][0]} {song['title']} {song['album']}", "songs"),
                        (f"{song['artists'][0]} {title}", "videos")):
        for r in call_youtube(yt.search, query, filter=kind, limit=10)[:10]:
            if not r.get("videoId") or r["videoId"] in seen:
                continue
            score, sure = compare(song, r)
            seen[r["videoId"]] = {
                "videoId": r["videoId"], "title": r.get("title") or "",
                "artists": ", ".join(a["name"] for a in r.get("artists") or [] if a.get("name")),
                "seconds": r.get("duration_seconds"), "score": score, "sure": sure,
            }
        sure = [c for c in seen.values() if c["sure"]]
        if sure:
            return max(sure, key=lambda c: c["score"]), []
    ranked = sorted(seen.values(), key=lambda c: -c["score"])
    return None, [c for c in ranked if c["score"] > 0.4][:4]


# ---------------------------------------------------------------- commands
# Progress per Spotify song id: "matched" (found, not liked yet), "liked", "review" or "skipped".

def clock(seconds) -> str:
    return f"{seconds // 60}:{seconds % 60:02d}" if seconds else "?:??"


def describe(song: dict) -> str:
    return f"{', '.join(song['artists']) or 'Unknown artist'} - {song['title']} ({clock(song['seconds'])})"


def liked_on_youtube(yt: YTMusic) -> set[str]:
    tracks = call_youtube(yt.get_liked_songs, limit=10000)["tracks"]
    return {t["videoId"] for t in tracks if t.get("videoId")}


def transfer(limit: int | None = None, ask: bool = False) -> None:
    songs = fetch_spotify_likes()
    yt = open_youtube()
    progress = load_json("progress.json", {})
    def stale(entry: dict) -> bool:
        return entry["status"] == "review" and entry.get("matcher", 1) < MATCHER

    todo = [s for s in songs if s["id"] not in progress or progress[s["id"]]["status"] == "matched"
            or stale(progress[s["id"]])]
    print(f"{len(songs)} liked songs on Spotify, {len(todo)} still to do")
    todo = todo[:limit]
    if not todo:
        return summary(progress)
    try:
        already = liked_on_youtube(yt)
    except SongFailed as e:
        print(f"Could not read your current YouTube Music likes, continuing without them ({e})")
        already = set()

    def like(song: dict, entry: dict) -> None:
        if entry["match"]["videoId"] not in already:
            call_youtube(yt.rate_song, entry["match"]["videoId"], "LIKE")
            already.add(entry["match"]["videoId"])
        entry["status"] = "liked"
        save_json("progress.json", progress)

    failures = 0
    for n, song in enumerate(todo, 1):
        try:
            entry = progress.get(song["id"])
            if entry is None or stale(entry):
                match, candidates = find_match(yt, song)
                entry = {"song": song, "status": "matched" if match else "review",
                         "match": match, "candidates": candidates, "matcher": MATCHER,
                         **({"hidden": True} if entry and entry.get("hidden") else {})}
                progress[song["id"]] = entry
                save_json("progress.json", progress)
            m = entry["match"]
            print(f"[{n}/{len(todo)}] {describe(song)}")
            print(f"      -> {m['artists']} - {m['title']} ({clock(m['seconds'])})" if m
                  else "      ?  no sure match, kept for review")
            if m and not ask:
                like(song, entry)
            failures = 0
        except SongFailed as e:
            failures += 1
            print(f"[{n}/{len(todo)}] {describe(song)}\n      !  failed, will retry next run: {e}")
            if failures == MAX_FAILURES_IN_A_ROW:
                raise Stop(f"{failures} songs in a row failed, so something is wrong. Last error: {e}")
        if n < len(todo):
            time.sleep(random.uniform(*PAUSE))

    if ask:
        ready = [s for s in todo if progress.get(s["id"], {}).get("status") == "matched"]
        if ready and input(f"\nLike these {len(ready)} matched songs on YouTube Music? [y/N] ").lower() == "y":
            for song in ready:
                try:
                    like(song, progress[song["id"]])
                except SongFailed as e:
                    print(f"  !  {describe(song)} failed, will retry next run: {e}")
                time.sleep(random.uniform(*PAUSE))
    summary(progress)


def review() -> None:
    progress = load_json("progress.json", {})
    waiting = [e for e in progress.values() if e["status"] == "review"]
    if not waiting:
        return print("Nothing to review.")
    yt = open_youtube()
    print(f"{len(waiting)} songs to check. For each one, type:\n"
          "  a number to like that song      o + number to listen first, for example o1\n"
          "  a YouTube Music link to like it   s to skip the song for good\n"
          "  Enter to decide later             q to stop")
    for n, entry in enumerate(waiting, 1):
        options = entry["candidates"]
        print(f"\n[{n}/{len(waiting)}] {describe(entry['song'])}   album: {entry['song']['album']}")
        for i, c in enumerate(options, 1):
            print(f"   {i}. {c['artists']} - {c['title']} ({clock(c['seconds'])})")
        if not options:
            print("   nothing similar found")
        while True:
            answer = input("> ").strip()
            pick = None
            opened = re.fullmatch(r"o\s*(\d+)", answer)
            link = re.search(r"(?:[?&]v=|youtu\.be/)([\w-]{11})", answer)
            if answer == "q":
                return summary(progress)
            if answer == "":
                break
            if answer == "s":
                entry["status"] = "skipped"
                save_json("progress.json", progress)
                break
            if opened and 1 <= int(opened.group(1)) <= len(options):
                webbrowser.open("https://music.youtube.com/watch?v=" + options[int(opened.group(1)) - 1]["videoId"])
                continue
            if answer.isdecimal() and 1 <= int(answer) <= len(options):
                pick = options[int(answer) - 1]
            elif link:
                pick = {"videoId": link.group(1), "title": "(your link)", "artists": "", "seconds": None}
            if not pick:
                print("Not understood. Type a number, a link, s, q or Enter.")
                continue
            try:
                call_youtube(yt.rate_song, pick["videoId"], "LIKE")
            except SongFailed as e:
                print(f"That did not work: {e}")
                continue
            entry.update(status="liked", match=pick)
            save_json("progress.json", progress)
            break
    summary(progress)


def hidden() -> None:
    """List likes that Spotify marks as not playable, and choose whether to transfer them."""
    songs = fetch_spotify_likes()
    checked = fetch_spotify_likes(check_playable=True)
    if [s["added_at"] for s in songs] != [c["added_at"] for c in checked]:
        raise Stop("Your Spotify likes changed while reading them. Run the same command again.")

    first_seen: dict[tuple, dict] = {}
    twice = []
    for song in songs:
        key = (plain(song["title"]), plain(" ".join(song["artists"])))
        if key in first_seen:
            twice.append(song)
        first_seen.setdefault(key, song)
    if twice:
        print(f"\n{len(twice)} songs are liked more than once, for example from a single and an album:")
        for song in twice:
            print(f"  {describe(song)}   album: {song['album']}   liked {song['added_at'][:10]}")

    if all(c["playable"] is None for c in checked):
        return print("\nSpotify did not say which songs you can play, so this cannot find the hidden ones.")
    blocked = [s for s, c in zip(songs, checked) if c["playable"] is False]
    print(f"\n{len(blocked)} of {len(songs)} liked songs are marked by Spotify as not playable for you:")
    for song in blocked:
        print(f"  {describe(song)}   album: {song['album']}   liked {song['added_at'][:10]}")
    if not blocked:
        return

    progress = load_json("progress.json", {})
    answer = input("\nType  skip  to leave these out, or  include  to transfer them. Enter changes nothing: ")
    answer = answer.strip().lower()
    changed = 0
    for song in blocked:
        entry = progress.get(song["id"])
        if answer == "skip" and (entry is None or entry["status"] in ("matched", "review")):
            entry = entry or {"song": song, "match": None, "candidates": []}
            progress[song["id"]] = {**entry, "status": "skipped", "hidden": True,
                                    "before": entry.get("status")}
            changed += 1
        elif answer == "include" and entry and entry.get("hidden"):
            before = entry.pop("before")
            del entry["hidden"]
            if before:
                entry["status"] = before
            else:
                del progress[song["id"]]  # never searched for, so the next run does it
            changed += 1
    if answer in ("skip", "include"):
        save_json("progress.json", progress)
        already = sum(progress.get(s["id"], {}).get("status") == "liked" for s in blocked)
        print(f"{changed} songs changed." + (f" {already} were already liked on YouTube Music and stay liked."
                                              if already else ""))
    else:
        print("Nothing changed.")


def verify() -> None:
    progress = load_json("progress.json", {})
    there = liked_on_youtube(open_youtube())
    liked = [e for e in progress.values() if e["status"] == "liked"]
    missing = [e for e in liked if e["match"]["videoId"] not in there]
    print(f"{len(liked) - len(missing)} of {len(liked)} transferred songs show up as liked on YouTube Music")
    for e in missing:
        print(f"  missing: {describe(e['song'])}  https://music.youtube.com/watch?v={e['match']['videoId']}")


def summary(progress: dict) -> None:
    count = Counter(e["status"] for e in progress.values())
    print(f"\nLiked: {count['liked']}   Matched, not liked yet: {count['matched']}   "
          f"To review: {count['review']}   Skipped: {count['skipped']}")
    if count["review"]:
        print("Check the doubtful ones with: uv run likes.py review")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=[
        "test", "run", "review", "hidden", "status", "verify", "login-spotify", "login-youtube"])
    command = parser.parse_args().command
    try:
        {
            "test": lambda: transfer(limit=20, ask=True),
            "run": transfer,
            "review": review,
            "hidden": hidden,
            "status": lambda: summary(load_json("progress.json", {})),
            "verify": verify,
            "login-spotify": spotify_login,
            "login-youtube": youtube_login,
        }[command]()
    except (Stop, SongFailed) as e:
        print(f"\nStopped: {e}\nYour progress is saved.")
        return 1
    except requests.RequestException as e:
        print(f"\nStopped, network problem: {e}\nYour progress is saved.")
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nStopped. Your progress is saved. Run the same command to continue.")
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
