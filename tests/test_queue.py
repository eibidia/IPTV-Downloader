"""The queue: what can be done with a title at each moment, and how long is left."""
import json
import os
import threading
import time
from unittest import mock

from iptv_downloader import converting, downloads
from iptv_downloader.app import Rate
from iptv_downloader.common import AppError, FetchError, LoginError, msg
from iptv_downloader.net import Outcome

from .helpers import AppCase, FakeSource, episode, movie
from .test_media import stream
from .test_media import video as picture


class Queue(AppCase):
    def states(self):
        return [(it["id"], it["state"]) for it in self.app.items]

    def begin(self, it):
        """As the download thread does when it picks a title."""
        a = self.app
        it["state"] = "downloading"
        a.dl_item, a.dl_abort = it, None
        a.dl_stop.clear()

    def raw(self, it, content=b"video"):
        with open(self.app.raw_path(it), "wb") as f:
            f.write(content)
        it.update(state="queued", raw_ready=True)


class Actions(Queue):
    def act(self, it, action):
        self.app.item_action(it["key"], action)

    def test_the_same_title_only_once(self):
        self.assertEqual(self.app.enqueue([movie(1), movie(2), movie(1)])[:2], (2, 1))
        self.assertEqual(self.app.enqueue([movie(2)])[:2], (0, 1))
        self.assertEqual(self.states(), [(1, "queued"), (2, "queued")])

    def test_again_only_if_the_file_is_gone(self):
        it = self.add(1, state="done", path=self.file("dest/Movies/Film 1.mp4"))
        self.assertEqual(self.app.enqueue([movie(1)])[0], 0)
        os.remove(it["path"])
        self.assertEqual(self.app.enqueue([movie(1)])[0], 1)
        self.assertEqual(self.states(), [(1, "queued")])

    def test_signed_out(self):
        self.app.source = None
        self.refused(401, "err.signed_out", self.app.enqueue, [movie(1)])

    def test_pause_and_go_on(self):
        it = self.add(1)
        self.act(it, "pause")
        self.assertEqual(it["state"], "paused")
        self.refused(409, "err.not_now", self.act, it, "pause")
        self.act(it, "resume")
        self.assertEqual(it["state"], "queued")
        it.update(state="error", error=msg("download.gone"))
        self.act(it, "retry")
        self.assertEqual((it["state"], it["error"]), ("queued", None))

    def test_what_makes_no_sense(self):
        done, busy = self.add(1, state="done", path="/nowhere.mp4"), self.add(2, state="converting")
        for it, action, key in ((done, "pause", "err.not_now"), (done, "cancel", "err.not_now"), (done, "reveal", "err.no_file"),
                                (busy, "pause", "err.converting"), (busy, "remove", "err.not_now")):
            self.refused(409, key, self.act, it, action)
        self.refused(404, "err.request", self.act, done, "explode")
        self.refused(404, "err.no_item", self.app.item_action, "movie-9-abcdef", "pause")

    def test_pausing_what_is_coming_down(self):
        it = self.add(1)
        self.begin(it)
        self.act(it, "pause")
        self.assertTrue(self.app.dl_stop.is_set())
        self.app._download_stopped(it)
        self.assertEqual(it["state"], "paused")

    def test_pausing_and_resuming_while_the_line_is_being_looked_at(self):
        it = self.add(1)
        self.begin(it)
        it["state"] = "queued"                      # it is not downloading yet
        self.act(it, "pause")
        self.act(it, "resume")
        self.app._download_stopped(it)
        self.assertEqual(it["state"], "queued")

    def test_pausing_everything(self):
        a, b = self.add(1), self.add(2, state="waiting_line")
        self.begin(a)
        self.app.pause_all(True)
        self.app._download_stopped(a)
        self.assertEqual([a["state"], b["state"]], ["queued", "queued"])
        self.assertTrue(self.open_app().paused_all)

    def test_one_that_is_downloaded_and_waits_to_be_converted(self):
        it = self.add(1)
        self.raw(it)
        self.act(it, "pause")
        self.act(it, "resume")
        self.assertEqual((it["raw_ready"], it["message"]["id"]), (True, "download.to_convert"))
        self.act(it, "pause")
        os.remove(self.app.raw_path(it))
        self.act(it, "resume")
        self.assertEqual((it["raw_ready"], it["message"]), (False, None))
        self.raw(it)
        self.act(it, "cancel")
        self.assertFalse(os.path.exists(self.app.raw_path(it)))
        self.assertEqual(self.states(), [])

    def test_when_the_last_byte_arrives(self):
        for ident, before, after in ((1, "downloading", ("queued", True)), (2, "paused", ("paused", True))):
            it = self.add(ident)
            self.file("data/staging/" + os.path.basename(self.app.part_path(it)))
            it["state"] = before
            self.app._downloaded(it, self.app.part_path(it), Outcome("complete", done=1, total=1))
            self.assertEqual((it["state"], it["raw_ready"]), after)
        gone = self.add(3)
        part = self.file("data/staging/" + os.path.basename(self.app.part_path(gone)))
        self.act(gone, "cancel")
        self.app._downloaded(gone, part, Outcome("complete", done=1, total=1))
        self.assertFalse(os.path.exists(part))

    def test_removing_from_the_list_leaves_the_video(self):
        it = self.add(1, state="done", path=self.file("dest/Movies/Film 1.mp4"))
        self.act(it, "remove")
        self.assertEqual(self.states(), [])
        self.assertTrue(os.path.exists(it["path"]))

    def test_removing_a_paused_one_cleans_up(self):
        it = self.add(1, state="paused")
        part = self.file("data/staging/" + os.path.basename(self.app.part_path(it)))
        self.act(it, "remove")
        self.assertFalse(os.path.exists(part))


