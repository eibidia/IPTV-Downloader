"""Where the catalogue comes from: an account on an Xtream Codes panel, or an M3U playlist.

Both offer the same methods, so the rest of the app does not know which one it has. To support another kind of
provider, write a third class like these and add it to `connect()`.
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import re
import threading
import time
import urllib.parse

from .common import AppError, FetchError, LoginError, log, msg, register_secret, to_int, to_str
from .names import clean_ext, to_year, year_from_name

ADULT = re.compile(r"(?i)(xxx|adult|adulto|\+\s?18|18\s?\+|porn|er[oó]ti[ck])")
DEAD_ACCOUNT = re.compile(r"(?i)expired|banned|disabled|blocked|inactive")


def is_adult(name) -> bool:
    return bool(ADULT.search(to_str(name)))


# ---------------------------------------------------------------------------
# What people type or paste as «server»
# ---------------------------------------------------------------------------

def _with_scheme(text) -> str:
    return text if re.match(r"(?i)^[a-z][a-z0-9+.\-]*://", text) else "http://" + text


def server_candidates(text) -> list:
    """Base addresses to try: the one typed or, when it has no http:// or https://, first one and then the other."""
    text = to_str(text)
    if not text:
        return []
    try:
        parts = urllib.parse.urlsplit(_with_scheme(text))
        host, port = parts.hostname, parts.port
    except ValueError:
        return []
    if not host or parts.scheme.lower() not in ("http", "https"):
        return []
    path = re.sub(r"(?i)/(?:[\w-]+\.php|c|playlist/.*)?/*$", "", parts.path)
    netloc = ("[%s]" % host if ":" in host else host) + (":%d" % port if port else "")
    schemes = [parts.scheme.lower()] if "://" in text else ["http", "https"]
    return ["%s://%s%s" % (scheme, netloc, path) for scheme in schemes]


def credentials_in(link):
    """(user, password) when they travel inside the link the provider gave, or None."""
    try:
        parts = urllib.parse.urlsplit(_with_scheme(to_str(link)))
    except ValueError:
        return None
    query = urllib.parse.parse_qs(parts.query)
    user, password = query.get("username", [""])[-1], query.get("password", [""])[-1]
    if not (user and password):
        m = re.match(r"^/playlist/([^/]+)/([^/]+)(?:/|$)", parts.path)
        user, password = (urllib.parse.unquote(m.group(1)), urllib.parse.unquote(m.group(2))) if m else ("", "")
    return (user, password) if user and password else None


# ---------------------------------------------------------------------------
# Xtream Codes
# ---------------------------------------------------------------------------

def media_secs(info):
    """Length in seconds according to the panel, or None when it does not say or is not believable."""
    if not isinstance(info, dict):
        return None
    secs = to_int(info.get("duration_secs"), 0) or 0
    if secs <= 0:
        m = re.match(r"^(?:(\d{1,2}):)?(\d{1,3}):(\d{2})$", to_str(info.get("duration")))
        secs = int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) if m else 0
    return secs if 60 <= secs <= 12 * 3600 else None


def media_size(info):
    """Rough bytes of a video nobody has downloaded yet: length by bitrate. None when either is missing."""
    secs = media_secs(info)
    if not secs:
        return None
    kbps = to_int(info.get("bitrate"), 0) or 0
    if kbps > 200000:
        kbps //= 1000                   # some panels give it in bits per second
    return secs * kbps * 125 if 200 <= kbps <= 200000 else None


def read_categories(data) -> list:
    out = []
    for c in data if isinstance(data, list) else []:
        ident = to_str(c.get("category_id")) if isinstance(c, dict) else ""
        if ident:
            out.append({"id": ident, "name": to_str(c.get("category_name")) or ident})
    return out


