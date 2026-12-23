"""Titles, and the files and folders made from them. The layout is the one Plex, Jellyfin and Kodi expect."""
from __future__ import annotations

import os
import re
import unicodedata

from .common import read_json, to_int, to_str

HERE = os.path.dirname(os.path.abspath(__file__))

# Folder names per language: films, series, one season, a title with no name.
FOLDERS = {
    "en": ("Movies", "Series", "Season %02d", "Untitled"),
    "es": ("Películas", "Series", "Temporada %02d", "Sin título"),
}

# «ES | », «[4K] », «FHD - »…: language and quality marks that providers put before the title.
PREFIX = re.compile(r"^(?:\[[^\]]{1,12}\]\s*|(?:[A-Z]{2,3}|4K|UHD|FHD|HD)\s*[|:\-]\s*)+")
YEAR = re.compile(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)")
EPISODE_MARK = re.compile(r"(?i)\bS\d{1,3}\s*[-._ ]?\s*E\d{1,4}\b")
SEPARATORS = " \t-\u2013\u2014_.:|\u00b7,;/\\"
# Windows does not accept these as file names, with or without extension. A disk may end up in one, so nobody uses them.
RESERVED = {"CON", "PRN", "AUX", "NUL"} | {"%s%d" % (p, n) for p in ("COM", "LPT") for n in range(1, 10)}
WINDOWS_PATH = 250


def to_year(value):
    m = re.match(r"^\s*(\d{4})", to_str(value))
    return int(m.group(1)) if m and 1900 <= int(m.group(1)) <= 2100 else None


def year_from_name(name):
    found = YEAR.findall(to_str(name))
    return int(found[-1]) if found else None


def clean_ext(value, default="mp4") -> str:
    ext = to_str(value).lower().lstrip(".")
    return ext if re.match(r"^[a-z0-9]{1,5}$", ext) else default


def display_name(name) -> str:
    """The title without the marks in front of it."""
    raw = to_str(name)
    return PREFIX.sub("", raw).strip() or raw


def folders(lang) -> tuple:
    return FOLDERS.get(lang) or FOLDERS["en"]


def texts(lang) -> dict:
    """The sentences in that language, or in English. What is said outside the page comes from the same file."""
    return read_json(os.path.join(HERE, "web", "locales", (lang if lang in FOLDERS else "en") + ".json"))


def file_name(name, untitled="Untitled") -> str:
    """A title turned into something every file system takes."""
    s = unicodedata.normalize("NFC", to_str(name))
    s = re.sub(r"[/\\]", "-", s.replace(":", " -"))
    s = re.sub(r'[*?"<>|]', "", s)
    s = "".join(" " if unicodedata.category(ch) == "Cc" else ch for ch in s)
    s = re.sub(r"\s+", " ", s).strip(" .")[:120].strip(" .")
    if s.split(".")[0].upper() in RESERVED:
        s += "_"
    return s or untitled


def fit(stem, ext, folder="", untitled="Untitled") -> str:
    """Trims a name so that it fits: 255 bytes on most disks and, on Windows, a short enough whole path."""
    def too_long(s):
        if len((s + ext).encode("utf-8")) > 240:
            return True
        return os.name == "nt" and len(folder) + 1 + len(s) + len(ext) > WINDOWS_PATH and len(s) > 8

    while stem and too_long(stem):
        stem = stem[:-1]
    return stem.rstrip(" .-") or untitled


def movie_path(dest, name, year=None, lang="en") -> str:
    movies, _, _, untitled = folders(lang)
    base = file_name(display_name(name), untitled)
    year = to_int(year)
    if year and str(year) not in base:
        base = "%s (%d)" % (base, year)
    folder = os.path.join(dest, movies)
    return os.path.join(folder, fit(base, ".mp4", folder, untitled) + ".mp4")


def episode_title(series_name, title) -> str:
    """What is left of an episode title without the series name and the S01E02, if it has letters."""
    t = display_name(title)
    for name in sorted({to_str(series_name), display_name(series_name)}, key=len, reverse=True):
        if name:
            t = re.sub(re.escape(name), " ", t, flags=re.I)
    t = re.sub(r"\s+", " ", EPISODE_MARK.sub(" ", t)).strip(SEPARATORS)
    return t if re.search(r"[^\W\d_]", t) else ""


def episode_path(dest, series_name, season, episode, title=None, lang="en") -> str:
    _, series_folder, season_folder, untitled = folders(lang)
    series = file_name(display_name(series_name), untitled)
    season = to_int(season, 0) or 0
    stem = "%s - S%02dE%02d" % (series, season, to_int(episode, 0) or 0)
    extra = episode_title(series_name, title) if title else ""
    if extra:
        stem += " - " + file_name(extra, untitled)
    folder = os.path.join(dest, series_folder, series, season_folder % season)
    return os.path.join(folder, fit(stem, ".mp4", folder, untitled) + ".mp4")


def with_suffix(path, suffix) -> str:
    """«Title.mp4» → «Title - iPhone 17 Pro.mp4», next to it and never over another file."""
    folder, name = os.path.split(path)
    tail = " - %s.mp4" % file_name(suffix)
    return unique_path(os.path.join(folder, fit(os.path.splitext(name)[0], tail, folder) + tail))


def unique_path(path, mine=None) -> str:
    """Adds « (2)», « (3)»… when that name is taken by a file that is not this download's."""
    def free(candidate):
        return (mine and os.path.abspath(candidate) == os.path.abspath(mine)) or not os.path.exists(candidate)

    root, ext = os.path.splitext(path)
    n = 1
    while not free(path):
        n += 1
        path = "%s (%d)%s" % (root, n, ext)
    return path


def path_inside(base, path) -> bool:
    b, p = os.path.realpath(base), os.path.realpath(path)
    try:
        return os.path.commonpath([b, p]) == b and p != b
    except ValueError:                  # another drive
        return False
