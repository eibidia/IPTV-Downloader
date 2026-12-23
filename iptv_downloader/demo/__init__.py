"""A made-up provider that runs on this computer: for trying the app without an account, and for the tests.

It behaves like an Xtream Codes panel, warts included. The films are in the public domain or under a free licence, the
posters were drawn for this project, and whatever is downloaded is a short clip that ffmpeg makes on the spot.
"""
from __future__ import annotations

import gzip
import http.server
import json
import os
import re
import secrets
import threading
import time
import urllib.parse

from .. import platforms
from ..common import json_bytes, log, to_int

HERE = os.path.dirname(os.path.abspath(__file__))
USER = PASSWORD = "demo"
CLIP_SECONDS = 45


class Catalogue:
    """Films and series the way a panel writes them: numbers as text, gaps, and dates in seconds."""

    def __init__(self, titles=None, base=""):
        self.categories = {"movies": [], "series": []}
        self.movies, self.series = [], []
        self.files = {}                         # (kind, id) → path of the video that is served
        self.details = {}                       # film id → what get_vod_info says
        titles = titles or {"movies": [], "series": []}
        now = int(time.time())
        for n, m in enumerate(titles["movies"], 1):
            self.add_movie(n, m["name"], self.category("movies", m["category"]), year=str(m["year"]),
                           added=str(now - n * 86400 // 2), stream_icon="%s/posters/%s.svg" % (base, m["poster"]),
                           container_extension="mkv", rating=m.get("rating", ""))
        for n, s in enumerate(titles["series"], 1):
            self.add_series(n, s["name"], self.category("series", s["category"]), {
                1: [(n * 100 + i, i, title) for i, title in enumerate(s["episodes"], 1)]},
                releaseDate="%d-01-01" % s["year"], cover="%s/posters/%s.svg" % (base, s["poster"]), plot=s["plot"],
                last_modified=str(now - n * 86400))

    def category(self, kind, name):
        known = next((c for c in self.categories[kind] if c["category_name"] == name), None)
        if known is None:
            known = {"category_id": str(len(self.categories[kind]) + 1), "category_name": name, "parent_id": 0}
            self.categories[kind].append(known)
        return known["category_id"]

    def add_movie(self, ident, name, category="1", video=None, **more):
        self.movies.append(dict({"num": len(self.movies) + 1, "name": name, "stream_type": "movie", "stream_id": ident,
                                 "stream_icon": "", "added": "0", "category_id": category,
                                 "container_extension": "mp4"}, **more))
        self.files["movie", ident] = video

    def add_series(self, ident, name, category="1", seasons=None, video=None, **more):
        """seasons: {number: [(episode id, number, title)]}"""
        self.series.append(dict({"num": len(self.series) + 1, "name": name, "series_id": ident, "cover": "",
                                 "plot": "", "last_modified": "0", "category_id": category,
                                 "episodes": {}}, **more))
        for season, episodes in (seasons or {}).items():
            for episode in episodes:
                self.add_episode(ident, season, *episode, video=video)

    def add_episode(self, series_id, season, ident, number, title="", video=None, ext="mkv"):
        show = next(s for s in self.series if s["series_id"] == series_id)
        show["episodes"].setdefault(str(season), []).append({
            "id": str(ident), "episode_num": number, "title": title, "container_extension": ext, "season": season,
            "info": {"duration_secs": CLIP_SECONDS, "bitrate": 0}})
        self.files["series", ident] = video


class _Http(http.server.ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128                    # a page full of posters asks for all of them at once


class Provider:
    """The panel and the video server behind it. The switches below break things the way real ones do."""

    def __init__(self, catalogue=None, port=0, username=USER, password=PASSWORD, bytes_per_s=None, clip=None):
        self.username, self.password = username, password
        self.bytes_per_s = bytes_per_s
        self.clip = clip                        # the Clip of the titles without a video of their own
        self.account = {"auth": 1, "status": "Active", "exp_date": str(int(time.time()) + 90 * 86400),
                        "is_trial": "0", "max_connections": "1"}
        self.active_elsewhere = 0               # somebody watching television on the same line
        self.line_full = None                   # HTTP status for whoever arrives with the line taken
        self.next_statuses = []                 # statuses for the next video requests, whatever they ask for
        self.cut_after = []                     # each number cuts one download after that many bytes
        self.ignore_range = 0                   # how many times it will answer from the start when asked to go on
        self.page_instead = 0                   # how many times it will send a web page instead of the video
        self.unknown_size = False               # it does not say how much the video weighs
        self.list_status = None                 # HTTP status for the lists
        self.only_playlist = False              # like the providers that hand out an M3U link and nothing else
        self.streams = 0                        # connections open right now
        self.most_streams = 0
        self.requests = []                      # (path without credentials, value of Range)
        self.user_agents = set()
        self.tokens = {}
        self.lock = threading.Lock()
        self.closing = threading.Event()
        self.httpd = _Http(("127.0.0.1", port), type("PanelHandler", (_Panel,), {"panel": self}))
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        self.catalogue = catalogue or Catalogue()
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()

    def close(self):
        self.closing.set()
        self.httpd.shutdown()
        self.httpd.server_close()
        if self.clip:
            self.clip.close()

    def video(self, kind, ident):
        own = self.catalogue.files.get((kind, ident), "")
        return self.clip() if own is None and self.clip else own

    def playlist(self) -> str:
        """The same catalogue as an M3U list, live channel included."""
        names = {kind: {c["category_id"]: c["category_name"] for c in found}
                 for kind, found in self.catalogue.categories.items()}
        account = "%s/%s" % (self.username, self.password)
        lines = ["#EXTM3U", '#EXTINF:-1 group-title="Live",Test channel', "%s/live/%s/1.ts" % (self.url, account)]
        for m in self.catalogue.movies:
            lines += ['#EXTINF:-1 tvg-logo="%s" group-title="%s",%s' % (
                m["stream_icon"], names["movies"].get(m["category_id"], ""), m["name"]),
                "%s/movie/%s/%d.%s" % (self.url, account, m["stream_id"], m["container_extension"])]
        for s in self.catalogue.series:
            for season, episodes in s["episodes"].items():
                for ep in episodes:
                    lines += ['#EXTINF:-1 tvg-logo="%s" group-title="%s",%s S%02dE%02d %s' % (
                        s["cover"], names["series"].get(s["category_id"], ""), s["name"], int(season),
                        ep["episode_num"], ep["title"]),
                        "%s/series/%s/%s.%s" % (self.url, account, ep["id"], ep["container_extension"])]
        return "\n".join(lines) + "\n"


class _Panel(http.server.BaseHTTPRequestHandler):
    panel = None

    def log_message(self, *args):
        pass

    def _send(self, status, body=b"", mime="text/html", **headers):
        if mime == "application/json" and "gzip" in (self.headers.get("Accept-Encoding") or ""):
            body, headers["Content_Encoding"] = gzip.compress(body, 1), "gzip"
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        query = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        parts = [urllib.parse.unquote(p) for p in url.path.strip("/").split("/")]
        self.panel.user_agents.add(self.headers.get("User-Agent"))
        try:
            if url.path == "/player_api.php" and not self.panel.only_playlist:
                return self._api(query)
            if url.path == "/get.php":
                allowed = self._allowed(query.get("username"), query.get("password"))
                return self._send(200 if allowed else 403, self.panel.playlist().encode() if allowed else b"",
                                  "audio/x-mpegurl")
            if parts[0] in ("movie", "series") and len(parts) == 4:
                return self._stream_address(*parts)
            if parts[0] == "stream" and len(parts) == 2:
                return self._stream(self.panel.tokens.get(parts[1]))
            if parts[0] == "posters" and re.match(r"^[a-z0-9-]+\.svg$", parts[-1]):
                with open(os.path.join(HERE, "posters", parts[-1]), "rb") as f:
                    return self._send(200, f.read(), "image/svg+xml")
            self._send(404, b"Not Found")
        except OSError:
            self.close_connection = True

    def _allowed(self, username, password):
        return (username, password) == (self.panel.username, self.panel.password)

    def _api(self, query):
        panel, catalogue = self.panel, self.panel.catalogue
        action = query.get("action")
        panel.requests.append((action or "account", None))
        if not self._allowed(query.get("username"), query.get("password")):
            return self._send(200, json_bytes({"user_info": {"auth": 0}}), "application/json")
        if panel.list_status and action:
            return self._send(panel.list_status, b"Error")
        if not action:
            active = panel.streams + panel.active_elsewhere
            data = {"user_info": dict(panel.account, username=panel.username, password=panel.password,
                                      active_cons=str(active)), "server_info": {"url": "127.0.0.1"}}
        elif action in ("get_vod_categories", "get_series_categories"):
            data = catalogue.categories["movies" if "vod" in action else "series"]
        elif action in ("get_vod_streams", "get_series"):
            data = catalogue.movies if action == "get_vod_streams" else \
                [{k: v for k, v in s.items() if k != "episodes"} for s in catalogue.series]
            if query.get("category_id"):
                data = [t for t in data if t["category_id"] == query["category_id"]]
        elif action == "get_series_info":
            show = next((s for s in catalogue.series if s["series_id"] == to_int(query.get("series_id"))), None)
            data = {"info": {k: v for k, v in show.items() if k != "episodes"}, "episodes": show["episodes"]} \
                if show else []
        elif action == "get_vod_info":
            data = {"info": catalogue.details.get(to_int(query.get("vod_id")), []), "movie_data": {}}
        else:
            data = []
        self._send(200, json_bytes(data), "application/json")

    # --- video --------------------------------------------------------------------------------

    def _stream_address(self, kind, username, password, name):
        """Like the real ones: the address in the catalogue sends to another one, which is the one with the video."""
        panel, asked = self.panel, self.headers.get("Range")
        ident = to_int(name.partition(".")[0])
        panel.requests.append(("%s/%s" % (kind, name), asked))
        if not self._allowed(username, password):
            return self._send(401)
        if panel.next_statuses:
            return self._send(panel.next_statuses.pop(0), b"Error")
        path = panel.video(kind, ident)
        if not path or not os.path.isfile(path):
            return self._send(404, b"Not Found")
        if panel.line_full and panel.streams + panel.active_elsewhere >= to_int(panel.account["max_connections"], 1):
            return self._send(panel.line_full, b"max connections reached")
        token = secrets.token_hex(8)
        panel.tokens[token] = path
        self._send(302, Location="%s/stream/%s" % (panel.url, token))

    def _stream(self, path):
        panel = self.panel
        if path is None:
            return self._send(403)
        if panel.page_instead:
            panel.page_instead -= 1
            return self._send(200, b"<html><body>Service unavailable</body></html>")
        size, start = os.path.getsize(path), 0
        asked = re.match(r"bytes=(\d+)-$", self.headers.get("Range") or "")
        if asked and panel.ignore_range:
            panel.ignore_range -= 1
        elif asked:
            start = int(asked.group(1))
            if start >= size:
                return self._send(416, Content_Range="bytes */%d" % size)
        self.send_response(206 if start else 200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        if start:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, size - 1, size))
        if not panel.unknown_size:
            self.send_header("Content-Length", str(size - start))
        self.end_headers()
        with panel.lock:
            panel.streams += 1
            panel.most_streams = max(panel.most_streams, panel.streams)
            cut = panel.cut_after.pop(0) if panel.cut_after else None
        try:
            self._send_video(path, start, cut)
        finally:
            with panel.lock:
                panel.streams -= 1

    def _send_video(self, path, start, cut):
        sent, began, chunk = 0, time.time(), 64 * 1024
        with open(path, "rb") as f:
            f.seek(start)
            while not self.panel.closing.is_set():
                block = f.read(chunk if cut is None else min(chunk, cut - sent))
                if not block:
                    break
                self.wfile.write(block)
                sent += len(block)
                if self.panel.bytes_per_s:
                    time.sleep(max(0.0, sent / self.panel.bytes_per_s - (time.time() - began)))
        self.close_connection = True


# ---------------------------------------------------------------------------
# The demo
# ---------------------------------------------------------------------------

# Coloured light with a band of grain, always the same. The grain is what weighs in an optimized copy: all over the
# picture some encoders would need more than the original, and with none there would be nothing left to keep.
PICTURE = ("gradients=s=1920x1080:r=24:d=%d:n=5:speed=0.012:seed=7:c0=0xD9A05B:c1=0x7A2E2E:c2=0x1F3A5F:c3=0x2F6B5E:"
           "c4=0xE8D9B5,split[plain][band];[band]crop=1920:200:0:440,noise=c0s=6:c0_seed=7[grain];"
           "[plain][grain]overlay=0:440")


class Clip:
    """The video that every title downloads, with two audio tracks and subtitles. ffmpeg makes it the first time."""

    def __init__(self, tools, path):
        self.tools, self.path = tools, path
        self.making = threading.Lock()          # whoever comes in the meantime waits for the same clip
        self.process, self.closed = None, False

    def __call__(self):
        with self.making:
            if os.path.exists(self.path) or self._make():
                return self.path
        if not self.closed:
            log("The demo clip could not be made", "WARN")
        return None

    def close(self):
        """An ffmpeg still at work would keep the folder of the demo busy, and Windows would not delete it."""
        self.closed = True
        if self.process is not None:
            platforms.kill(self.process)
        with self.making:
            pass

    def _make(self, seconds=CLIP_SECONDS) -> bool:
        if not self.tools.ffmpeg or self.closed:
            return False
        subtitles, half = self.path + ".srt", self.path + ".part"
        with open(subtitles, "w", encoding="utf-8") as f:
            f.write("1\n00:00:01,000 --> 00:00:06,000\nThis clip was made on your computer.\n")
        tone = "sine=frequency=%d:duration=%d,volume=0.2,aformat=channel_layouts=stereo"
        try:
            self.process = platforms.start([
                self.tools.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                "-f", "lavfi", "-i", PICTURE % seconds, "-f", "lavfi", "-i", tone % (220, seconds),
                "-f", "lavfi", "-i", tone % (330, seconds), "-i", subtitles,
                "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "3:s", "-c:v", "libx264", "-preset", "ultrafast",
                "-b:v", "12M", "-minrate", "12M", "-maxrate", "12M", "-bufsize", "12M", "-x264-params", "nal-hrd=cbr",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-c:s", "srt", "-metadata:s:a:0", "language=eng",
                "-metadata:s:a:1", "language=spa", "-metadata:s:s:0", "language=eng", "-f", "matroska", half])
        except OSError:
            return False
        if self.closed:                         # it closed just as this one was starting
            platforms.kill(self.process)
        code, _ = platforms.follow(self.process, lambda line: None, timeout=300)
        if code == 0:
            os.replace(half, self.path)
        return code == 0


def start_demo(app):
    """Starts the made-up provider and leaves the app signed in, with a folder and a device already chosen."""
    clip = Clip(app.tools, os.path.join(app.data_dir, "clip.mkv"))
    provider = Provider(bytes_per_s=6 * 1000 * 1000, clip=clip)
    with open(os.path.join(HERE, "titles.json"), encoding="utf-8") as f:
        provider.catalogue = Catalogue(json.load(f), provider.url)
    folder = os.path.join(app.data_dir, "Downloads")
    os.makedirs(folder, exist_ok=True)
    app.config.update(provider={"kind": "xtream", "server": provider.url, "username": USER, "user_agent": "",
                                "insecure": False}, dest_dir=folder, folder_lang="en", setup_done=True)
    app.secrets.set(USER, PASSWORD)
    app.save_device({"model": "iphone-17-pro", "codec": "hevc", "use": True})
    threading.Thread(target=clip, daemon=True).start()
    return provider
