# Spotify likes to YouTube Music

Turns every song you liked on Spotify into a real like on YouTube Music: not a playlist, but a thumbs-up that shows in your YouTube Music likes. Likes are added from oldest to newest, so they keep your Spotify order.

- Searches each song and likes it only when title, artist, length and version (live, remix, cover…) all agree.
- Anything doubtful is kept for you to decide, never liked on a guess.
- Safe to stop and restart. Progress is saved after every song, and a later run picks up only your new Spotify likes.
- Songs you liked twice on Spotify (say, from a single and from an album) get one like.

It is one Python script. It runs on macOS, Windows and Linux and needs no server.

> YouTube Music has no official API. This uses the unofficial [ytmusicapi](https://github.com/sigma67/ytmusicapi) library, which can break when YouTube changes something.

## What you need

- A Spotify account and a YouTube Music account.
- Google Chrome, to copy the YouTube Music login once.
- [uv](https://docs.astral.sh/uv/). It runs the script and fetches Python and the dependencies by itself.

## Setup

### 1. Install uv (once)

macOS and Linux:

```
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Windows (PowerShell):

```
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Then open a new terminal.

### 2. Create a Spotify app (once)

The script reads your likes through the Spotify Web API, which needs an app of your own.

1. Open https://developer.spotify.com/dashboard and sign in with the account that has your likes.
2. Click **Create app**. Any name and description will do.
3. Under **Redirect URIs**, add exactly `http://127.0.0.1:8888/callback`. Spotify does not accept `localhost` here.
4. Tick **Web API**, accept the terms and save.
5. Copy the **Client ID**. You do not need the client secret.

### 3. Get the script

```
git clone https://github.com/BohdanPavliuk/spotify-likes-to-youtube-music.git
cd spotify-likes-to-youtube-music
```

Or download `likes.py` alone. It is the only file you need.

## Usage

### Try 20 songs first

```
uv run likes.py test
```

1. It asks for your Spotify Client ID and opens Spotify in the browser. Click **Agree**.
2. It explains how to connect YouTube Music: sign in from a Chrome Incognito window, copy one request from the developer tools, then close the window. It reads the copied request from the clipboard. If your system has no clipboard tool, you can paste the request into the terminal instead. On Linux, install `wl-clipboard`, `xclip` or `xsel` to use the clipboard.
3. It shows 20 of your oldest likes with the match found for each. Nothing is liked until you type `y`.

### Move everything

```
uv run likes.py run
```

This takes at least 30 minutes per 1000 songs, because the script pauses between songs so YouTube Music does not limit it. Keep the computer awake while it runs. Press Ctrl+C to stop at any time, and run the same command to continue.

### Decide the doubtful ones

```
uv run likes.py review
```

It shows each doubtful song with up to four candidates. Type a candidate's number, paste a YouTube Music link, or skip the song for good. Songs liked here go to the top of your YouTube Music likes, not to their original position.

### Check the result

```
uv run likes.py verify
```

Checks that every song the script liked shows up in your YouTube Music likes.

### All commands

| Command | What it does | Likes songs |
| --- | --- | --- |
| `uv run likes.py status` | Shows how many songs are in each status | no |
| `uv run likes.py test` | Matches 20 of the oldest songs left, asks before liking | after `y` |
| `uv run likes.py run` | Does everything that is left | yes |
| `uv run likes.py review` | Lets you decide the doubtful matches one by one | the ones you pick |
| `uv run likes.py verify` | Compares with your YouTube Music likes | no |
| `uv run likes.py hidden` | Lists likes Spotify hides from you, asks whether to transfer them | no |
| `uv run likes.py login-spotify` | Redoes the Spotify login | no |
| `uv run likes.py login-youtube` | Redoes the YouTube Music login | no |

There is no command to remove likes. If you need to undo one, remove it in YouTube Music.

## If Spotify shows fewer likes than the script finds

The Spotify app hides liked songs that are no longer available in your country or for your account, but the API still returns them. `uv run likes.py hidden` lists them and asks:

- `skip`: leave them out;
- `include`: transfer them too;
- Enter: change nothing. These songs are then transferred like the rest.

It also lists songs you liked more than once.

## If it stops

| It says | Do this |
| --- | --- |
| The YouTube Music login has expired | `uv run likes.py login-youtube`, then `run` again |
| The Spotify login has expired | `uv run likes.py login-spotify`, then `run` again |
| YouTube Music is still limiting us | Wait a few hours, then `run` again |
| YouTube Music wants you to confirm something | Open YouTube Music in the browser and do what it asks |

The YouTube Music login can stop working after a few hours. It lasts longest when you close the Incognito window right after copying the request, without signing out.

## Your data

- Everything runs on your computer. Logins and progress are kept in the `spotify-to-ytmusic` folder in your home folder, and are sent only to Spotify and YouTube. On macOS and Linux only your user can read them.
- `spotify_login.json` and `youtube_login.json` there work like passwords. Never share them or the request you copied from the browser.
- `progress.json` holds every match and decision. Deleting it makes the script search all songs again. It never removes a like.

## How matching works

1. Reads your Spotify likes from the oldest.
2. Searches YouTube Music three times: twice among songs, then among videos.
3. Compares title, artist, length (within 7 seconds) and version words. Remasters count as the same song, and a live, remix or cover version does not. Cyrillic is also compared in transliteration. Artists known under different names (for example Boombox and БумБокс) are listed in `ARTIST_ALIASES` in `likes.py`.
4. Likes a song only when it is sure of the match. Anything else waits for `review`.

To add another artist alias, add it to `ARTIST_ALIASES` and raise `MATCHER` by one. The next `run` then searches the songs that are waiting for review once more.

## Development

```
uv run test_likes.py
```

The tests simulate both accounts in a temporary folder, so they never touch real logins. They need port 8888 to be free.

Why some things are done this way:

- **The YouTube Music login uses a copied browser request, not OAuth.** OAuth in ytmusicapi has an open bug: https://github.com/sigma67/ytmusicapi/issues/813
- **The Spotify login uses PKCE**, so no client secret is stored.
- **`hidden` matches the two Spotify lists by position and date, not by id.** With `market` set, Spotify can return the id of a replacement track, and it removed the `linked_from` field in February 2026.
- **ytmusicapi is pinned to 1.12.4**, because the library breaks whenever YouTube changes something.

## License

MIT, see [LICENSE](LICENSE).