def read_movie(data):
    ident = to_int(data.get("stream_id")) if isinstance(data, dict) else None
    if ident is None or ident < 0:
        return None
    name = to_str(data.get("name"))
    return {"id": ident, "name": name, "cover": to_str(data.get("stream_icon")) or None,
            "added": to_int(data.get("added"), 0) or 0, "category_id": to_str(data.get("category_id")),
            "ext": clean_ext(data.get("container_extension")),
            "year": to_year(data.get("year")) or year_from_name(name), "rating": to_str(data.get("rating")) or None}


def read_series(data):
    ident = to_int(data.get("series_id")) if isinstance(data, dict) else None
    if ident is None or ident < 0:
        return None
    name = to_str(data.get("name"))
    year = to_year(data.get("year")) or to_year(data.get("releaseDate")) or to_year(data.get("release_date"))
    return {"id": ident, "name": name, "cover": to_str(data.get("cover")) or None,
            "last_modified": to_int(data.get("last_modified"), 0) or 0,
            "category_id": to_str(data.get("category_id")), "year": year or year_from_name(name),
            "rating": to_str(data.get("rating")) or None}


def read_series_info(data, series_id, known=None) -> dict:
    """Seasons and episodes. Panels send them as a dictionary by season or as a list of lists."""
    data = data if isinstance(data, dict) else {}
    info = data.get("info") if isinstance(data.get("info"), dict) else {}
    known = known or {}
    raw = data.get("episodes")
    if isinstance(raw, dict):
        groups = [(to_int(k), v) for k, v in raw.items()]
    else:
        groups = [(i, v) for i, v in enumerate(raw, 1)] if isinstance(raw, list) else []
    seasons = {}
    for group, episodes in groups:
        if isinstance(episodes, dict):
            episodes = list(episodes.values())
        for ep in episodes if isinstance(episodes, list) else []:
            ident = to_int(ep.get("id")) if isinstance(ep, dict) else None
            if ident is None or ident < 0:
                continue
            season = to_int(ep.get("season"))
            if season is None:
                season = 1 if group is None else group
            seasons.setdefault(season, []).append({
                "id": ident, "num": to_int(ep.get("episode_num"), 0) or 0, "title": to_str(ep.get("title")),
                "ext": clean_ext(ep.get("container_extension")), "season": season,
                "secs": media_secs(ep.get("info")), "size_est": media_size(ep.get("info"))})
    name = to_str(info.get("name")) or known.get("name") or ""
    year = to_year(info.get("releaseDate")) or to_year(info.get("release_date")) or known.get("year")
    return {"id": int(series_id), "name": name, "cover": to_str(info.get("cover")) or known.get("cover"),
            "plot": to_str(info.get("plot")) or None, "year": year or year_from_name(name),
            "seasons": [{"season": n, "episodes": sorted(seasons[n], key=lambda e: (e["num"], e["id"]))}
                        for n in sorted(seasons)]}


