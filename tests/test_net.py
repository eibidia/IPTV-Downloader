"""Downloads against a server that behaves as badly as the real ones."""
import gzip
import io
import os
import ssl
import threading
import time
from unittest import mock

from iptv_downloader import net
from iptv_downloader.common import FetchError
from iptv_downloader.demo import Catalogue, Provider

from .helpers import Case, noise

DATA = noise(3 * 1024 * 1024 + 123)


class Downloading(Case):
    def setUp(self):
        super().setUp()
        catalogue = Catalogue()
        catalogue.add_movie(1, "Film", video=self.file("film.mkv", DATA))
        catalogue.add_movie(2, "Short", video=self.file("short.mkv", DATA[:5000]))
        catalogue.add_movie(3, "Text", video=self.file("text.mkv", b"Stream not found"))
        self.provider = Provider(catalogue)
        self.addCleanup(self.provider.close)
        self.part = self.path("film.part")

    def download(self, ident=1, **more):
        return net.Client().download("%s/movie/demo/demo/%d.mkv" % (self.provider.url, ident), self.part,
                                     connect_timeout=5, read_timeout=5, **more)

    def got(self):
        with open(self.part, "rb") as f:
            return f.read()

    def ranges(self):
        return [asked for path, asked in self.provider.requests if path.startswith("movie/")]

    def test_goes_on_where_it_was_cut(self):
        self.provider.cut_after = [1500000]
        first = self.download()
        self.assertEqual((first.kind, first.total, first.progressed), ("retry", len(DATA), True), first)
        self.assertEqual(self.got(), DATA[:1500000])
        self.assertEqual(self.download(known_total=first.total).kind, "complete")
        self.assertEqual(self.got(), DATA)
        self.assertEqual(self.ranges(), [None, "bytes=1500000-"])       # it survives the redirect

    def test_a_server_that_cannot_go_on_starts_again(self):
        self.file("film.part", b"rubbish" * 1000)
        self.provider.ignore_range = 1
        self.assertEqual(self.download().kind, "complete")
        self.assertEqual(self.got(), DATA)

    def test_it_was_already_whole(self):
        self.file("film.part", DATA)
        self.assertEqual(self.download(known_total=len(DATA)).kind, "complete")
        self.file("film.part", DATA + b"too much")
        self.assertEqual(self.download().kind, "complete")
        self.assertEqual(self.got(), DATA)

    def test_a_server_that_does_not_say_how_much(self):
        self.provider.unknown_size = True
        done = self.download()
        self.assertEqual((done.kind, done.total), ("complete", len(DATA)))
        self.assertEqual(self.got(), DATA)

    def test_what_each_status_means(self):
        for status, kind, message in ((509, "busy", None), (458, "busy", None), (429, "busy", None), (403, "busy", None),
                                      (401, "error", "download.unauthorized"), (404, "error", "download.gone"),
                                      (400, "error", "download.http"), (503, "retry", None)):
            self.provider.next_statuses = [status]
            r = self.download()
            self.assertEqual((r.kind, r.message and r.message["id"]), (kind, message), status)

    def test_a_page_instead_of_the_video(self):
        self.provider.page_instead = 1
        r = self.download()
        self.assertEqual((r.kind, r.message["id"]), ("error", "download.page"))
        r = self.download(3)                                            # text that says it is a video
        self.assertEqual((r.kind, r.message["id"]), ("error", "download.page"))
        self.assertEqual(self.download(2).kind, "complete")             # short, but a video
        self.assertEqual(self.got(), DATA[:5000])

    def test_a_busy_line_that_answers_with_a_200(self):
        self.provider.active_elsewhere, self.provider.line_full = 1, 200
        self.assertEqual(self.download().kind, "busy")
        self.assertFalse(net._says_busy(b"<style>a{max-width:3px} .connection{}</style>"))

    def test_stopping_is_immediate(self):
        self.provider.bytes_per_s = 1000000
        stop, holder = threading.Event(), net.Holder()

        def cut():
            stop.set()
            holder.abort()

        threading.Timer(0.4, cut).start()
        began = time.time()
        self.assertEqual(self.download(stop=stop, holder=holder).kind, "aborted")
        self.assertLess(time.time() - began, 1.5)
        self.assertTrue(0 < os.path.getsize(self.part) < len(DATA))

    def test_nobody_answers(self):
        self.provider.close()
        self.assertEqual(self.download().kind, "retry")

    def test_a_certificate_that_is_not_valid(self):
        with mock.patch.object(net.http.client.HTTPSConnection, "connect", side_effect=ssl.SSLCertVerificationError("bad")):
            r = net.Client().download("https://p.example/movie/u/p/1.mkv", self.part)
        self.assertEqual((r.kind, r.message["id"]), ("error", "err.certificate"))
        self.assertEqual(net.tls_context(True).verify_mode, ssl.CERT_NONE)
        self.assertEqual(net.tls_context().verify_mode, ssl.CERT_REQUIRED)


class Answers(Case):
    def test_answers_without_end(self):
        self.assertEqual(net._read_limited(io.BytesIO(b"x" * 100), 100), b"x" * 100)
        with self.assertRaises(FetchError) as caught:
            net._read_limited(io.BytesIO(b"x" * 101), 100)
        self.assertEqual(caught.exception.message["id"], "err.too_big")
        bomb = gzip.compress(b"0" * 5000000)
        self.assertLess(len(bomb), 10000)
        self.assertEqual(len(net._gunzip_limited(bomb, 5000000)), 5000000)
        with self.assertRaises(FetchError):
            net._gunzip_limited(bomb, 4999999)

    def test_lists_and_playlists(self):
        provider = Provider()
        self.addCleanup(provider.close)
        client = net.Client()
        api = provider.url + "/player_api.php?username=demo&password=demo"
        self.assertEqual(client.get_json(api)["user_info"]["status"], "Active")
        self.assertEqual(list(client.lines(provider.url + "/get.php?username=demo&password=demo"))[0], "#EXTM3U")
        with self.assertRaises(FetchError):
            list(client.lines(provider.url + "/get.php?username=demo&password=demo", limit=10))
        with self.assertRaises(FetchError) as caught:
            client.get_json(provider.url + "/nothing")
        self.assertEqual(caught.exception.status, 404)
        with self.assertRaises(FetchError) as caught:
            client.get_json(provider.url + "/posters/sintel.svg")
        self.assertEqual(caught.exception.status, 200)                  # it answers, but it is not JSON