class Downloading(Queue):
    """run_download with a provider and a network that say what each test wants."""

    def run_with(self, it, *outcomes, line="free"):
        answers = list(outcomes)
        self.app.retry_scale = 0
        self.begin(it)
        it["state"] = "queued"
        with mock.patch.object(self.app, "check_line", lambda source: line), \
                mock.patch.object(FakeSource, "stream_url", lambda *a: "http://x", create=True), \
                mock.patch.object(self.app.client, "download", lambda *a, **k: answers.pop(0)):
            self.app.run_download(it)
        self.assertEqual(answers, [])
        return it["state"], (it["error"] or it["message"] or {}).get("id")

    def test_the_line_is_taken(self):
        it = self.add(1)
        self.assertEqual(self.run_with(it, line="busy"), ("waiting_line", "download.line_busy"))
        self.assertGreater(it["next_check_at"], time.time())
        self.assertIs(self.app._next_download(), it)

    def test_the_account_stops_working(self):
        self.assertEqual(self.run_with(self.add(1), line=LoginError(401, "login.credentials")), ("error", "download.unauthorized"))
        self.assertEqual(self.run_with(self.add(2), line=LoginError(403, "login.expired", status="Expired")),
                         ("error", "login.expired"))

    def test_it_insists_before_giving_up(self):
        retry = Outcome("retry", "connection lost")
        tries = len(downloads.RETRY_WAITS)
        self.assertEqual(self.run_with(self.add(1), *[retry] * (tries + 1)), ("error", "download.no_connection"))
        some = Outcome("retry", "connection lost", done=5, progressed=True)         # it moves on: the count starts again
        gone = Outcome("error", "404", message=msg("download.gone"))
        self.assertEqual(self.run_with(self.add(2), *[retry] * tries, some, *[retry] * (tries - 1), gone), ("error", "download.gone"))

    def test_a_panel_that_says_free_and_then_busy(self):
        busy = Outcome("busy", "HTTP 403", status=403)
        a, b = self.add(1), self.add(2)
        self.assertEqual([self.run_with(a, busy)[0] for _ in range(3)], ["waiting_line", "waiting_line", "error"])
        self.assertEqual((a["error"]["id"], a["error"]["args"]), ("download.rejected", {"status": 403}))
        self.assertEqual(self.run_with(b, busy)[0], "waiting_line")         # another one too: the panel is what is wrong
        self.assertEqual([(it["id"], it["state"]) for it in self.app.items], [(1, "queued"), (2, "waiting_line")])
        self.assertEqual([self.run_with(b, busy)[0] for _ in range(4)], ["waiting_line"] * 4)
        self.app._download_progress(b, 1000, 5000)                          # bytes at last: everybody is trusted again
        self.assertEqual([self.run_with(b, busy)[0] for _ in range(3)], ["waiting_line", "waiting_line", "error"])


