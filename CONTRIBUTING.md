# Contributing

Thanks for having a look. Issues and pull requests are welcome in English or Spanish.

For something small, send the pull request straight away. If it changes how the app works, open an issue first so we can agree on it before you spend time.

Never put real credentials in an issue, a test or a screenshot: no server address, no username, no password, no M3U link.

## Getting it running

You need Python 3.9 or later and ffmpeg. There is nothing else to install and no build step.

```bash
git clone https://github.com/eibidia/IPTV-Downloader.git
cd IPTV-Downloader
python3 -m iptv_downloader --demo
```

The demo has its own provider and its own temporary folder, so you can break things without touching your real queue. The page is read from disk on every request: change a file in `web/`, reload the browser and there it is. For changes in Python you have to restart.

If you'd like to work with your own account but away from your everyday settings, give it another folder with `--data-dir`.

## Running the tests

```bash
python3 -m unittest
```

Many of them make real videos with ffmpeg, so the whole lot takes a minute or two. When you're in the middle of something, run only what you're touching:

```bash
python3 -m unittest tests.test_sources
python3 -m unittest tests.test_optimize.Sizes
```

Without ffmpeg, the tests that need it are skipped. Two others only run on GitHub, because they use the computer's real keyring and its real trash.

## How the code is laid out

The app is a small web server that listens on your own computer, and a page that talks to it. Python's standard library on one side, plain JavaScript on the other.

| File | What it does |
|---|---|
| `cli.py` | Starts and stops the app, and makes sure there's only one copy |
| `server.py` | Serves the page and answers its requests |
| `app.py` | The state of the app, its settings and its threads |
| `session.py` | Signing in and out |
| `sources.py` | Reads a provider: the Xtream Codes API and M3U lists |
| `net.py` | Requests and downloads, with redirects and resuming |
| `catalogue.py` | Movies, series and the series being followed |
| `downloads.py` | The queue and the download thread |
| `converting.py` | From what arrives to an MP4 |
| `media.py` | What ffmpeg can do and what's inside a file |
| `optimize.py` | Sizes, qualities and ffmpeg arguments. It runs nothing, so it's easy to test |
| `optimizing.py` | Measures a video and does the work |
| `devices.py`, `devices.json` | The screens |
| `platforms.py` | Everything that changes between macOS, Windows and Linux |
| `names.py` | File and folder names |
| `demo/` | The made-up provider, which the tests also use |
| `web/` | The page: one HTML file, one style sheet, the modules in `js/` and the texts in `locales/` |
| `macos/` | Builds the Mac app |

## Adding a device

Add a line to [`devices.json`](iptv_downloader/devices.json), in its brand and near the phones of the same year:

```json
{"name": "Pixel 9", "size": [2424, 1080], "hdr": true, "year": 2024},
```

`size` is the resolution in pixels, long side first. On a foldable, use the inner screen. `hdr` is `true` when the maker says it plays HDR10. Include in the pull request a link to the maker's specifications.

## Adding a language

1. Copy `web/locales/en.json` with the code of the new language, for instance `fr.json`, and translate the values. What goes between braces, like `{title}`, stays as it is.
2. Add the language to `LANGS`, at the top of `web/js/i18n.js`.
3. Add the names of the folders to `FOLDERS`, in `names.py`.
4. Add the message for closed tabs to `CLOSED`, in `server.py`.

`python3 -m unittest tests.test_locales` tells you if anything is missing.

## Style

- No dependencies. If something needs a library, talk about it in an issue first.
- The server never sends sentences to the page. It sends `{"id": "…", "args": {…}}` and the page writes the text in the person's language.
- Whatever comes from the provider is data that may be wrong or hostile. It goes through `clean_text`, never into HTML, and it doesn't choose file paths.
- Passwords and links go through `register_secret`, so they can't end up in the log.
- If you fix a bug, add a test that fails without the fix.

## Jobs waiting for someone

- Encoding on the graphics card with NVENC, Quick Sync or AMF. For now only Macs with Apple silicon use hardware.
- Portals of the Stalker or MAG kind.
- M3U files saved on the computer.
- Changing the order of the queue.
- Packages: Homebrew, winget, Flatpak or a Docker image.
- More languages, and more phones in the list.
