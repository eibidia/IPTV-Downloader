"""The whole app with real videos: from the catalogue of a made-up provider to an MP4 in the folder."""
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from iptv_downloader import media, platforms
from iptv_downloader.demo import Catalogue, Clip, Provider

from .helpers import TOOLS, Browser, Case, ServedCase, clip, needs_ffmpeg, noise, tracks

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENGLISH = {**{k: v for k, v in os.environ.items() if k not in ("LC_ALL", "LC_MESSAGES")}, "LANG": "en_US.UTF-8"}


def picture_md5(path):
    """The compressed picture as it is, whatever it is wrapped in."""
    return subprocess.run([TOOLS.ffmpeg, "-v", "error", "-i", path, "-map", "0:V:0", "-c", "copy", "-f", "md5", "-"],
                          stdout=subprocess.PIPE, check=True, timeout=60).stdout


@needs_ffmpeg
class Videos(ServedCase):
    FILMS = {1: "two-audios.mkv", 2: "ten-bits.mkv", 3: "old.avi", 4: "dts.mkv", 5: "ready.mp4", 6: "heavy.mkv", 7: "noise.mkv"}

    def setUp(self):
        super().setUp()
        catalogue = Catalogue()
        for ident, name in self.FILMS.items():
            catalogue.add_movie(ident, "Film %d" % ident, video=clip(name), container_extension=name.rsplit(".")[-1])
        catalogue.add_series(9, "Show", seasons={1: [(91, 1, "Pilot"), (92, 2, "")]}, video=clip("ready.mp4"))
        self.provider = Provider(catalogue)
        self.addCleanup(self.provider.close)
        self.app.sign_in("xtream", self.provider.url, "demo", "demo")
        self.app.start_threads()

    def queue(self, *idents):
        return self.page.post("/api/queue", {"items": [{"kind": "movie", "id": n} for n in idents]})["keys"]

    def until(self, key, *states, timeout=60):
        def there():
            it = self.item(key)
            if it["state"] == "error" and "error" not in states:
                self.fail("%s: %s" % (key, it["error"]))
            return it if it["state"] in states else None
        return self.wait(there, timeout)

    def item(self, key):
        return next(it for it in self.page.get("/api/downloads")["items"] if it["key"] == key)

    def ranges(self):
        return [asked for path, asked in self.provider.requests if path.startswith("movie/")]

    def test_every_kind_of_file_ends_up_as_an_mp4(self):
        self.page.post("/api/settings", {"audio_lang": "es"})
        done = [self.until(key, "done")["path"] for key in self.queue(1, 2, 3, 4, 5)]
        self.assertEqual([os.path.relpath(path, self.dest) for path in done],
                         [os.path.join("Movies", "Film %d.mp4" % n) for n in (1, 2, 3, 4, 5)])
        self.assertEqual([tracks(path) for path in done], [
            [("video", "h264", "und"), ("audio", "ac3", "spa"), ("audio", "ac3", "eng"), ("subtitle", "mov_text", "eng")],
            [("video", "hevc", "und"), ("audio", "eac3", "spa")],
            [("video", "h264", "und"), ("audio", "aac", "und")],
            [("video", "h264", "und"), ("audio", "aac", "und")],
            [("video", "h264", "und"), ("audio", "aac", "eng")]])
        for name, path in zip(self.FILMS.values(), done):
            info = media.probe(TOOLS.ffprobe, path)
            self.assertAlmostEqual(media.duration(info), media.duration(media.probe(TOOLS.ffprobe, clip(name))), delta=0.3)
            if name != "old.avi":
                self.assertEqual(picture_md5(path), picture_md5(clip(name)), name)      # not a single bit of the picture changes
        self.assertEqual(media.pick_video(media.probe(TOOLS.ffprobe, done[1]))["codec_tag_string"], "hvc1")
        chapters = subprocess.run([TOOLS.ffprobe, "-v", "error", "-show_chapters", "-of", "json", done[0]], stdout=subprocess.PIPE,
                                  check=True).stdout
        self.assertEqual([c["tags"]["title"] for c in json.loads(chapters)["chapters"]], ["Part 1", "Part 2", "Part 3"])
        self.assertEqual((os.listdir(self.app.staging), self.provider.most_streams), ([], 1))

    def test_it_goes_on_after_every_cut(self):
        size = os.path.getsize(clip("heavy.mkv"))
        self.provider.cut_after = [size // 3, size // 3]
        path = self.until(self.queue(6)[0], "done")["path"]
        self.assertEqual(self.ranges(), [None, "bytes=%d-" % (size // 3), "bytes=%d-" % (size // 3 * 2)])
        self.assertEqual(picture_md5(path), picture_md5(clip("heavy.mkv")))

    def test_pausing_and_resuming(self):
        self.provider.bytes_per_s = 3000000
        a, b = self.queue(6, 5)
        self.wait(lambda: (self.item(a)["bytes_done"] or 0) > 500000)
        self.page.post("/api/downloads/%s/pause" % a)
        self.until(b, "done")                                       # the next one takes its turn
        self.assertEqual(self.item(a)["state"], "paused")
        self.page.post("/api/downloads/%s/resume" % a)
        path = self.until(a, "done")["path"]
        self.assertRegex(self.ranges()[-1], r"^bytes=[1-9]\d+-$")
        self.assertEqual(picture_md5(path), picture_md5(clip("heavy.mkv")))
        self.assertEqual(self.provider.most_streams, 1)

    def test_somebody_is_watching_television(self):
        self.provider.active_elsewhere = 1
        key = self.queue(5)[0]
        self.assertEqual(self.until(key, "waiting_line")["message"]["id"], "download.line_busy")
        self.assertTrue(self.page.get("/api/status")["line"]["busy"])
        self.assertEqual(self.ranges(), [])                         # it does not take the line from anybody
        self.provider.active_elsewhere = 0
        self.until(key, "done")

    def test_pausing_everything(self):
        self.provider.bytes_per_s = 2000000
        key = self.queue(6)[0]
        self.until(key, "downloading")
        self.page.post("/api/queue/pause")
        self.until(key, "queued")
        time.sleep(0.6)
        self.assertEqual((self.item(key)["state"], self.provider.streams), ("queued", 0))
        self.provider.bytes_per_s = None
        self.page.post("/api/queue/resume")
        self.until(key, "done")

    def test_what_goes_wrong_is_told(self):
        self.provider.next_statuses = [404]
        gone, bad = self.queue(5, 7)
        self.assertEqual(self.until(gone, "error")["error"]["id"], "download.gone")
        self.assertEqual(self.until(bad, "error")["error"]["id"], "convert.not_video")
        before = len(self.ranges())
        self.page.post("/api/downloads/%s/retry" % bad)
        time.sleep(0.5)
        self.until(bad, "error")
        self.assertEqual(len(self.ranges()), before)                # it is downloaded already
        self.page.post("/api/downloads/%s/retry" % gone)
        self.until(gone, "done")
        self.page.post("/api/downloads/%s/cancel" % bad)
        self.assertEqual(os.listdir(self.app.staging), [])

    def test_a_whole_season(self):
        keys = self.page.post("/api/queue/season", {"series_id": 9, "season": 1})["keys"]
        done = [self.until(key, "done")["path"] for key in keys]
        self.assertEqual([os.path.relpath(path, self.dest) for path in done], [
            os.path.join("Series", "Show", "Season 01", name) for name in ("Show - S01E01 - Pilot.mp4", "Show - S01E02.mp4")])

    def test_signing_out_halfway(self):
        self.provider.bytes_per_s = 2000000
        key = self.queue(6)[0]
        self.wait(lambda: self.item(key)["bytes_done"])
        self.page.post("/api/sign-out")
        self.wait(lambda: self.provider.streams == 0)
        self.assertEqual(self.item(key)["state"], "queued")
        self.provider.bytes_per_s = None
        self.page.post("/api/sign-in", {"kind": "xtream", "server": self.provider.url, "username": "demo", "password": "demo"})
        self.until(key, "done")
        self.assertIsNotNone(self.ranges()[-1])

    # --- optimizing ---------------------------------------------------------------------------------

    def optimize(self, key, device, **more):
        self.page.post("/api/optimize", dict({"keys": [key], "device": device, "level": "balanced", "audio": "all",
                                              "original": "keep"}, **more))

        def there():
            opt = self.item(key)["opt"]
            self.assertNotEqual(opt["state"], "error", opt["error"])
            return self.item(key) if opt["state"] == "done" else None
        return self.wait(there, 120)

    def test_fitting_it_to_two_devices(self):
        key = self.queue(6)[0]
        original = self.until(key, "done")["path"]
        device = self.page.post("/api/devices", {"name": "Small", "width": 320, "height": 180, "codec": "h264"})["saved"]
        measure = self.wait(lambda: list((self.item(key)["opt"] or {}).get("measures", {}).values()), 120)[0]
        self.assertEqual(measure["offer"], "offer")
        it = self.optimize(key, device, audio="one")
        self.assertEqual(it["path"], original[:-4] + " - Small.mp4")
        self.assertEqual(tracks(it["path"]), [("video", "h264", "und"), ("audio", "aac", "eng"), ("subtitle", "mov_text", "eng")])
        video = media.pick_video(media.probe(TOOLS.ffprobe, it["path"]))
        self.assertEqual((video["width"], video["height"], video["pix_fmt"]), (320, 180, "yuv420p"))
        self.assertLess(it["opt"]["size_after"], it["opt"]["size_before"] / 2)
        guess = measure["estimates"]["balanced"]["one"]
        self.assertLess(abs(guess - it["opt"]["size_after"]) / it["opt"]["size_after"], 0.25)
        self.assertEqual(picture_md5(original), picture_md5(clip("heavy.mkv")))
        if "hevc" not in self.page.get("/api/session")["checks"]["codecs"]:
            return
        phone = self.page.post("/api/devices", {"model": "iphone-17-pro"})["saved"]
        it = self.optimize(key, phone, level="small")               # from the original again, not from the small one
        self.assertEqual(it["path"], original[:-4] + " - iPhone 17 Pro.mp4")
        video = media.pick_video(media.probe(TOOLS.ffprobe, it["path"]))
        self.assertEqual((video["codec_name"], video["codec_tag_string"], video["width"]), ("hevc", "hvc1", 640))
        self.assertEqual([t[1:] for t in tracks(it["path"]) if t[0] == "audio"], [("aac", "eng"), ("aac", "spa")])

    def test_cancelling_halfway_leaves_everything_as_it_was(self):
        key = self.queue(6)[0]
        path = self.until(key, "done")["path"]
        self.app.save_device({"name": "Small", "width": 640, "height": 360, "codec": "h264"})
        before = sorted(os.listdir(os.path.dirname(path)))
        self.page.post("/api/optimize", {"keys": [key], "original": "keep"})
        self.wait(lambda: (self.item(key)["opt"] or {}).get("state") == "running")
        self.page.post("/api/downloads/%s/opt-cancel" % key)
        self.wait(lambda: self.app.opt_job != "run")
        self.assertIsNone(self.item(key)["opt"]["state"])
        self.assertEqual(sorted(os.listdir(os.path.dirname(path))), before)

    @unittest.skipUnless(TOOLS.ready, "needs ffmpeg")
    def test_hdr_on_a_screen_without_it(self):
        TOOLS.learn()
        if not TOOLS.hdr_filter or "libx265" not in TOOLS.encoders:
            self.skipTest("this ffmpeg cannot turn HDR into SDR")
        path = self.path("hdr.mkv")
        subprocess.run([TOOLS.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "gradients=s=640x360:r=25:d=6:seed=3", "-c:v", "libx265",
                        "-preset", "ultrafast", "-b:v", "6M", "-pix_fmt", "yuv420p10le", "-x265-params", "log-level=error:"
                        "colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc", "-color_primaries", "bt2020", "-color_trc",
                        "smpte2084", "-colorspace", "bt2020nc", path], check=True, timeout=120)
        self.provider.catalogue.files["movie", 5] = path
        key = self.queue(5)[0]
        self.until(key, "done")
        device = self.page.post("/api/devices", {"name": "Old", "width": 320, "height": 180, "codec": "h264"})["saved"]
        video = media.pick_video(media.probe(TOOLS.ffprobe, self.optimize(key, device)["path"]))
        self.assertEqual((video.get("color_transfer"), video["pix_fmt"]), ("bt709", "yuv420p"))


class Program(Case):
    """Started from the command line, like people do."""

    def setUp(self):
        super().setUp()
        self.running = []
        self.addCleanup(self.stop_all)
        catalogue = Catalogue()
        catalogue.add_movie(1, "A film nobody should read about", video=self.file("noise.mkv", noise(6000000)),
                            container_extension="mkv")
        self.provider = Provider(catalogue, username="someone", password="S3cret/Pass 42&ñ", bytes_per_s=1500000)
        self.addCleanup(self.provider.close)

    def stop_all(self):
        for process in self.running:
            process.kill()
            process.wait()
            process.stdout.close()

    def start(self, *more, **env):
        """(process, everything it prints, a browser that has opened its address)."""
        process = subprocess.Popen([sys.executable, "-m", "iptv_downloader", "--no-browser"] + list(more), cwd=ROOT,
                                   env=dict(ENGLISH, PYTHONIOENCODING="utf-8", **env), stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT)
        self.running.append(process)
        lines = []
        threading.Thread(target=lambda: lines.extend(iter(process.stdout.readline, b"")), daemon=True).start()
        return process, lines, self.wait(lambda: self.open(lines))

    @staticmethod
    def open(lines):
        m = re.search(rb"http://127\.0\.0\.1:(\d+)(/\?t=\S+)", b"".join(lines))
        if not m:
            return None
        page = Browser(int(m.group(1)))
        headers = page.raw("GET", m.group(2).decode(), headers={"Cookie": None})[1]
        page.headers["Cookie"] = headers["Set-Cookie"].partition(";")[0]
        return page

    def quit(self, process, page):
        page.post("/api/quit")
        self.assertEqual(process.wait(10), 0)

    def sign_in(self, page):
        page.post("/api/sign-in", {"kind": "xtream", "server": self.provider.url, "username": "someone",
                                   "password": self.provider.password})

    def test_opening_it_twice_and_closing_it(self):
        data = ("--data-dir", self.path("data"))
        process, _, page = self.start(*data)
        self.assertFalse(page.get("/api/session")["signed_in"])
        second, lines, other = self.start(*data)
        self.assertEqual((second.wait(10), other.port), (0, page.port))
        self.assertIn(b"already running", b"".join(lines))
        self.assertEqual(other.get("/api/ping")["ok"], True)
        self.quit(process, page)
        self.assertFalse(os.path.exists(self.path("data", "server.json")))
        with open(self.path("data", "log.txt"), encoding="utf-8") as f:
            self.assertIn("Closed", f.read())

    def test_the_language_of_the_terminal(self):
        """It is the computer's, until someone chooses one in the app."""
        data = ("--data-dir", self.path("data"))
        _, first, page = self.start(*data, LC_ALL="es_ES.UTF-8")
        self.assertIn("está en marcha".encode(), b"".join(first))
        self.start(*data)
        page.post("/api/settings", {"lang": "es"})
        _, second, _ = self.start(*data)
        self.assertIn("ya estaba en marcha".encode(), b"".join(second))
        help_text = subprocess.run([sys.executable, "-m", "iptv_downloader", "--help"], cwd=ROOT, stdout=subprocess.PIPE, timeout=30,
                                   env=dict(ENGLISH, PYTHONIOENCODING="utf-8", IPTVD_DATA_DIR=self.path("data"))).stdout
        self.assertIn("puerto en 127.0.0.1".encode(), help_text)

    @unittest.skipIf(platforms.WINDOWS, "Windows has no such signal")
    def test_closing_it_from_the_terminal(self):
        process, _, _ = self.start("--data-dir", self.path("data"))
        process.terminate()
        self.assertEqual(process.wait(10), 0)

    def test_cut_off_halfway_through_a_download(self):
        """The power goes out: the next day it goes on from the same byte. And nothing private is left anywhere."""
        data = ("--data-dir", self.path("data"))
        process, first, page = self.start(*data)
        self.sign_in(page)
        page.post("/api/settings", {"dest_dir": self.tmp})
        key = page.post("/api/queue", {"items": [{"kind": "movie", "id": 1}]})["keys"][0]
        self.wait(lambda: (page.get("/api/downloads")["items"][0]["bytes_done"] or 0) > 1000000)
        process.kill()
        process.wait()
        self.provider.bytes_per_s = None
        process, second, page = self.start(*data)
        self.assertEqual(page.get("/api/downloads")["items"][0]["state"], "queued")
        self.sign_in(page)
        self.wait(lambda: page.get("/api/downloads")["items"][0]["state"] in ("done", "error"))
        self.assertRegex([asked for path, asked in self.provider.requests if path == "movie/1.mkv"][-1], r"^bytes=[1-9]\d{5,}-$")
        with open(self.path("data", "staging", key + ".mkv"), "rb") as f:
            self.assertEqual(f.read(), noise(6000000))
        answers = b"".join(page.raw("GET", "/api/" + name)[2] for name in ("session", "settings", "status", "downloads"))
        self.quit(process, page)
        written = {"answers": answers, "output": b"".join(first + second)}
        for folder, _, files in os.walk(self.path("data")):
            for name in files:
                with open(os.path.join(folder, name), "rb") as f:
                    written[name] = f.read()
        password = self.provider.password.encode()
        for name, content in written.items():
            self.assertNotIn(b"S3cret", content, name)
            self.assertNotIn(password.hex().encode(), content, name)
        for name in ("log.txt",):
            self.assertNotIn(b"nobody should read", written[name])
            self.assertNotIn(b"someone", written[name])
            self.assertNotIn(self.provider.url.partition("//")[2].encode(), written[name])

    def test_the_demo_leaves_nothing_behind(self):
        os.makedirs(self.path("temporary"))
        where = dict.fromkeys(("TMPDIR", "TEMP", "TMP"), self.path("temporary"))
        process, _, page = self.start("--demo", **where)
        session = page.get("/api/session")
        self.assertEqual((session["signed_in"], session["demo"], session["setup"]), (True, True, None))
        self.assertEqual(len(page.get("/api/movies")["items"]), 18)
        self.assertEqual(len(page.get("/api/series")["items"]), 2)
        self.assertEqual(len(os.listdir(self.path("temporary"))), 1)
        self.quit(process, page)
        self.assertEqual(os.listdir(self.path("temporary")), [])

    @needs_ffmpeg
    def test_the_clip_of_the_demo_stops_with_it(self):
        video = Clip(TOOLS, self.path("clip.mkv"))
        threading.Thread(target=video, daemon=True).start()
        process = self.wait(lambda: video.process)
        video.close()
        self.assertIsNotNone(process.poll())
        self.assertIsNone(video())
        self.assertFalse(os.path.exists(video.path))

    def test_a_port_that_is_taken(self):
        port = self.provider.httpd.server_address[1]
        done = subprocess.run([sys.executable, "-m", "iptv_downloader", "--no-browser", "--port", str(port), "--data-dir",
                               self.path("data")], cwd=ROOT, env=ENGLISH, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        self.assertEqual((done.returncode, b"Port %d cannot be used" % port in done.stderr), (1, True))

    def test_help(self):
        done = subprocess.run([sys.executable, "-m", "iptv_downloader", "--version"], cwd=ROOT, stdout=subprocess.PIPE, timeout=30)
        self.assertRegex(done.stdout.decode(), r"^IPTV Downloader \d+\.\d+\.\d+")
        self.assertTrue(tempfile.gettempdir())
