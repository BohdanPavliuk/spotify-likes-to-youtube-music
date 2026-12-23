# Spotify likes to YouTube Music

A single-file script, `likes.py`, that turns Spotify liked songs into real likes (not a playlist) on YouTube Music. User-facing docs are in `README.md`. Personal notes and the current state of a transfer go in `CLAUDE.local.md`, which is not committed.

## Rules

- Never read, print or copy `~/spotify-to-ytmusic/spotify_login.json` or `youtube_login.json`. They are live logins and work like passwords. Never ask the user to paste cookies or a copied cURL request into the chat.
- `~/spotify-to-ytmusic/progress.json` may be read. It holds every match, candidate and status, so there is no need to ask for terminal output.
- Run commands that like songs (`run`, `y` in `test`, choices in `review`) only after the user agrees. There is no unlike command.
- Do not delete `progress.json`: without it the script searches every song again.
- Do not shorten the pauses between songs or run two copies at once, because YouTube Music rate-limits.
- Do not put code in `~/spotify-to-ytmusic/` or add it to git.

## Files

- `likes.py`: the whole script. Dependencies are in its inline script header, and uv installs them.
- `test_likes.py`: offline tests with simulated accounts in a temporary folder. Run `uv run test_likes.py` after every code change.
- `README.md`: setup and usage for users.

## Running it from Claude Code

- `review` and both logins are interactive. The user runs them in their own terminal. `login-youtube` reads the clipboard.
- `test` and `hidden` can run with `< /dev/null`: they print everything and stop at the question with `Stopped`. `test` still saves the matches it found.
- `run` takes at least 30 minutes per 1000 songs. Run it in the background. Its output is buffered when redirected, so follow progress through the statuses in `progress.json`.
- `status` and `verify` only read.
- If `run` stops with an expired YouTube login, the user has to run `login-youtube` again.

## How it works

1. Reads `GET /me/tracks` from the oldest like, to keep the order on YouTube Music.
2. Searches each song with `ytmusicapi`: twice among songs, then among videos.
3. `compare()` checks title, artist, length (within 7 seconds) and version (live, remix, cover…). It also compares Cyrillic in transliteration, maps artist aliases through `ARTIST_ALIASES`, and treats remasters as the same song.
4. A sure match is liked with `rate_song`. Anything doubtful goes to `review` and is never liked automatically.
5. Progress is saved after every song. Statuses: `matched`, `liked`, `review`, `skipped`. Each search result stores the `MATCHER` version. Raise `MATCHER` whenever matching changes: `run` then searches again, once, the songs that an older version left for review.

## Why it is built this way

- **YouTube Music has no official API**, so the script uses the unofficial `ytmusicapi`, pinned to 1.12.4.
- **The YouTube login uses a copied browser request, not OAuth**, because of https://github.com/sigma67/ytmusicapi/issues/813. The Incognito window must be closed right after copying, without signing out. If it stays open, it refreshes its cookies, and the copied login stops working within hours.
- **The Spotify login uses PKCE**, so no client secret is stored. The redirect URI is `http://127.0.0.1:8888/callback`: Spotify does not accept `localhost`.
- **`hidden` matches the two Spotify lists by position and date, not by id.** With `market` set, Spotify can return the id of a replacement track, and the `linked_from` field was removed in February 2026.
- **The clipboard** is read with `pbpaste` on macOS, PowerShell on Windows, and `wl-paste`, `xclip` or `xsel` on Linux. Without any of them, the user pastes the request into the terminal.
