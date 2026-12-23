"""What providers send, which is not always what it should be."""
from iptv_downloader import sources
from iptv_downloader.common import FetchError, LoginError, clean_text, json_bytes, redact, register_secret, to_int
from iptv_downloader.demo import Catalogue, Provider
from iptv_downloader.net import Client

from .helpers import Case


class Addresses(Case):
    def test_whatever_people_paste_as_the_server(self):
        for text, bases in (
                ("  panel.example:8080/ ", ["http://panel.example:8080", "https://panel.example:8080"]),
                ("HTTPS://panel.example/", ["https://panel.example"]),
                ("http://p.example/player_api.php?x=1", ["http://p.example"]),
                ("http://p.example/c/", ["http://p.example"]),
                ("http://p.example/tv/get.php?username=u&password=p&type=m3u_plus", ["http://p.example/tv"]),
                ("http://p.example/playlist/u/p/m3u_plus", ["http://p.example"]),
                ("http://[::1]:80", ["http://[::1]:80"]),
                ("", []), ("ftp://p.example", []), ("http://p.example:99999", []), ("http://", [])):
            self.assertEqual(sources.server_candidates(text), bases, text)

    def test_user_and_password_inside_the_link(self):
        inside = sources.credentials_in
        self.assertEqual(inside("http://p.example/get.php?username=me&password=a%26b&type=m3u"), ("me", "a&b"))
        self.assertEqual(inside("p.example/playlist/me/a%2Fb/m3u_plus"), ("me", "a/b"))
        for nothing in ("http://p.example/list.m3u", "http://p.example/get.php?username=me", "", None):
            self.assertIsNone(inside(nothing))

    def test_only_the_host_is_shown(self):
        self.assertEqual(sources.server_label("http://me:secret@p.example:8080/list.m3u?token=1"), "p.example")

    def test_adult_categories(self):
        for name in ("XXX | Adults", "Cinema +18", "18+ Night", "Eróticas", "EROTIC"):
            self.assertTrue(sources.is_adult(name), name)
        self.assertFalse(sources.is_adult("Premieres 2018"))


class Panel(Case):
    def test_films_with_numbers_as_text_and_gaps(self):
        film = sources.read_movie({"stream_id": "12", "name": "Metropolis (1927)", "added": "1764850000", "year": None,
                                   "container_extension": "MKV", "stream_icon": "", "category_id": 4, "rating": 8.3})
        self.assertEqual(film, {"id": 12, "name": "Metropolis (1927)", "cover": None, "added": 1764850000,
                                "category_id": "4", "ext": "mkv", "year": 1927, "rating": "8.3"})
        for bad in ({"stream_id": "-4"}, {"stream_id": "x"}, {}, None, "film"):
            self.assertIsNone(sources.read_movie(bad))

    def test_seasons_as_a_dictionary_or_as_lists(self):
        def numbers(episodes):
            info = sources.read_series_info({"info": {"name": "Show", "releaseDate": "2013-05-01"}, "episodes": episodes}, 1)
            self.assertEqual((info["name"], info["year"]), ("Show", 2013))
            return [(s["season"], [e["id"] for e in s["episodes"]]) for s in info["seasons"]]
        one, two, other = {"id": "7", "episode_num": 1}, {"id": 8, "episode_num": "2"}, {"id": 9, "season": 3}
        self.assertEqual(numbers({"2": [two, one], "1": {"a": other}}), [(2, [7, 8]), (3, [9])])
        self.assertEqual(numbers([[one], [two]]), [(1, [7]), (2, [8])])
        for nothing in (None, [], {}, "x", {"1": None}, [[{"id": "x"}, {"id": -1}, 5]]):
            self.assertEqual(numbers(nothing), [])

    def test_size_from_length_and_bitrate(self):
        size = sources.media_size
        self.assertEqual(size({"duration_secs": 7200, "bitrate": 4000}), 3600000000)
        self.assertEqual(size({"duration": "02:00:00", "bitrate": "4000"}), 3600000000)
        self.assertEqual(size({"duration": "45:00", "bitrate": 1000}), 337500000)
        self.assertEqual(size({"duration_secs": 7200, "bitrate": 4000000}), 3600000000)     # in bits per second
        for bad in (None, [], "", {}, {"duration_secs": 7200}, {"bitrate": 4000}, {"duration_secs": 7200, "bitrate": 0},
                    {"duration_secs": 5, "bitrate": 4000}, {"duration": "N/A", "bitrate": 4000},
                    {"duration_secs": 7200, "bitrate": 12}, {"duration_secs": "x", "bitrate": "y"}):
            self.assertIsNone(size(bad), bad)

    def test_odd_numbers_and_half_an_emoji(self):
        self.assertEqual([to_int(v) for v in ("5", 5.9, " 7 ", "3.0", True, "x", "", None, float("nan"), float("inf"))],
                         [5, 5, 7, 3, 1, None, None, None, None, None])
        self.assertEqual(clean_text("Film \ud83d!"), "Film \ufffd!")
        self.assertIn(b"\\ud83d", json_bytes({"name": "\ud83d"}))


