"""The local web server: who gets in, and what the page receives."""
import json
import os
import threading
import urllib.parse
from unittest import mock

from iptv_downloader import platforms
from iptv_downloader.demo import Catalogue, Provider
from iptv_downloader.server import WEB

from .helpers import ServedCase, needs_ffmpeg


class Door(ServedCase):
    """The page belongs to whoever opened the app. No other web page can use it, nor any other computer reach it."""
    ALONE = {"Cookie": None, "X-IPTVD": None}

    def status(self, method, path, body=None, **headers):
        return self.page.raw(method, path, body, {k.replace("_", "-"): v for k, v in headers.items()})[0]

    def test_it_starts_without_asking_the_network(self):
        with mock.patch("socket.getfqdn", side_effect=AssertionError("asked for the name of this computer")):
            Provider().close()          # it runs on the same server as the app

    def test_without_the_cookie(self):
        status, headers, page = self.page.raw("GET", "/", headers=self.ALONE)
        self.assertEqual((status, headers["Content-Type"]), (401, "text/html; charset=utf-8"))
        self.assertIn(b"not open in this tab", page)
        spanish = dict(self.ALONE, **{"Accept-Language": "es-ES"})
        self.assertIn("pestaña".encode(), self.page.raw("GET", "/", headers=spanish)[2])
        self.app.config["lang"] = "en"          # the one chosen in the app goes before the browser's
        self.assertIn(b"not open in this tab", self.page.raw("GET", "/", headers=spanish)[2])
        for cookie in (None, "iptvd_session=" + "0" * 64, "other=" + self.app.token):
            status, _, answer = self.page.raw("GET", "/api/session", headers={"Cookie": cookie})
            self.assertEqual((status, json.loads(answer)["error"]["id"]), (401, "err.reopen"))
            self.assertEqual(self.status("GET", "/js/main.js", Cookie=cookie), 401)

    def test_the_address_opens_it_once(self):
        address = self.app.url()
        self.assertNotIn(self.app.token, address)
        path = address[address.index("/?"):]
        status, headers, _ = self.page.raw("GET", path, headers=self.ALONE)
        self.assertEqual((status, headers["Location"]), (302, "/"))
        self.assertEqual(headers["Set-Cookie"], "iptvd_session=%s; HttpOnly; SameSite=Strict; Path=/" % self.app.token)
        self.assertEqual(self.page.raw("GET", path, headers=self.ALONE)[0], 401)
        status, headers, _ = self.page.raw("GET", path)                     # going back in the browser that has it open
        self.assertEqual((status, headers["Set-Cookie"]), (302, None))
        self.assertEqual(self.page.raw("GET", "/?t=guess", headers=self.ALONE)[0], 401)

    def test_other_pages_cannot_use_it(self):
        own = "127.0.0.1:%d" % self.app.port
        for host, origin, expected in ((own, None, 200), (own, "http://" + own, 200), ("localhost:%d" % self.app.port, None, 200),
                                       ("evil.example", None, 403), ("127.0.0.1", None, 403), (own, "http://evil.example", 403),
                                       (own, "null", 403)):
            self.assertEqual(self.status("GET", "/api/status", Host=host, Origin=origin), expected, (host, origin))
        self.assertEqual(self.status("GET", "/api/status", X_IPTVD=None), 403)
        self.assertEqual(self.status("POST", "/api/queue/pause", {}, X_IPTVD=None), 403)
        self.assertFalse(self.app.paused_all)

    def test_only_the_files_of_the_page(self):
        for path in ("/../server.py", "/%2e%2e/server.py", "/js/../../server.py", "/..%2fserver.py", "//etc/passwd", "/locales",
                     "/icon.svg%00.js", "/nothing.js", "/js/", "/%5c..%5cserver.py"):
            self.assertEqual(self.status("GET", path), 404, path)
        for path in ("/", "/index.html", "/style.css", "/icon.svg", "/js/main.js", "/locales/es.json"):
            self.assertEqual(self.status("GET", path), 200, path)

    def test_what_every_answer_carries(self):
        for path in ("/", "/js/main.js", "/api/status"):
            headers = self.page.raw("GET", path)[1]
            self.assertIn("default-src 'none'; script-src 'self'", headers["Content-Security-Policy"])
            self.assertEqual((headers["X-Content-Type-Options"], headers["Cache-Control"], headers["Referrer-Policy"]),
                             ("nosniff", "no-store", "no-referrer"))
        self.assertEqual(self.page.raw("HEAD", "/")[2], b"")

    def test_the_page_fits_its_own_rules(self):
        """Nothing inline and nothing from outside, or the policy above would leave it broken."""
        for folder, _, files in os.walk(WEB):
            for name in files:
                with open(os.path.join(folder, name), encoding="utf-8") as f:
                    text = f.read()
                self.assertNotRegex(text, r"innerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function", name)
                if name.endswith(".html"):
                    self.assertNotRegex(text, r"<script(?![^>]*\bsrc=)|\son[a-z]+=|\sstyle=|<style", name)
                if name.endswith((".html", ".css", ".js")):
                    self.assertNotRegex(text, r"(?:src|href|from|url\()\s*=?\s*[\"']?https?:", name)

    def test_requests_out_of_shape(self):
        self.assertEqual(self.status("POST", "/api/settings", b"x" * 70000), 413)
        for body in (b"{", b"[1]", b'"x"', b"\xff\xfe"):
            self.assertEqual(self.status("POST", "/api/settings", body), 400)
        self.assertEqual(self.status("PUT", "/api/settings", {}), 405)
        self.assertEqual(self.status("POST", "/", {}), 405)
        self.assertEqual(self.status("GET", "/api/nothing"), 404)
        self.assertEqual(self.status("POST", "/api/nothing", {}), 404)

    def test_an_error_inside_is_not_told(self):
        with mock.patch.object(self.app, "status_payload", side_effect=RuntimeError("the details")):
            self.assertEqual(self.page.call("GET", "/api/status"), (500, "err.internal"))
        self.assertIn("the details", self.log())

    def test_many_at_once(self):
        found = []

        def ask(path):
            for _ in range(5):
                found.append(self.page.raw("GET", path)[0])
        threads = [threading.Thread(target=ask, args=(path,)) for path in ("/", "/js/main.js", "/api/status", "/api/downloads") * 10]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual((len(found), set(found)), (200, {200}))