class Converting(Queue):
    def test_cancelling_and_asking_again_just_as_it_ends(self):
        info = {"streams": [picture(), stream(1, "audio", "aac")], "format": {"duration": "20"}}
        old = self.add(1)
        self.raw(old)
        old.update(state="converting", run_id="first")
        self.app.conv_item, self.app.conv_abort = old, None

        def meanwhile(*args):
            self.app.item_action(old["key"], "cancel")
            self.app.enqueue([movie(1)])
            return 1, "killed"

        self.app.tools.ffmpeg = self.app.tools.ffprobe = "x"
        with mock.patch.object(self.app, "_run_ffmpeg", meanwhile), mock.patch.object(self.app.tools, "look", lambda: True), \
                mock.patch.object(self.app.tools, "learn", lambda: None), \
                mock.patch.object(converting.media, "probe", lambda *a: info):
            self.app.run_convert(old, "first")
        new = self.app.index[old["key"]]
        self.assertIsNot(new, old)
        self.assertEqual((new["state"], new["error"]), ("queued", None))
        self.assertFalse(os.path.exists(self.app.raw_path(old)))
        self.assertNotIn("WARN Converting", self.log())

    def test_without_what_it_needs(self):
        def why(it):
            it.update(state="converting", run_id="r")
            self.app.run_convert(it, "r")
            return it["state"], it["error"]["id"]
        it = self.add(1)
        self.assertEqual(why(it), ("error", "convert.no_raw"))
        self.raw(it)
        with mock.patch.object(self.app.tools, "look", lambda: False):
            self.assertEqual(why(it), ("error", "convert.no_ffmpeg"))
        self.app.config["dest_dir"] = self.path("unplugged drive")
        self.assertEqual(why(it), ("error", "convert.no_folder"))
        self.assertTrue(it["raw_ready"])                # what is downloaded stays: trying again does not fetch it twice

    def test_to_another_disk_it_is_never_half_there(self):
        source, final = self.file("a.mp4", b"video"), self.path("other", "Film.mp4")
        real = os.replace

        def replace(a, b):
            if a == source:
                raise OSError(converting.errno.EXDEV, "Cross-device link")
            return real(a, b)
        with mock.patch.object(converting.os, "replace", replace):
            converting.move_into_place(source, final)
        self.assertEqual((os.listdir(self.path("other")), os.path.exists(source)), (["Film.mp4"], False))