PLAYLIST = """\ufeff#EXTM3U
#EXTINF:-1 tvg-logo="http://img.example/1.png" group-title="News",Channel One
http://p.example/live/u/p/1.ts
#EXTINF:-1 group-title="News",Channel Two
http://p.example/two.m3u8
#EXTINF:-1 tvg-logo="http://img.example/2.png" group-title="Classics",Metropolis (1927)
http://p.example/movie/u/p/77.mkv
#EXTINF:-1 group-title="Classics",Nosferatu, a Symphony of Horror
http://files.example/nosferatu.mp4?key=1
#EXTINF:-1 group-title="Shows" tvg-logo="http://img.example/3.png",Pioneer One S01 E02 The Man
http://p.example/series/u/p/102.mkv
#EXTINF:-1 group-title="Shows",Pioneer One S01E01
http://p.example/series/u/p/101.mkv
#EXTINF:-1 group-title="Shows",Caminandes 1x03 Llamigos
http://files.example/caminandes-3.mp4
#EXTINF:-1 tvg-name="From the name",
#EXTGRP:Loose
clips/detour.mkv
#EXTINF:-1 group-title="Classics",Metropolis (1927)
http://p.example/movie/u/p/77.mkv
""".splitlines()


class Playlist(Case):
    def setUp(self):
        super().setUp()
        self.found = sources.read_playlist(PLAYLIST, "http://files.example/lists/all.m3u")

    def test_films(self):
        films = {m["name"]: m for m in self.found["movies"].values()}
        self.assertEqual(sorted(films), ["From the name", "Metropolis (1927)", "Nosferatu, a Symphony of Horror"])
        self.assertEqual((films["Metropolis (1927)"]["id"], films["Metropolis (1927)"]["year"]), (77, 1927))
        self.assertEqual(films["From the name"]["category_id"], "Loose")
        self.assertEqual(self.found["urls"]["movie", films["From the name"]["id"]], "http://files.example/lists/clips/detour.mkv")
        self.assertEqual(self.found["entries"], 9)

    def test_series(self):
        shows = {s["name"]: [(e["season"], e["num"], e["title"]) for e in s["episodes"]] for s in self.found["series"].values()}
        self.assertEqual(shows, {"Pioneer One": [(1, 2, "The Man"), (1, 1, "")], "Caminandes": [(1, 3, "Llamigos")]})

    def test_numbers_do_not_change_between_readings(self):
        again = sources.read_playlist(PLAYLIST, "http://files.example/lists/all.m3u")
        self.assertEqual(again["urls"], self.found["urls"])
        self.assertTrue(all(ident < 2 ** 53 for _, ident in again["urls"]))         # JavaScript can hold them


