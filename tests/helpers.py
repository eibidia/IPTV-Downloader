"""What the tests share: an app in a temporary folder, a way to talk to it like the page does, and small videos."""
from __future__ import annotations

import atexit
import http.client
import json
import os
import random
import shutil
import subprocess
import tempfile
import time
import unittest

from iptv_downloader import media
from iptv_downloader.app import App
from iptv_downloader.common import AppError, log
from iptv_downloader.server import COOKIE, HEADER, serve


class Case(unittest.TestCase):
    """A test with a folder of its own, which disappears at the end."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="iptvd-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        log.open(self.tmp)
        self.addCleanup(setattr, log, "path", None)

    def path(self, *parts):
        return os.path.join(self.tmp, *parts)

    def file(self, name, content=b"x"):
        path = self.path(name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(content)
        return path

    def wait(self, ready, timeout=20):
        """Waits until ready() gives something, and returns it."""
        limit = time.time() + timeout
        while time.time() < limit:
            found = ready()
            if found:
                return found
            time.sleep(0.02)
        self.fail("still waiting after %d s" % timeout)

    def refused(self, status, key, job, *args, **kwargs):
        with self.assertRaises(AppError) as caught:
            job(*args, **kwargs)
        self.assertEqual((caught.exception.status, caught.exception.message["id"]), (status, key))
        return caught.exception.message["args"]


class FakeSource:
    """Someone signed in to a provider that nobody ever calls."""
    kind, server, username = "xtream", "http://panel.example", "someone"
    owner = "http://panel.example|someone"
    keeps_lists = has_line = True


def movie(ident, **more):
    return dict({"kind": "movie", "id": ident, "name": "Film %d" % ident, "ext": "mkv", "cover": None,
                 "year": 2000 + ident}, **more)


def episode(ident, series_id=9, number=1, **more):
    return dict({"kind": "episode", "id": ident, "series_id": series_id, "name": "", "series_name": "Show",
                 "season": 1, "episode": number, "ext": "mkv", "cover": None, "year": None}, **more)


class AppCase(Case):
    """An app with its data in the folder of the test and no threads: each test moves the piece it looks at."""

    def setUp(self):
        super().setUp()
        self.dest = self.path("dest")
        os.makedirs(self.dest)
        self.app = self.open_app()

    def open_app(self):
        """Calling it again is like closing the app and opening it on the same data."""
        os.makedirs(self.path("data"), exist_ok=True)
        app = App(self.path("data"))
        log.open(app.data_dir)
        app.source = FakeSource()
        app.config.update(dest_dir=self.dest, folder_lang="en")
        self.addCleanup(app.shutdown)
        return app

    def add(self, ident, **fields):
        self.app.enqueue([movie(ident)])
        it = self.app.index[self.key(ident)]
        it.update(fields)
        return it

    def key(self, ident, kind="movie"):
        return self.app.item_key(kind, ident)

    def log(self):
        with open(self.path("data", "log.txt"), encoding="utf-8") as f:
            return f.read()


class Browser:
    """Asks like the page does: with the cookie and the header."""

    def __init__(self, port, token=None):
        self.port = port
        self.headers = {HEADER: "1", "Cookie": "%s=%s" % (COOKIE, token)}

    def raw(self, method, path, body=None, headers=None, timeout=60):
        """(status, headers, body). A header given as None is not sent."""
        sent = {k: v for k, v in dict(self.headers, **(headers or {})).items() if v is not None}
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body).encode()
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            connection.request(method, path, body, sent)
            response = connection.getresponse()
            return response.status, response.headers, response.read()
        finally:
            connection.close()

    def call(self, method, path, body=None):
        """(status, data) or, when it is refused, (status, key of the message)."""
        status, _, raw = self.raw(method, path, body)
        data = json.loads(raw)
        return (status, data) if status == 200 else (status, data["error"]["id"])

    def get(self, path):
        return self._fine(*self.call("GET", path))

    def post(self, path, body=None):
        return self._fine(*self.call("POST", path, body or {}))

    @staticmethod
    def _fine(status, data):
        if status != 200:
            raise AssertionError("%s: %s" % (status, data))
        return data


class ServedCase(AppCase):
    """The same app, answering on a port."""

    def setUp(self):
        super().setUp()
        self.app.first_login.set()
        httpd = serve(self.app)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        self.page = Browser(self.app.port, self.app.token)


# ---------------------------------------------------------------------------
# Videos
# ---------------------------------------------------------------------------

TOOLS = media.Tools()
if os.environ.get("IPTVD_TEST_ALL") and not TOOLS.ready:
    raise RuntimeError("IPTVD_TEST_ALL is set, but there is no ffmpeg")
needs_ffmpeg = unittest.skipUnless(TOOLS.ready, "needs ffmpeg")
_folder = None

SUBTITLES = "1\n00:00:01,000 --> 00:00:02,000\nHello.\n\n2\n00:00:02,500 --> 00:00:03,500\nIs anybody there?\n"
CHAPTERS = ";FFMETADATA1\n" + "".join("[CHAPTER]\nTIMEBASE=1/1\nSTART=%d\nEND=%d\ntitle=Part %d\n" % (n * 2, n * 2 + 2, n + 1)
                                      for n in range(3))
X264 = ["-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p"]


def _picture(size, seconds, kind="testsrc2", more=""):
    return ["-f", "lavfi", "-i", "%s=size=%s:rate=25:duration=%d%s" % (kind, size, seconds, more)]


def _tones(count, seconds):
    return [a for n in range(count) for a in ("-f", "lavfi", "-i", "sine=frequency=%d:sample_rate=48000:duration=%d" % (
        330 + 110 * n, seconds))]


def _languages(*langs):
    return [a for n, lang in enumerate(langs) for a in ("-metadata:s:a:%d" % n, "language=" + lang)]


EXTRAS = ["-i", "extras.srt", "-i", "extras.txt", "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "3:s",
          "-map_chapters", "4", "-c:s", "srt", "-metadata:s:s:0", "language=eng"]
# name: arguments of ffmpeg. The heavy ones waste bytes on purpose, so there is something to save when optimizing them.
RECIPES = {
    "two-audios.mkv": _picture("640x360", 6) + _tones(2, 6) + EXTRAS + X264 + [
        "-crf", "28", "-c:a", "ac3", "-ac:a:0", "6", "-ac:a:1", "2"] + _languages("eng", "spa"),
    "ten-bits.mkv": _picture("320x180", 4) + _tones(1, 4) + [
        "-c:v", "libx265", "-preset", "ultrafast", "-pix_fmt", "yuv420p10le", "-x265-params", "log-level=error",
        "-c:a", "eac3"] + _languages("spa"),
    "old.avi": _picture("320x180", 4) + _tones(1, 4) + ["-c:v", "mpeg4", "-q:v", "5", "-c:a", "libmp3lame"],
    "dts.mkv": _picture("320x180", 4) + _tones(1, 4) + X264 + ["-c:a", "dca", "-strict", "-2", "-ac", "2"],
    "ready.mp4": _picture("320x180", 4) + _tones(1, 4) + X264 + ["-c:a", "aac"] + _languages("eng"),
    "heavy.mkv": _picture("640x360", 8, "gradients", ":seed=7:speed=0.02") + _tones(2, 8) + EXTRAS + X264 + [
        "-b:v", "8M", "-minrate", "8M", "-maxrate", "8M", "-bufsize", "8M", "-x264-params", "nal-hrd=cbr",
        "-c:a", "ac3", "-ac:a:0", "2", "-ac:a:1", "6"] + _languages("eng", "spa"),
}


def clip(name) -> str:
    """The path of one of the videos above, which is made the first time somebody asks for it."""
    global _folder
    if _folder is None:
        _folder = tempfile.mkdtemp(prefix="iptvd-clips-")
        atexit.register(shutil.rmtree, _folder, True)
        for extra, text in (("extras.srt", SUBTITLES), ("extras.txt", CHAPTERS)):
            with open(os.path.join(_folder, extra), "w", encoding="utf-8") as f:
                f.write(text)
    path = os.path.join(_folder, name)
    if not os.path.exists(path):
        if name == "noise.mkv":
            with open(path, "wb") as f:
                f.write(noise(2000000))
        else:
            subprocess.run([TOOLS.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y"] + RECIPES[name] + [path],
                           cwd=_folder, check=True, timeout=120)
    return path


def noise(size, seed=7) -> bytes:
    return random.Random(seed).getrandbits(size * 8).to_bytes(size, "big")


def tracks(path) -> list:
    """[(type, codec, language)] of a file."""
    found = media.probe(TOOLS.ffprobe, path)["streams"]
    return [(s["codec_type"], s["codec_name"], (s.get("tags") or {}).get("language", "und")) for s in found
            if s["codec_type"] in ("video", "audio", "subtitle")]