class Times(Queue):
    def setUp(self):
        super().setUp()
        self.app.queue_rate.add(10e6, 60)

    def plan(self):
        plan = self.app.timeline()
        times = [tuple(plan[it["key"]][k] for k in ("starts_s", "ready_s", "ahead")) for it in self.app.items if it["key"] in plan]
        left = self.app.time_left(plan)
        return times, (left["secs"], left["pending"], left["unknown"])

    def test_one_after_another(self):
        self.add(1, state="downloading", eta_s=300, bytes_done=2e9, bytes_total=5e9)
        self.add(2, size_est=3e9)
        self.add(3, size_est=6e9, bytes_done=1e9)
        self.assertEqual(self.plan(), ([(0, 320, 0), (300, 612, 1), (600, 1124, 2)], (1124, 3, 0)))

    def test_behind_an_unknown_size_nothing_is_known(self):
        self.add(1, state="downloading", eta_s=60, bytes_total=1e9)
        self.add(2)
        self.add(3, size_est=1e9)
        self.assertEqual(self.plan(), ([(0, 64, 0), (60, None, 1), (None, None, 2)], (64, 3, 2)))

    def test_no_time_without_a_line(self):
        self.add(1, size_est=1e9)
        self.app.config["paused_all"] = True
        self.assertEqual(self.plan()[0], [(None, None, 0)])
        self.app.config["paused_all"] = False
        self.add(2, state="waiting_line", size_est=1e9)
        self.assertEqual(self.plan()[0], [(None, None, 1), (None, None, 0)])
        self.app.items[1]["state"] = "queued"
        self.app.queue_rate = Rate(600)                         # nothing has come down yet
        self.assertEqual(self.plan()[0], [(0, None, 0), (None, None, 1)])

    def test_who_is_not_waiting(self):
        for n, state in enumerate(("paused", "error", "done"), 1):
            self.add(n, state=state, size_est=1e9)
        self.assertEqual(self.plan(), ([], (None, 0, 0)))
        other = self.add(4, size_est=1e9)
        other["key"] = "movie-4-ffffff"                         # of another account
        self.assertEqual(self.plan()[1], (None, 0, 0))

    def test_converting_goes_one_by_one(self):
        self.add(1, state="converting", progress=0.5, bytes_done=5e9)
        self.raw(self.add(2, bytes_done=5e9))
        self.app.items[1]["bytes_done"] = 5e9
        self.app.conv_began = 1000.0
        with mock.patch.object(downloads.time, "time", lambda: 1010.0):
            self.assertEqual(self.plan()[0], [(0, 10, 0), (10, 30, 0)])

    def test_guessing_from_similar_titles(self):
        for n, size in enumerate((4e9, 6e9, 20e9), 1):
            self.add(n, state="done", bytes_total=size, secs=6000)
        guess = self.app._size_of
        self.assertEqual(guess(self.add(4)), (6e9, True))
        self.assertEqual(guess(self.add(5, secs=3000)), (3e9, True))
        self.assertEqual(guess(self.add(6, size_est=7)), (7, False))
        self.app.enqueue([episode(1), episode(2, number=2), episode(3, series_id=8)])
        one, two, other = [self.app.index[self.key(n, "episode")] for n in (1, 2, 3)]
        one["bytes_total"] = 8e8
        self.assertEqual((guess(two), guess(other)), ((8e8, True), (None, True)))

    def test_speed(self):
        it = self.add(1, state="downloading")
        self.app.queue_rate = Rate(600)
        with mock.patch.object(downloads.time, "time") as clock:
            for step in range(41):
                clock.return_value = 1000.0 + step
                self.app._download_progress(it, int(5e6 * step), int(1e9))
        self.assertEqual((it["speed_bps"], it["progress"]), (5000000, 0.2))
        self.assertAlmostEqual(it["eta_s"], 160, delta=1)
        self.assertAlmostEqual(self.app.queue_rate.value(), 5e6, delta=1)
        rate = Rate(30)
        self.assertIsNone(rate.value())
        rate.add(100, 1)
        self.assertAlmostEqual(rate.value(), 100)
        rate.add(200, 300)
        self.assertAlmostEqual(rate.value(), 200, 0)

    def test_sizes_are_asked_for_once(self):
        asked = []

        class Panel(FakeSource):
            def movie_info(self, ident):
                asked.append(ident)
                if ident == 1:
                    raise FetchError("no answer")
                return {"secs": 6000, "size_est": 3000}

        self.app.source = Panel()
        self.add(1), self.add(2), self.add(3, state="done")
        thread = threading.Thread(target=self.app.size_loop, daemon=True)
        self.app.size_wake.set()
        thread.start()
        self.wait(lambda: self.app.items[1].get("size_est") == 3000)
        self.app.size_wake.set()
        time.sleep(0.5)
        self.app.stopping.set()
        self.app.size_wake.set()
        thread.join(5)
        self.assertEqual((asked, thread.is_alive()), ([1, 2], False))