class Page(ServedCase):
    """What the page does, against a provider that answers."""

    def setUp(self):
        super().setUp()
        self.app.source = None
        self.app.config.update(dest_dir=None, folder_lang=None)
        c = self.catalogue = Catalogue()
        classics, night = c.category("movies", "Classics"), c.category("movies", "XXX")
        c.add_movie(1, "EN | Metropolis", classics, year="1927", added="100", container_extension="mkv")
        c.add_movie(2, "Nosferatu (1922)", classics, added="4000000000")
        c.add_movie(3, "Something else", night)
        c.add_series(5, "Pioneer One", c.category("series", "Shows"), {
            1: [(51, 1, "Earthfall"), (52, 2, "The Man")], 2: [(61, 1, "")]}, releaseDate="2010-06-16")
        self.provider = Provider(c)
        self.addCleanup(self.provider.close)

    def sign_in(self, **more):
        return self.page.post("/api/sign-in", dict({"kind": "xtream", "server": self.provider.url, "username": "demo",
                                                    "password": "demo"}, **more))

    def ready(self):
        """Signed in and with a folder."""
        self.sign_in()
        self.page.post("/api/settings", {"dest_dir": self.dest})

    def queue(self, *items):
        return self.page.post("/api/queue", {"items": list(items)})

    # --- the first run ---------------------------------------------------------------------

    def test_the_first_steps(self):
        session = self.page.get("/api/session")
        self.assertEqual((session["signed_in"], session["setup"], session["first_run"]), (False, "provider", True))
        session = self.sign_in()
        self.assertEqual((session["signed_in"], session["setup"]), (True, "folder"))
        self.assertEqual((session["provider"]["server"], session["account"]["max_connections"]), (self.provider.url, 1))
        self.assertEqual(self.page.call("POST", "/api/queue", {"items": [{"kind": "movie", "id": 1}]}), (409, "folder.none"))
        self.page.post("/api/settings", {"dest_dir": self.dest})
        self.assertEqual(self.page.get("/api/session")["setup"], "device")
        groups = self.page.get("/api/devices")["groups"]
        saved = self.page.post("/api/devices", {"model": groups[0]["devices"][0]["id"]})
        self.assertEqual(saved["device"], saved["saved"])
        self.page.post("/api/settings", {"setup_done": True})
        session = self.page.get("/api/session")
        self.assertEqual((session["setup"], session["first_run"]), (None, False))

    def test_the_password_is_never_told(self):
        self.provider.password = "S3cret/Pass 42&ñ"
        self.sign_in(password="S3cret/Pass 42&ñ")
        for path in ("/api/session", "/api/settings", "/api/status", "/api/downloads", "/api/movies"):
            self.assertNotIn(b"S3cret", self.page.raw("GET", path)[2])
        for folder, _, files in os.walk(self.app.data_dir):
            for name in files:
                with open(os.path.join(folder, name), "rb") as f:
                    self.assertNotIn(b"S3cret", f.read(), name)

    def test_when_it_does_not_get_in(self):
        with self.assertRaisesRegex(AssertionError, "401: login.credentials"):
            self.sign_in(password="wrong")
        self.assertIsNone(self.app.config["provider"])
        with self.assertRaisesRegex(AssertionError, "400: login.empty"):
            self.sign_in(password="")
        self.assertEqual(self.page.call("GET", "/api/movies"), (401, "err.signed_out"))

    def test_choosing_a_folder(self):
        os.makedirs(self.path("films", "Old ones"))
        os.makedirs(self.path("films", ".hidden"))
        self.assertTrue(self.page.get("/api/folders")["places"])
        seen = self.page.get("/api/folders?path=" + urllib.parse.quote(self.path("films")))
        self.assertEqual(([f["name"] for f in seen["folders"]], seen["parent"], seen["writable"]), (["Old ones"], self.tmp, True))
        new = self.page.post("/api/folders", {"parent": self.path("films"), "name": "Night: one/two"})["path"]
        self.assertEqual(new, self.path("films", "Night - one-two"))
        self.assertEqual(self.page.post("/api/settings", {"dest_dir": new})["dest_dir"], new)
        self.assertEqual(os.listdir(new), [])
        for where, expected in (("films", (400, "folder.not_absolute")), (self.path("nothing"), (404, "folder.missing"))):
            self.assertEqual(self.page.call("POST", "/api/settings", {"dest_dir": where}), expected)
        self.assertEqual(self.page.call("POST", "/api/folders", {"parent": new, "name": " .. "}), (400, "folder.no_name"))
        self.assertEqual(self.page.call("GET", "/api/folders?path=nothing"), (404, "folder.missing"))

    def test_settings_that_make_no_sense(self):
        for wrong in ({"lang": "xx"}, {"audio_lang": "klingon"}):
            self.assertEqual(self.page.call("POST", "/api/settings", wrong), (400, "err.request"))
        self.assertEqual(self.page.call("POST", "/api/settings", {"device": "nokia"}), (404, "device.unknown"))
        self.assertIn(self.page.call("POST", "/api/settings", {"dest_dir": "/tmp\x00/x"})[0], (400, 404))
        changed = self.page.post("/api/settings", {"lang": "es", "hide_adult": False})
        self.assertEqual((changed["lang"], changed["audio_lang"], changed["hide_adult"]), ("es", "es", False))

    def test_my_devices(self):
        first = self.page.post("/api/devices", {"model": "pixel-9", "codec": "h264"})["saved"]
        own = self.page.post("/api/devices", {"name": "Kitchen", "width": 800, "height": 1280, "use": True})
        self.assertEqual([(d["name"], d["long"], d["short"], d["codec"]) for d in own["devices"]],
                         [("Pixel 9", 2424, 1080, "h264"), ("Kitchen", 1280, 800, "hevc")])
        self.assertEqual(own["device"], own["saved"])
        self.assertEqual(self.page.post("/api/devices/%s/remove" % own["saved"])["device"], first)
        self.assertEqual(self.page.call("POST", "/api/devices", {"name": "", "width": 1, "height": 1})[0], 400)

    # --- the catalogue ------------------------------------------------------------------------

    def test_films(self):
        self.ready()
        films = self.page.get("/api/movies")
        self.assertEqual([(m["id"], m["is_new"], m["state"]) for m in films["items"]], [(2, True, None), (1, False, None)])
        self.assertEqual([(c["name"], c["count"]) for c in self.page.get("/api/categories?type=movies")["items"]], [("Classics", 2)])
        self.page.post("/api/settings", {"hide_adult": False})
        self.assertEqual(len(self.page.get("/api/movies")["items"]), 3)
        self.assertEqual(len(self.page.get("/api/categories?type=movies")["items"]), 2)
        self.catalogue.add_movie(4, "Detour", "1", added="4000000001")
        self.assertEqual(len(self.page.get("/api/movies")["items"]), 3)                 # the list lasts for a while
        self.assertEqual(self.page.get("/api/movies?refresh=1")["items"][0]["id"], 4)
        self.provider.list_status = 500
        self.assertEqual(len(self.page.get("/api/movies?refresh=1")["items"]), 4)       # better than nothing

    def test_series(self):
        self.ready()
        self.assertEqual([s["name"] for s in self.page.get("/api/series")["items"]], ["Pioneer One"])
        show = self.page.get("/api/series/5")
        self.assertEqual([(s["season"], len(s["episodes"])) for s in show["seasons"]], [(1, 2), (2, 1)])
        self.assertEqual(self.page.call("GET", "/api/series/77"), (404, "err.no_series"))

    def test_the_provider_is_down(self):
        self.ready()
        self.provider.list_status = 500
        self.assertEqual(self.page.call("GET", "/api/movies")[0], 502)

    def test_half_an_emoji_in_a_title(self):
        self.catalogue.movies[1]["name"] = "Nosferatu \ud83d"
        self.ready()
        self.assertEqual(self.page.get("/api/movies")["items"][0]["name"], "Nosferatu \ufffd")

    # --- the queue --------------------------------------------------------------------------------

    def test_what_is_asked_for(self):
        self.ready()
        done = self.queue({"kind": "movie", "id": 1}, {"kind": "movie", "id": 99}, {"kind": "episode", "series_id": 5, "id": 61})
        self.assertEqual((done["added"], done["skipped"], len(done["keys"])), (2, 1, 2))
        self.assertEqual(self.page.post("/api/queue/season", {"series_id": 5, "season": 1})["added"], 2)
        self.assertEqual(self.page.call("POST", "/api/queue/season", {"series_id": 5, "season": 9}), (404, "err.no_season"))
        self.assertEqual(self.page.call("POST", "/api/queue", {"items": "all"}), (400, "err.request"))
        self.assertEqual(self.page.call("POST", "/api/queue", {"items": [{"kind": "movie"}]}), (400, "err.request"))
        seen = self.page.get("/api/downloads")
        self.assertEqual([(it["kind"], it["title"], it["series"], it["year"]) if it["kind"] == "episode" else
                          (it["kind"], it["title"], it["year"]) for it in map(_with_series, seen["items"])],
                         [("movie", "Metropolis", 1927), ("episode", "", "Pioneer One", 2010),
                          ("episode", "Earthfall", "Pioneer One", 2010), ("episode", "The Man", "Pioneer One", 2010)])
        self.assertEqual(self.page.get("/api/movies")["items"][1]["state"], "queued")
        self.assertEqual(self.page.get("/api/status")["counts"]["queued"], 4)

    def test_buttons_of_a_title(self):
        self.ready()
        key = self.queue({"kind": "movie", "id": 1})["keys"][0]
        self.assertRegex(key, r"^movie-1-[0-9a-f]{6}$")
        self.page.post("/api/downloads/%s/pause" % key)
        self.assertEqual(self.app.index[key]["state"], "paused")
        self.assertEqual(self.page.call("POST", "/api/downloads/%s/pause" % key), (409, "err.not_now"))
        self.page.post("/api/downloads/%s/cancel" % key)
        self.assertEqual(self.page.call("POST", "/api/downloads/%s/cancel" % key), (404, "err.no_item"))
        self.assertEqual(self.page.call("POST", "/api/downloads/..%2f..%2f/cancel"), (404, "err.request"))
        self.assertEqual(self.page.post("/api/queue/pause"), {"paused_all": True})
        self.assertEqual(self.page.post("/api/queue/resume"), {"paused_all": False})

    def test_following_a_series(self):
        self.ready()
        self.page.post("/api/follow", {"series_id": 5, "follow": True})
        self.assertEqual(self.page.post("/api/follow/check"), {"new_episodes": 0})
        self.catalogue.add_episode(5, 2, 62, 2, "New one")
        self.assertEqual(self.page.post("/api/follow/check"), {"new_episodes": 1})
        self.assertEqual(self.page.post("/api/follow/check"), {"new_episodes": 0})
        self.assertEqual([(it["id"], it["source"]) for it in self.app.items], [(62, "auto")])
        notice = self.page.get("/api/status")["notices"][-1]["message"]
        self.assertEqual((notice["id"], notice["args"]), ("notice.new_episodes", {"n": 1, "series": "Pioneer One"}))
        self.assertTrue(self.page.get("/api/series")["items"][0]["followed"])
        self.page.post("/api/follow", {"series_id": 5, "follow": False})
        self.catalogue.add_episode(5, 2, 63, 3)
        self.assertEqual(self.page.post("/api/follow/check"), {"new_episodes": 0})

    # --- coming and going -----------------------------------------------------------------------------

    def test_signing_out_and_in(self):
        self.ready()
        self.queue({"kind": "movie", "id": 1})
        session = self.page.post("/api/sign-out")
        self.assertEqual((session["signed_in"], session["setup"], session["provider"]["username"]), (False, "provider", "demo"))
        self.assertIsNone(self.app.secrets.get("demo"))
        self.assertEqual([it["mine"] for it in self.page.get("/api/downloads")["items"]], [False])
        with self.assertRaisesRegex(AssertionError, "400: login.empty"):
            self.sign_in(password="")
        self.sign_in()
        self.assertEqual([it["mine"] for it in self.page.get("/api/downloads")["items"]], [True])
        self.sign_in(password="", user_agent="Television/1.0")          # the system still has the password
        self.assertIn("Television/1.0", self.provider.user_agents)

    def open_again(self):
        app = self.open_app()
        app.secrets, app.source = self.app.secrets, None
        app.sign_in_again()
        return app

    def test_it_signs_in_by_itself_the_next_day(self):
        self.ready()
        self.assertEqual(self.open_again().source.username, "demo")
        self.provider.password = "changed"
        app = self.open_again()
        self.assertIsNone(app.source)
        self.assertEqual(app.session_payload()["error"]["id"], "login.credentials")

    def test_with_a_playlist(self):
        self.provider.only_playlist = True
        link = self.provider.url + "/get.php?username=demo&password=demo&type=m3u_plus"
        session = self.sign_in(kind="m3u", server=link, username="", password="")
        self.assertEqual((session["provider"]["kind"], session["provider"]["server"]), ("m3u", "127.0.0.1"))
        with open(self.path("data", "config.json"), encoding="utf-8") as f:
            self.assertNotIn("get.php", f.read())
        self.assertEqual(len(self.page.get("/api/movies")["items"]), 2)
        self.assertEqual(os.listdir(self.app.cache_dir), [])            # addresses with the password stay out of the disk
        self.catalogue.add_movie(4, "Detour", "1")
        self.assertEqual(len(self.page.get("/api/movies?refresh=1")["items"]), 2)       # it was read a moment ago
        self.app.source.read_at -= 60
        self.assertEqual(len(self.page.get("/api/movies?refresh=1")["items"]), 3)
        self.assertEqual(self.open_again().source.kind, "m3u")

    def test_two_accounts_do_not_mix(self):
        self.ready()
        first = self.queue({"kind": "movie", "id": 1})["keys"][0]
        self.page.get("/api/movies")
        self.provider.username = "other"
        self.catalogue.movies[0]["name"] = "Another film"
        self.sign_in(username="other")
        self.assertEqual(self.page.get("/api/movies")["items"][1]["name"], "Another film")
        second = self.queue({"kind": "movie", "id": 1})["keys"][0]
        self.assertNotEqual(first, second)
        self.assertEqual([it["mine"] for it in self.page.get("/api/downloads")["items"]], [False, True])

    def test_closing_it_from_the_page(self):
        self.page.post("/api/quit")
        self.wait(self.app.stopping.is_set, 3)

    def test_opening_the_folder(self):
        self.assertEqual(self.page.call("POST", "/api/open-folder"), (404, "folder.missing"))
        self.ready()
        with mock.patch.object(platforms, "open_folder") as opened:
            self.page.post("/api/open-folder")
        opened.assert_called_once_with(self.dest)

    @needs_ffmpeg
    def test_what_works_here(self):
        checks = self.page.get("/api/session")["checks"]
        self.assertTrue(checks["ffmpeg"])
        self.assertLessEqual(set(checks["codecs"]), {"hevc", "h264"})


def _with_series(it):
    return dict({"series": None}, **it)