class XtreamSource:
    """Server, user and password. Most IPTV providers work like this, whatever they call it."""

    kind = "xtream"
    keeps_lists = True          # its lists carry no credentials, so they can wait on disk
    has_line = True             # it says how many connections are in use

    def __init__(self, client, server, username, password):
        self.client = client
        self.server = server
        self.username = username
        self.password = password
        register_secret(password)

    @property
    def owner(self):
        return "%s|%s" % (self.server, self.username)

    def _call(self, timeout=30, **params):
        query = {"username": self.username, "password": self.password}
        query.update(params)
        return self.client.get_json("%s/player_api.php?%s" % (self.server, urllib.parse.urlencode(query)), timeout)

    def account(self, timeout=30) -> dict:
        """State of the account. Raises LoginError when the panel does not let us in."""
        try:
            data = self._call(timeout)
        except FetchError as e:
            if e.status in (401, 403):
                raise LoginError(401, "login.credentials")
            log("Sign in: %s" % e, "WARN")
            if e.message:
                raise LoginError.of(502, e.message)
            if e.status and e.status >= 500:
                raise LoginError(502, "login.http", status=e.status)
            raise LoginError(502, "login.not_panel" if e.status else "login.connect")
        info = data.get("user_info") if isinstance(data, dict) else None
        if not isinstance(info, dict) or to_int(info.get("auth"), 0) != 1:
            raise LoginError(401, "login.credentials")
        status = to_str(info.get("status"))
        if DEAD_ACCOUNT.search(status):
            raise LoginError(403, "login.expired", status=status)
        return {"status": status or None, "exp_date": to_int(info.get("exp_date")) or None,
                "max_connections": to_int(info.get("max_connections")),
                "active_cons": to_int(info.get("active_cons"), 0) or 0,
                "is_trial": bool(to_int(info.get("is_trial"), 0))}

    def categories(self, kind) -> list:
        data = self._call(30, action="get_vod_categories" if kind == "movies" else "get_series_categories")
        if not isinstance(data, list):
            raise FetchError("the categories are not a list")
        return read_categories(data)

    def movies(self) -> list:
        try:
            data = self._call(120, action="get_vod_streams")
            if isinstance(data, list):
                return [m for m in map(read_movie, data) if m]
        except FetchError as e:
            log("The whole film list failed (%s); asking category by category" % e, "WARN")
        categories = self.categories("movies")
        found, failed = {}, 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            jobs = [pool.submit(self._call, 120, action="get_vod_streams", category_id=c["id"]) for c in categories]
            for job in concurrent.futures.as_completed(jobs):
                try:
                    data = job.result()
                except FetchError:
                    failed += 1
                    continue
                for m in map(read_movie, data if isinstance(data, list) else []):
                    if m:
                        found[m["id"]] = m
        if not found and (failed or not categories):
            raise FetchError("no film list")
        return list(found.values())

    def series(self) -> list:
        data = self._call(120, action="get_series")
        if not isinstance(data, list):
            raise FetchError("the series are not a list")
        return [s for s in map(read_series, data) if s]

    def series_info(self, series_id, known=None) -> dict:
        data = self._call(60, action="get_series_info", series_id=series_id)
        info = read_series_info(data, series_id, known)
        if not info["seasons"] and not (isinstance(data, dict) and data.get("info")):
            raise FetchError("no such series", 404)
        return info

    def movie_info(self, movie_id) -> dict:
        data = self._call(30, action="get_vod_info", vod_id=movie_id)
        info = data.get("info") if isinstance(data, dict) else None
        return {"secs": media_secs(info), "size_est": media_size(info)}

    def stream_url(self, kind, ident, ext) -> str:
        return "%s/%s/%s/%s/%d.%s" % (
            self.server, "movie" if kind == "movie" else "series", urllib.parse.quote(self.username, safe=""),
            urllib.parse.quote(self.password, safe=""), ident, clean_ext(ext))


# ---------------------------------------------------------------------------
# M3U
# ---------------------------------------------------------------------------

_ATTRIBUTE = re.compile(r'([A-Za-z0-9_-]+)\s*=\s*"([^"]*)"')
_PANEL_PATH = re.compile(r"/(movie|series|live)/[^/]+/[^/]+/(\d+)(?:\.[A-Za-z0-9]+)?$")
_EPISODE = re.compile(r"(?i)^(.*?)[\s._\-|:(\[]*\b(?:S(\d{1,3})\s*[-._ ]?\s*E(\d{1,4})|(\d{1,2})x(\d{2})(?!\d))\b(.*)$")
VIDEO_EXT = {"mp4", "mkv", "avi", "mov", "m4v", "mpg", "mpeg", "wmv", "flv", "webm", "3gp", "divx", "m2ts", "vob"}


def stable_id(text) -> int:
    """A number that does not change between readings and that JavaScript can hold."""
    return int(hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:13], 16)