class Connecting(Case):
    def setUp(self):
        super().setUp()
        catalogue = Catalogue()
        catalogue.add_movie(1, "Metropolis", catalogue.category("movies", "Classics"))
        catalogue.add_series(5, "Pioneer One", catalogue.category("series", "Shows"), {1: [(51, 1, "Earthfall")]})
        self.provider = Provider(catalogue)
        self.addCleanup(self.provider.close)
        self.host = self.provider.url.partition("://")[2]

    def connect(self, server, username="demo", password="demo", kind="xtream", agent=None):
        return sources.connect(Client(agent), kind, server, username, password)

    def refusal(self, *args, **kwargs):
        with self.assertRaises(LoginError) as caught:
            self.connect(*args, **kwargs)
        return caught.exception.status, caught.exception.message["id"]

    def link(self, password="demo"):
        return "%s/get.php?username=demo&password=%s&type=m3u_plus" % (self.provider.url, password)

    def test_server_user_and_password(self):
        source, account = self.connect(self.host, agent="Television/1.0")
        self.assertEqual((source.server, account["status"], account["max_connections"]), (self.provider.url, "Active", 1))
        self.assertEqual([m["name"] for m in source.movies()], ["Metropolis"])
        self.assertEqual(source.series_info(5)["seasons"][0]["episodes"][0]["id"], 51)
        self.assertEqual(source.stream_url("movie", 1, "mkv"), self.provider.url + "/movie/demo/demo/1.mkv")
        self.assertEqual(self.provider.user_agents, {"Television/1.0"})

    def test_a_pasted_link_is_enough(self):
        for kind in ("xtream", "m3u"):
            source, _ = self.connect(self.link(), "", "", kind)
            self.assertEqual((source.kind, source.server, source.username), ("xtream", self.provider.url, "demo"))

    def test_a_provider_with_nothing_but_the_playlist(self):
        self.provider.only_playlist = True
        source, account = self.connect(self.link(), "", "", "m3u")
        self.assertEqual((source.kind, source.server, account["status"]), ("m3u", "127.0.0.1", None))
        self.assertEqual([c["name"] for c in source.categories("movies")], ["Classics"])
        self.assertEqual(source.stream_url("movie", 1, "mkv"), self.provider.url + "/movie/demo/demo/1.mp4")
        show = source.series()[0]
        self.assertEqual(source.series_info(show["id"])["seasons"][0]["episodes"][0]["title"], "Earthfall")
        self.assertNotIn("demo", source.owner)

    def test_why_it_does_not_get_in(self):
        self.assertEqual(self.refusal(self.host, password="wrong"), (401, "login.credentials"))
        self.assertEqual(self.refusal(self.host, password=""), (400, "login.empty"))
        self.assertEqual(self.refusal("", "", "", "m3u"), (400, "login.empty_link"))
        self.assertEqual(self.refusal("http://127.0.0.1:9"), (502, "login.connect"))
        self.provider.account["status"] = "Expired"
        self.assertEqual(self.refusal(self.host), (403, "login.expired"))
        self.assertEqual(self.refusal(self.link(), "", "", "m3u"), (403, "login.expired"))
        self.provider.only_playlist = True
        self.assertEqual(self.refusal(self.provider.url), (502, "login.not_panel"))
        self.assertEqual(self.refusal(self.link("wrong"), "", "", "m3u"), (401, "login.playlist_refused"))
        self.assertEqual(self.refusal(self.provider.url + "/posters/sintel.svg", "", "", "m3u"), (422, "login.only_live"))
        self.provider.catalogue = Catalogue()
        self.assertEqual(self.refusal(self.link(), "", "", "m3u"), (422, "login.only_live"))

    def test_lists_that_fail(self):
        source, _ = self.connect(self.host)
        self.provider.list_status = 500
        with self.assertRaises(FetchError):
            source.movies()
        with self.assertRaises(FetchError):
            source.series()


class Secrets(Case):
    def test_never_in_the_log(self):
        password = "S3cret/Pass 42&ñ"
        register_secret(password)
        for text in (password, "http://p/player_api.php?username=u&password=S3cret%2FPass%2042%26%C3%B1&action=x",
                     "q=S3cret%2FPass+42%26%C3%B1", password.encode().hex()):
            clean = redact("before %s after" % text)
            self.assertNotIn("S3cret", clean)
            self.assertNotIn(password.encode().hex(), clean)
            self.assertTrue(clean.startswith("before") and clean.endswith("after"), clean)

    def test_unknown_ones_by_where_they_are(self):
        clean = redact("GET http://h:80/movie/someone/other-key/123.mkv, /series/a/b/9.mp4, "
                       "http://h/get.php?username=x&password=zz&type=m3u and /?t=" + "ab" * 32)
        self.assertEqual(clean, "GET http://h:80/movie/***/***/123.mkv, /series/***/***/9.mp4, "
                                "http://h/get.php?username=***&password=***&type=m3u and /?t=***")
