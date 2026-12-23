<div align="center">

<img src="iptv_downloader/web/icon.svg" width="76" height="76" alt="">

# IPTV Downloader

**English** | **[Español](README.es.md)**

Download the movies and series of your own IPTV subscription,<br>and make copies that fit your phone or tablet.

Descarga las películas y series de tu suscripción de IPTV<br>y haz copias a la medida de tu móvil o tu tableta. **[Léelo en español](README.es.md)**

[![Tests](https://github.com/eibidia/IPTV-Downloader/actions/workflows/tests.yml/badge.svg)](https://github.com/eibidia/IPTV-Downloader/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-5f5f5f)](LICENSE)
[![Python 3.9 or later](https://img.shields.io/badge/python-3.9%2B-5f5f5f)](#install)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/en/hero-dark.webp">
  <img src="docs/images/en/hero-light.webp" width="880" alt="A laptop with the Downloads view, showing how many minutes each movie has left, next to a phone with a movie and a play button on it">
</picture>

</div>

You type in the server, the username and the password your provider gave you, or paste an M3U link. The app lists the movies and series in that account and saves the ones you pick in the folder you choose, as MP4 files. Once a title is there, it offers you a smaller copy made for the screen you'll watch it on.

It runs on your computer and opens in your browser. Nothing in it is tied to one service: any provider that uses Xtream Codes or gives you an M3U list will do.

## What it does

- Shows how long is left for each title and for the whole queue, both downloading and optimizing.
- Goes on from where it was if the connection drops or you close the app halfway.
- Downloads a movie, an episode or a whole season. You can also follow a series, and its new episodes come down by themselves while the app is open.
- Has 187 screens to choose from, most of them phones and tablets. If yours is missing, you type in its resolution and the app remembers it.
- Tells you how big the smaller copy will be before making it.
- Names files the way Plex, Jellyfin and Kodi expect, as in `Series/Show/Season 01/Show - S01E02 - Title.mp4`.
- Speaks English and Spanish, and you can switch at the top of any screen. It goes light or dark with your system.

## How it works

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/en/how-it-works-dark.svg">
    <img src="docs/images/en/how-it-works-light.svg" width="880" alt="From your provider to your computer, from there to your folder and, if you want, to your phone or tablet">
  </picture>
</p>

Most accounts allow one connection at a time, so the app downloads one title and keeps the rest waiting. If you're using the account to watch TV, it waits too and tries again a bit later.

What arrives goes into an MP4 without touching the picture. Only old formats that phones can't play are converted.

The smaller copy is up to you. The app checks that it plays and that nothing is missing before sending the original to the trash, and you can keep both if you'd rather.

## Install

| You need | macOS | Windows | Linux |
|---|---|---|---|
| Python 3.9 or later | `brew install python` | `winget install Python.Python.3.14` | Most systems already have it |
| ffmpeg | `brew install ffmpeg` | `winget install Gyan.FFmpeg` | `sudo apt install ffmpeg` |

The app itself has nothing to install. Download the code and start it:

```bash
git clone https://github.com/eibidia/IPTV-Downloader.git
cd IPTV-Downloader
python3 -m iptv_downloader
```

On Windows the last line is `py -m iptv_downloader`. If you don't use git, click **Code** and then **Download ZIP** at the top of this page, unzip it and run that same line inside the folder.

To have a look before typing in any password, start the demo. It comes with a made-up provider, and everything it downloads is deleted when you close it:

```bash
python3 -m iptv_downloader --demo
```

### An icon on the Mac

This builds `IPTV Downloader.app` and leaves it in Applications, ready to open with a double click. It needs Apple's command line tools (`xcode-select --install`).

```bash
macos/build_app.sh /Applications
```

The app built this way can also send videos to an iPhone or iPad by AirDrop.

### As a command

With [pipx](https://pipx.pypa.io) you can start it from any folder by typing `iptv-downloader`:

```bash
pipx install git+https://github.com/eibidia/IPTV-Downloader
```

## The first time

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/en/first-run-dark.webp">
    <img src="docs/images/en/first-run-light.webp" width="880" alt="The three steps of the first run: your provider, the folder to save in and your screen">
  </picture>
</p>

1. Your provider: the server with its port, the username and the password. If all you have is an M3U link with the username and password inside, paste it and the app finds them.
2. The folder for your movies and series. An external drive is fine.
3. The phone, tablet or TV you watch on. You can skip it and add as many as you like later, in Settings.

## English or Spanish

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/en/languages-dark.webp">
    <img src="docs/images/en/languages-light.webp" width="880" alt="The catalog in English and in Spanish. The two languages are under the name of the app, with the one in use in bold">
  </picture>
</p>

The app starts in the language of your browser, or in English if it's neither of the two. To change it, click **English** or **Español** at the top of any screen. You stay where you were, and it remembers your choice. What it says in the terminal changes too.

The language of the sound is set apart, in Settings. Until you choose one there, the language of the app goes first in the MP4.

## Downloading

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/en/catalog-dark.webp">
    <img src="docs/images/en/catalog-light.webp" width="880" alt="The catalog, with the categories on the left. Some covers are in color and others in gray">
  </picture>
</p>

The categories are the ones your provider uses. Covers stay gray until you have the title, and then they get their color.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/en/downloads-dark.webp">
    <img src="docs/images/en/downloads-light.webp" width="880" alt="The Downloads view: one movie with 6 minutes left and 63% done, and another being optimized for an iPhone 17 Pro">
  </picture>
</p>

Downloads tells you the minutes left, the percentage and the time at which everything will be ready. You can pause one title or all of them, for instance to watch TV, and they go on later from the same point.

## Optimizing for your device

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/en/optimize-dark.webp">
    <img src="docs/images/en/optimize-light.webp" width="880" alt="The Optimize window, with the size of each quality, the languages to keep and what to do with the original file">
  </picture>
</p>

A 4K movie has more pixels than almost any phone can show, and many of the 1080p ones take up more space than they need. The app brings the picture down to your screen if it's bigger and encodes it again. The size of each quality comes from measuring short samples of that same movie, so you know what you'll get before you start.

| Quality | Picture | Sound |
|---|---|---|
| Best | Up to the full resolution of the screen. Good for a TV as well | Stays as it came when the device can play it |
| Balanced | Up to the full resolution of the screen, in a smaller file | Keeps the 5.1 |
| Small | About 70% of that resolution. Some detail is lost | Becomes stereo |

A video is never enlarged. HDR stays if your screen has it and you choose H.265, and otherwise the colors are converted so that they don't look washed out. When there's hardly anything to save, the app doesn't offer it.

On a Mac with Apple silicon the chip does the work. On other computers it falls to the processor, and a movie takes a good while longer.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/en/devices-dark.webp">
    <img src="docs/images/en/devices-light.webp" width="880" alt="Settings, with four saved devices: an iPhone, a Galaxy, an iPad and a car screen added by hand">
  </picture>
</p>

Your devices are kept in Settings, where you mark the usual one. The list has iPhone, iPad, Samsung Galaxy, Google Pixel, Xiaomi, Redmi, POCO, Motorola, OnePlus, OPPO, HONOR and Nothing, plus tablets from other brands and the common TV sizes. For anything else there's **Type in a resolution**: a name, the width and the height, whether it shows HDR and the video format. H.265 makes smaller files. H.264 plays almost anywhere, old devices included.

## Which providers work

| What you have | Does it work? |
|---|---|
| Server, username and password (Xtream Codes) | Yes |
| An M3U link with the username and password in it | Yes. The app signs in with them, as above |
| Any other `.m3u` or `.m3u8` link | Yes, with the movies and series on the list |
| Live channels | No, this app is for movies and series |
| A Stalker or MAG portal | Not yet |
| An M3U file saved on your computer | Not yet |

If yours should work and doesn't, [open an issue](https://github.com/eibidia/IPTV-Downloader/issues/new/choose). Leave the server, the username and the password out of it.

## Your password and your files

| What | Where it's kept |
|---|---|
| The password or the M3U link | Keychain on macOS, Credential Manager on Windows, the desktop keyring on Linux. Without a keyring, the app asks for it each time |
| Settings, queue and half-done downloads | `~/Library/Application Support/IPTV Downloader` on macOS, `%LOCALAPPDATA%\IPTV Downloader` on Windows, `~/.local/share/iptv-downloader` on Linux |
| The videos | The folder you chose |

The app connects to your provider and to the addresses your provider sends it to, and that's all. It collects no statistics. The covers are loaded by your browser from wherever your provider's catalog says, so whoever hosts them sees your IP address.

Many providers only have `http://` addresses. With those, the username and the password travel unencrypted, whichever app you use. If yours has an `https://` one, type that in.

Some providers turn away programs they don't know, and for that reason the app introduces itself as a web browser. You can change it when you sign in, under **More options**.

On Linux, saving the password needs `secret-tool` (`sudo apt install libsecret-tools`). [SECURITY.md](SECURITY.md) goes into more detail and explains how to report a problem.

## What has been tested

It was written on a Mac with Apple silicon, which is also where it has been tried by hand. With every change GitHub runs the tests on macOS, Windows and Linux. They sign in to a made-up provider with the usual quirks, download from it, cut the connection halfway, and convert and optimize real videos.

Real providers vary a lot, and on Windows and Linux nobody has used it day to day yet. If you do, an [issue](https://github.com/eibidia/IPTV-Downloader/issues/new/choose) saying how it went is a big help, even when everything works.

## Contributing

Anyone can improve it. Adding a phone takes one line in [`devices.json`](iptv_downloader/devices.json), and a new language is one file. [CONTRIBUTING.md](CONTRIBUTING.md) explains how the code is laid out, how to run the tests and which jobs are waiting for someone.

## License

[MIT](LICENSE). Use it, change it and share it as you like.

The app doesn't come with channels, lists or accounts, and it won't tell you where to find them. Use it with services you have the right to use, and only to download what they and the law where you live allow.

The movies in the pictures are in the public domain or under a free license, and come from the demo. The sizes and times are examples.