def _entries(lines, base=""):
    """(title, attributes, url) of every entry of a playlist."""
    title, attributes, group = "", {}, ""
    for line in lines:
        line = line.strip().lstrip("\ufeff")
        if line.startswith("#EXTINF"):
            attributes = {k.lower(): v.strip() for k, v in _ATTRIBUTE.findall(line)}
            title = to_str(_ATTRIBUTE.sub("", line).partition(",")[2]) or to_str(attributes.get("tvg-name"))
        elif line.startswith("#EXTGRP:"):
            group = line[8:].strip()
        elif line and not line.startswith("#"):
            attributes.setdefault("group-title", group)
            yield title, attributes, line if "://" in line else urllib.parse.urljoin(base, line)
            title, attributes = "", {}


def read_playlist(lines, base="") -> dict:
    """Films and series of a playlist. Live channels are left out: there is nothing to download in them."""
    movies, series, urls = {}, {}, {}
    entries = 0
    for title, attributes, url in _entries(lines, base):
        entries += 1
        path = urllib.parse.unquote(url.partition("?")[0].partition("#")[0])
        name = path.rsplit("/", 1)[-1]
        ext = name.rpartition(".")[2].lower() if "." in name else ""
        panel = _PANEL_PATH.search(path)
        declared = to_str(attributes.get("tvg-type") or attributes.get("type")).lower()
        kind = panel.group(1) if panel else "movie" if declared.startswith("movie") else \
            "series" if declared in ("series", "serie", "tvshow", "tvshows") else ""
        if kind == "live" or (not kind and ext not in VIDEO_EXT) or not re.match(r"(?i)https?://", url):
            continue
        title = title or name.rpartition(".")[0]
        mark = None if kind == "movie" else _EPISODE.match(title)
        group = to_str(attributes.get("group-title"))
        cover = to_str(attributes.get("tvg-logo")) or None
        if kind == "movie" or not (mark or kind):
            ident = _free_id(urls, "movie", panel, title, name, url)
            if ident is not None:
                movies[ident] = {"id": ident, "name": title, "cover": cover, "added": 0, "category_id": group,
                                 "ext": clean_ext(ext), "year": year_from_name(title), "rating": None}
            continue
        show = to_str(mark.group(1)) if mark else title
        show = show or title
        show_id = stable_id("series|%s|%s" % (show.lower(), group))
        entry = series.setdefault(show_id, {"id": show_id, "name": show, "cover": cover, "last_modified": 0,
                                            "category_id": group, "year": year_from_name(show), "rating": None,
                                            "episodes": []})
        entry["cover"] = entry["cover"] or cover
        ident = _free_id(urls, "episode", panel, title, name, url)
        if ident is not None:
            season = int(mark.group(2) or mark.group(4)) if mark else 1
            number = int(mark.group(3) or mark.group(5)) if mark else len(entry["episodes"]) + 1
            entry["episodes"].append({"id": ident, "num": number, "season": season, "ext": clean_ext(ext),
                                      "title": to_str(mark.group(6)).strip(" -_.:|)]") if mark else "",
                                      "secs": None, "size_est": None})
    return {"entries": entries, "movies": movies, "series": series, "urls": urls}


def _free_id(urls, kind, panel, title, name, url):
    """The number in the link or, failing that, one made from the title. None when that entry is already in."""
    for ident in ([int(panel.group(2))] if panel else []) + [stable_id("%s|%s" % (title, name))]:
        known = urls.get((kind, ident))
        if known is None:
            urls[(kind, ident)] = url
            return ident
        if known == url:
            return None
    return None