class Keeping(Queue):
    def test_opening_it_again(self):
        for n, state in enumerate(("downloading", "waiting_line", "converting", "paused", "error", "done"), 1):
            self.add(n, state=state, bytes_done=30, bytes_total=100, path=self.file("dest/%d.mp4" % n) if state == "done" else None)
        self.raw(self.app.items[2])
        self.app.items[2]["state"] = "converting"
        self.file("data/staging/" + os.path.basename(self.app.part_path(self.app.items[0])))
        self.file("data/staging/leftover.tmp.mp4")
        self.app.save_queue()
        again = self.open_app()
        self.assertEqual([(it["state"], it["raw_ready"], it["progress"]) for it in again.items], [
            ("queued", False, 0.3), ("queued", False, 0.3), ("queued", True, 0.3), ("paused", False, 0.3), ("error", False, None),
            ("done", False, None)])
        self.assertEqual(sorted(os.listdir(again.staging)), sorted(
            os.path.basename(p) for p in (again.part_path(again.items[0]), again.raw_path(again.items[2]))))

    def test_files_somebody_has_been_editing(self):
        self.add(1)
        self.app.save_queue()
        path = self.path("data", "queue.json")
        with open(path, encoding="utf-8") as f:
            stored = json.load(f)
        good = stored["items"][0]
        stored["items"] = [good, good, "text", {}, None, dict(good, key="movie-2-abcdef", state="flying")]
        with open(path, "w", encoding="utf-8") as f:
            json.dump(stored, f)
        self.assertEqual([it["state"] for it in self.open_app().items], ["queued", "queued"])
        for name in ("queue.json", "config.json", "state.json"):
            for text in ("", "[]", "null", "{"):
                with open(self.path("data", name), "w") as f:
                    f.write(text)
                self.open_app()

    def test_the_list_of_finished_ones_has_an_end(self):
        with mock.patch.object(downloads, "MAX_DONE", 3):
            for n in range(1, 7):
                self.add(n, state="done", finished_at=n, path="/x")
            self.app.items[0]["opt"] = {"state": "queued"}
            self.app._prune_done()
        self.assertEqual([it["id"] for it in self.app.items], [1, 4, 5, 6])

    def test_nobody_else_can_read_it(self):
        self.add(1)
        if os.name != "nt":
            self.assertEqual(os.stat(self.path("data", "queue.json")).st_mode & 0o777, 0o600)
        self.assertEqual([n for n in os.listdir(self.path("data")) if "tmp" in n], [])


class Leaving(Queue):
    def test_when_it_closes_by_itself(self):
        a = self.app
        a.last_api = time.time() - a.idle_min * 60 + 30
        self.assertFalse(a.should_exit())
        a.last_api -= 60
        self.assertTrue(a.should_exit())
        it = self.add(1)
        self.assertFalse(a.should_exit())
        a.config["paused_all"] = True
        self.assertTrue(a.should_exit())
        self.raw(it)
        self.assertFalse(a.should_exit())               # converting does not need the line
        it.update(state="done", raw_ready=False, opt={"state": "queued"})
        self.assertFalse(a.should_exit())
        a.idle_min = 0
        it["opt"] = None
        self.assertFalse(a.should_exit())

    def test_notices(self):
        for n in range(25):
            self.app.notice(msg("notice.ready", item=n))
        seen = self.app.status_payload()["notices"]
        self.assertEqual((len(seen), seen[-1]["id"]), (20, 25))
        self.assertEqual([n["id"] for n in self.app.status_payload(23)["notices"]], [24, 25])

    def test_a_message_with_its_own_status(self):
        self.assertEqual(AppError(403, "login.expired", status="Banned").message["args"], {"status": "Banned"})