class PlaylistSource:
    """A single link that lists everything. Its addresses usually carry the user and the password inside, so the
    list lives in memory only: neither the disk nor the queue ever see them."""

    kind = "m3u"
    keeps_lists = False
    has_line = False
    MAX_AGE = 6 * 3600

    def __init__(self, client, link):
        self.client = client
        self.link = link
        self.server = server_label(link)
        self.username = ""
        self.lock = threading.Lock()
        self.data = None
        self.read_at = 0.0
        register_secret(link)
        for secret in credentials_in(link) or ():
            register_secret(secret)

    @property
    def owner(self):
        return "m3u|%d" % stable_id(self.link)

    def _read(self, newer_than=None):
        with self.lock:
            age = time.time() - self.read_at
            if self.data is None or age > (self.MAX_AGE if newer_than is None else newer_than):
                self.data = read_playlist(self.client.lines(self.link), self.link)
                self.read_at = time.time()
            return self.data

    def refresh(self):
        self._read(newer_than=30)

    def account(self, timeout=30) -> dict:
        try:
            data = self._read()
        except FetchError as e:
            log("Playlist: %s" % e, "WARN")
            if e.message:
                raise LoginError.of(502, e.message)
            if e.status in (401, 403):
                raise LoginError(401, "login.playlist_refused")
            raise LoginError(502, "login.playlist_connect")
        if not data["entries"]:
            raise LoginError(422, "login.not_playlist")
        if not data["movies"] and not data["series"]:
            raise LoginError(422, "login.only_live")
        return {"status": None, "exp_date": None, "max_connections": None, "active_cons": 0, "is_trial": False}

    def categories(self, kind) -> list:
        titles = self._read()["movies" if kind == "movies" else "series"].values()
        return [{"id": name, "name": name} for name in dict.fromkeys(t["category_id"] for t in titles) if name]

    def movies(self) -> list:
        return list(self._read()["movies"].values())

    def series(self) -> list:
        return [{k: v for k, v in s.items() if k != "episodes"} for s in self._read()["series"].values()]

    def series_info(self, series_id, known=None) -> dict:
        show = self._read()["series"].get(series_id)
        if show is None:
            raise FetchError("no such series", 404)
        seasons = {}
        for ep in show["episodes"]:
            seasons.setdefault(ep["season"], []).append(dict(ep))
        return {"id": series_id, "name": show["name"], "cover": show["cover"], "plot": None, "year": show["year"],
                "seasons": [{"season": n, "episodes": sorted(seasons[n], key=lambda e: (e["num"], e["id"]))}
                            for n in sorted(seasons)]}

    def movie_info(self, movie_id) -> dict:
        return {"secs": None, "size_est": None}

    def stream_url(self, kind, ident, ext) -> str:
        try:
            url = self._read()["urls"].get((kind, ident))
        except FetchError as e:
            raise AppError.of(502, e.message or msg("login.playlist_connect"))
        if url is None:
            raise AppError(404, "download.gone")
        return url


def server_label(link) -> str:
    """Only the host: it is what the app shows and what stays written in the settings."""
    try:
        return urllib.parse.urlsplit(_with_scheme(to_str(link))).hostname or ""
    except ValueError:
        return ""


# ---------------------------------------------------------------------------

def connect(client, kind, server, username="", password=""):
    """Signs in and returns (source, account). For an M3U playlist, `server` is the link and the rest is empty."""
    server = to_str(server)
    if kind == "m3u":
        if not server:
            raise LoginError(400, "login.empty_link")
        link = _with_scheme(server)
        inside = credentials_in(link)
        if inside:                      # most of these links belong to a panel, and its API tells much more
            for base in server_candidates(link):
                try:
                    source = XtreamSource(client, base, *inside)
                    return source, source.account()
                except LoginError as e:
                    if e.status == 403:
                        raise
        source = PlaylistSource(client, link)
        return source, source.account()
    inside = credentials_in(server) if not (username and password) else None
    username, password = inside or (username, password)
    candidates = server_candidates(server)
    if not candidates or not username or not password:
        raise LoginError(400, "login.empty")
    failure = None
    for base in candidates:
        source = XtreamSource(client, base, username, password)
        try:
            return source, source.account()
        except LoginError as e:
            if e.status in (401, 403):
                raise
            failure = failure or e
    raise failure
