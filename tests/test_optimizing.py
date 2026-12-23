"""Measuring, optimizing and changing the files over, with stand-ins for ffmpeg and the trash.

What matters most here is the original: it can never be lost, wherever the app is cut.
"""
import json
import os
import shutil
import sys
import threading
import time
import types
from unittest import mock

from iptv_downloader import media, names, optimize, optimizing, platforms
from iptv_downloader.common import msg
from iptv_downloader.devices import signature

from . import stand_in
from .helpers import AppCase
from .test_media import stream
from .test_media import video as picture

SIZE = 200000                       # what the original weighs; the optimized one, 50000
GB = 10 ** 9


class OptimizeCase(AppCase):
    def setUp(self):
        self.trashed = []
        super().setUp()
        self.app.save_device({"model": "iphone-17-pro"})

    def open_app(self):
        if not os.path.exists(self.path("tools")):
            self._bring_stand_ins()
        app = super().open_app()
        app.tools.encoders = {"libx264", "libx265", "aac", "hevc_videotoolbox", "h264_videotoolbox"}
        app.trash = ["stand-in"]
        return app

    def _bring_stand_ins(self):
        os.makedirs(self.path("tools"))
        os.makedirs(self.path("trash"))
        tools = [shutil.copy(stand_in.__file__, self.path("tools", name)) for name in ("ffmpeg.py", "ffprobe.py")]
        for tool in tools:
            os.chmod(tool, 0o755)
        self.plan()
        start = platforms.start
        for patch in (
                mock.patch.dict(os.environ, IPTVD_FFMPEG=tools[0], IPTVD_FFPROBE=tools[1], IPTVD_TEST_PLAN=self.path("plan")),
                mock.patch.object(platforms, "start", lambda argv, low=False: start([sys.executable, "-S"] + argv)),
                mock.patch.object(platforms, "to_trash", self.to_trash),
                mock.patch.object(optimize, "SAMPLES", 4)):         # with 48, each test would start 50 processes
            patch.start()
            self.addCleanup(patch.stop)

    def plan(self, **changes):
        """What the stand-ins will do. The samples are bytes per frame at each level."""
        with open(self.path("plan"), "w") as f:
            json.dump(dict({"size": 50000, "samples": [6, 3, 2]}, **changes), f)

    def calls(self):
        try:
            with open(self.path("plan.calls")) as f:
                return [json.loads(line) for line in f]
        except OSError:
            return []

    def encodings(self):
        return [c for c in self.calls() if c[-1].endswith(".opt.mp4")]

    def to_trash(self, path):
        shutil.move(path, self.path("trash", os.path.basename(path)))
        self.trashed.append(path)
        return True

    def finished(self, ident, **fields):
        """A title that is already in the folder."""
        it = self.add(ident)
        path = names.movie_path(self.dest, it["name"], it["year"])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        sound = {"channels": 2, "bit_rate": "100"}          # so light that it is copied: it does not count here
        stand_in.write(path, SIZE, {
            "streams": [picture(height=800, width=1920, nb_frames=str(stand_in.FRAMES), avg_frame_rate="24000/1001"),
                        stream(1, "audio", "aac", "eng", **sound), stream(2, "audio", "aac", "spa", **sound)],
            "format": {"duration": "600"}})
        it.update(state="done", path=path, finished_at=1000 + ident, bytes_total=SIZE, **fields)
        self.app.save_queue()
        return it

    def measured(self, it, share=0.3, offer="offer", why=None, **fields):
        """As if it had been measured already: the result would weigh that share of the original."""
        size = os.path.getsize(it["path"])
        estimates = None if share is None else {
            level: {"all": int(size * share), "one": int(size * share * 0.8), "secs": 60} for level in optimize.LEVELS}
        it["opt"] = dict(optimizing.NEW, src_size=size, measures={signature(self.app.device()): {
            "offer": offer, "estimates": estimates, "why": why, "audio_lang": self.app.audio_lang}}, **fields)
        return it["opt"]

    def state(self, it):
        return (it.get("opt") or {}).get("state")

    def offer(self, it):
        return self.app.offer(it)

    def staging(self):
        return sorted(os.listdir(self.app.staging))

    def start(self):
        self.app.threads = [threading.Thread(target=self.app.optimize_loop, daemon=True)]
        self.app.threads[0].start()

    def notice(self, key):
        """It arrives a moment after the change of state."""
        return self.wait(lambda: next((n for n in self.app.notices if n["message"]["id"] == key), None))


class Requests(OptimizeCase):
    def ask(self, *items, **more):
        return self.app.request_optimize([it["key"] for it in items], **more)

    def test_only_what_is_in_the_folder(self):
        waiting, done, gone = self.add(1), self.finished(2), self.finished(3)
        self.refused(409, "err.not_now", self.ask, waiting)
        self.refused(404, "err.no_item", self.app.request_optimize, ["movie-9-abcdef"])
        os.remove(gone["path"])
        self.refused(409, "err.no_file", self.ask, gone)
        self.assertEqual(self.ask(waiting, done, gone), {"queued": 1, "skipped": 2})
        self.refused(409, "err.not_now", self.ask, done)
        done["opt"].update(state="done")
        self.refused(409, "opt.already", self.ask, done)

    def test_without_the_tools(self):
        it = self.finished(1)
        self.app.tools.encoders = {"libx264"}
        self.app.save_device({"name": "Newer", "width": 1920, "height": 1080, "use": True})
        self.app.tools.encoders = set()
        self.refused(409, "opt.no_encoder", self.ask, it)
        self.app.tools.ffmpeg = None
        self.refused(409, "convert.no_ffmpeg", self.ask, it)

    def test_requests_that_make_no_sense(self):
        it = self.finished(1)
        for more in ({"level": "ultra"}, {"audio": "none"}, {"original": "burn"}):
            self.refused(400, "err.request", self.ask, it, **more)
        for keys in (None, [], [1], "movie-1", [it["key"]] * 501):
            self.refused(400, "err.request", self.app.request_optimize, keys)
        self.refused(404, "device.unknown", self.ask, it, device="nokia")
        self.app.remove_device("iphone-17-pro")
        self.refused(409, "device.none", self.ask, it)

    def test_what_would_save_nothing(self):
        heavy, light, odd = self.finished(1), self.finished(2), self.finished(3)
        self.measured(heavy, 0.98), self.measured(light, 0.3)
        self.measured(odd, None, "unsupported", why=msg("opt.dolby_vision"))
        self.refused(409, "opt.no_saving", self.ask, heavy)
        self.refused(409, "opt.dolby_vision", self.ask, odd)
        self.assertEqual(self.ask(heavy, light, odd), {"queued": 1, "skipped": 2})

    def test_the_choice_is_remembered(self):
        a, b = self.finished(1), self.finished(2)
        self.ask(a, level="small", audio="one", original="keep")
        self.ask(b)
        self.assertEqual([b["opt"][k] for k in ("level", "audio", "original")], ["small", "one", "keep"])
        self.assertEqual(self.open_app().opt_defaults(), {"level": "small", "audio": "one", "original": "keep"})

    def test_without_a_trash_originals_stay(self):
        self.app.trash = None
        it = self.finished(1)
        self.ask(it, original="trash")
        self.assertEqual(it["opt"]["original"], "keep")

    def test_in_the_order_they_were_asked_for(self):
        a, b, c = [self.finished(n) for n in (1, 2, 3)]
        for it in (a, b, c):
            self.measured(it)
        self.ask(c, a)
        self.ask(b)
        plan = self.app.timeline()
        self.assertEqual([(plan[it["key"]]["starts_s"], plan[it["key"]]["ahead"]) for it in (c, a, b)], [(0, 0), (60, 1), (120, 2)])

    def test_cancelling_and_leaving_it_as_it_is(self):
        it = self.finished(1)
        self.measured(it)
        self.ask(it)
        self.app.item_action(it["key"], "opt-cancel")
        self.assertEqual(self.offer(it), "offer")
        self.app.item_action(it["key"], "opt-keep")
        self.assertEqual((self.state(it), self.offer(it)), ("kept", None))
        self.refused(409, "err.not_now", self.app.item_action, it["key"], "opt-cancel")
        self.assertEqual(self.ask(it)["queued"], 1)                 # nobody is held to a no

    def test_removing_one_that_waits_or_is_under_way(self):
        a, b = self.finished(1), self.finished(2)
        self.ask(a, b)
        b["opt"]["state"] = "running"
        self.refused(409, "err.optimizing", self.app.item_action, b["key"], "remove")
        self.app.item_action(a["key"], "remove")
        self.assertEqual([it["id"] for it in self.app.items], [2])

    def test_what_the_page_gets(self):
        it = self.finished(1)
        opt = self.measured(it, info={"minutes": 10, "video": {}, "audios": [{"lang": "en"}, {"lang": "es"}]})
        seen = self.app.downloads_payload()["items"][0]
        measure = seen["opt"]["measures"][signature(self.app.device())]
        self.assertEqual((measure["offer"], measure["estimates"]["balanced"]["one"]), ("offer", int(SIZE * 0.24)))
        self.assertEqual((seen["file_exists"], seen["file_size"], seen["opt"]["again"]), (True, SIZE, False))
        self.app.config["audio_lang"] = "es"
        seen = self.app.downloads_payload()["items"][0]["opt"]
        measure = seen["measures"][signature(self.app.device())]
        self.assertIsNone(measure["estimates"]["balanced"]["one"])          # it was worked out for another language
        self.assertEqual([(a["lang"], a["wanted"]) for a in seen["info"]["audios"]], [("es", True), ("en", False)])
        self.assertEqual(self.app.status_payload()["opt"], {"queued": 0, "offers": 1})
        opt.update(state="queued", device=self.app.device(), level="balanced")
        self.assertEqual(self.app.status_payload()["opt"], {"queued": 1, "offers": 0})

    def test_opening_it_again(self):
        after = {None: None, "queued": "queued", "running": "queued", "done": "done", "kept": "kept", "error": "error"}
        for n, state in enumerate(after, 1):
            self.measured(self.finished(n), state=state, progress=0.4, run_id="x", device=self.app.device())
        self.file("data/staging/%s.opt.mp4" % self.key(3))
        for n in (7, 8, 9):
            self.finished(n)
        with open(self.path("data", "queue.json"), encoding="utf-8") as f:
            stored = json.load(f)
        for it, opt in zip(stored["items"][-3:], ("text", {"state": "queued"}, {"state": "kept", "from_the_future": 1})):
            it["opt"] = opt
        with open(self.path("data", "queue.json"), "w", encoding="utf-8") as f:
            json.dump(stored, f)
        again = self.open_app()
        self.assertEqual([self.state(it) for it in again.items], list(after.values()) + [None, None, "kept"])
        self.assertTrue(all(it["opt"]["run_id"] is it["opt"]["progress"] is None for it in again.items if it["opt"]))
        self.assertEqual(self.staging(), [])                                # what was halfway starts again


class ChangingOver(OptimizeCase):
    """The original goes to the trash and the optimized one takes its place, wherever it is interrupted."""

    def ready(self, mode="trash"):
        """Everything is done but moving the files."""
        it = self.finished(1)
        self.original = it["path"]
        with open(self.app.opt_path(it), "wb") as f:
            f.write(b"2" * 50000)
        self.measured(it, state="running", original=mode, device=self.app.device())["swap"] = {
            "from": self.original, "mark": optimizing.file_mark(self.original), "mode": mode, "size_after": 50000,
            "name": "iPhone 17 Pro"}
        self.app.save_queue()
        return it

    def other_name(self):
        return self.original[:-4] + " - iPhone 17 Pro.mp4"

    def open_again(self):
        self.app = self.open_app()
        it = self.app.items[0]
        self.app._change_over(it)
        return it

    def assertDone(self, it, path, trashed):
        opt = it["opt"]
        self.assertEqual((opt["state"], it["path"], opt["swap"]), ("done", path, None))
        self.assertEqual((opt["size_before"], opt["size_after"], os.path.getsize(path)), (SIZE, 50000, 50000))
        self.assertEqual(self.staging(), [])
        in_trash = os.listdir(self.path("trash"))
        self.assertEqual(len(in_trash), trashed)
        if trashed:
            self.assertEqual(os.path.getsize(self.path("trash", in_trash[0])), SIZE)

    def test_the_original_goes_to_the_trash(self):
        it = self.ready()
        self.app._change_over(it)
        self.assertDone(it, self.original, 1)
        self.assertIsNone(it["original"])
        self.assertEqual(self.app.notices[-1]["message"]["args"]["after"], 50000)

    def test_keeping_both(self):
        it = self.ready("keep")
        self.app._change_over(it)
        self.assertDone(it, self.other_name(), 0)
        self.assertEqual((it["original"], os.path.getsize(self.original)), (self.original, SIZE))
        self.assertTrue(self.app.public_opt(it)["again"])                   # with the original there, another device can follow

    def test_closed_before_the_trash(self):
        self.ready()
        self.assertDone(self.open_again(), self.original, 1)

    def test_closed_after_the_trash(self):
        self.ready()
        self.to_trash(self.original)
        self.assertDone(self.open_again(), self.original, 1)

    def test_closed_after_moving_it(self):
        it = self.ready()
        self.to_trash(self.original)
        it["opt"]["swap"].update(final=self.original, note=None)
        self.app.save_queue()
        os.replace(self.app.opt_path(it), self.original)
        self.assertDone(self.open_again(), self.original, 1)                # the optimized one does not end up in the trash

    def test_closed_after_moving_it_with_both(self):
        it = self.ready("keep")
        it["opt"]["swap"].update(final=self.other_name(), note=None)
        self.app.save_queue()
        os.replace(self.app.opt_path(it), self.other_name())
        self.assertDone(self.open_again(), self.other_name(), 0)
        self.assertEqual(len(os.listdir(os.path.dirname(self.original))), 2)

    def test_the_original_is_not_the_same_any_more(self):
        it = self.ready()
        with open(self.original, "ab") as f:
            f.write(b"more")
        self.app._change_over(it)
        self.assertDone(it, self.other_name(), 0)
        self.assertEqual(os.path.getsize(self.original), SIZE + 4)
        self.assertEqual(it["opt"]["note"]["id"], "opt.original_changed")

    def test_the_trash_does_not_work(self):
        it = self.ready()
        with mock.patch.object(platforms, "to_trash", lambda path: False):
            self.app._change_over(it)
        self.assertDone(it, self.other_name(), 0)
        self.assertEqual((os.path.getsize(self.original), it["opt"]["note"]["id"]), (SIZE, "opt.no_trash"))

    def broken_replace(self):
        """Nothing can be put in the folder of the videos."""
        real = os.replace

        def replace(a, b):
            if b.startswith(self.dest):
                raise OSError(5, "Input/output error")
            return real(a, b)
        return mock.patch.object(optimizing.os, "replace", replace)

    def test_the_folder_does_not_take_it(self):
        it = self.ready("keep")
        with self.broken_replace():
            self.app._change_over(it)
        self.assertEqual((self.state(it), it["opt"]["error"]["id"]), ("error", "convert.cannot_write"))
        self.assertEqual((it["path"], os.path.getsize(self.original), self.staging()), (self.original, SIZE, []))

    def test_it_fails_with_the_original_already_in_the_trash(self):
        it = self.ready()
        with self.broken_replace():
            self.app._change_over(it)
        self.assertEqual((self.state(it), it["opt"]["error"]["id"]), ("error", "opt.in_trash_retry"))
        self.assertEqual(self.staging(), [os.path.basename(self.app.opt_path(it))])     # the only copy is not thrown away
        self.refused(409, "opt.finishing", self.app.item_action, it["key"], "opt-keep")
        self.app.request_optimize([it["key"]])
        it["opt"].update(state="running", run_id="r")
        self.app.run_optimize(it, "r", self.app.device())
        self.assertDone(it, self.original, 1)

    def test_from_another_disk_the_copy_comes_first(self):
        it, order = self.ready(), []
        folder, stat, copy = os.path.dirname(self.original), os.stat, shutil.copyfile

        def other_disk(path, *a, **k):
            st = stat(path, *a, **k)
            if path != folder:
                return st
            return types.SimpleNamespace(**dict({n: getattr(st, n) for n in dir(st) if n.startswith("st_")}, st_dev=st.st_dev + 1))

        def trash(path):
            order.append("trash")
            return self.to_trash(path)

        with mock.patch.object(optimizing.os, "stat", other_disk), mock.patch.object(platforms, "to_trash", trash), \
                mock.patch.object(optimizing.shutil, "copyfile", lambda a, b: (order.append("copy"), copy(a, b))):
            self.app._change_over(it)
        self.assertEqual(order, ["copy", "trash"])
        self.assertDone(it, self.original, 1)
        self.assertEqual(os.listdir(folder), [os.path.basename(self.original)])

    def test_it_cannot_be_cancelled_halfway(self):
        it = self.ready()
        self.refused(409, "opt.finishing", self.app.item_action, it["key"], "opt-cancel")


class Working(OptimizeCase):
    """The thread, from beginning to end."""

    def ask(self, it, **more):
        self.app.request_optimize([it["key"]], **more)

    def assertUntouched(self, it):
        self.assertEqual((os.path.getsize(it["path"]), self.trashed, self.staging()), (SIZE, [], []))

    def test_it_measures_offers_and_optimizes(self):
        it = self.finished(1)
        self.app.fresh.add(it["key"])
        self.start()
        self.wait(lambda: self.offer(it) == "offer")
        opt = it["opt"]
        self.assertEqual((opt["info"]["minutes"], len(opt["info"]["audios"]), opt["src_size"]), (10, 2, SIZE))
        notice = self.notice("notice.ready_offer")
        self.assertEqual((notice["message"]["args"]["before"], notice["action"]), (SIZE, {"type": "optimize", "key": it["key"]}))
        self.assertEqual(self.staging(), [])
        self.ask(it, level="small", audio="one")
        self.wait(lambda: self.state(it) == "done")
        self.assertEqual((os.path.getsize(it["path"]), len(self.trashed), self.staging()), (50000, 1, []))
        self.assertEqual(sum(a.startswith("-disposition:a") for a in self.encodings()[0]), 1)
        self.notice("notice.optimized")

    def test_only_new_ones_are_announced(self):
        it = self.finished(1)
        self.start()
        self.wait(lambda: self.offer(it) == "offer")
        time.sleep(0.2)
        self.assertEqual(self.app.notices, [])

    def test_small_savings_are_not_offered(self):
        self.plan(samples=[20, 20, 20])
        it = self.finished(1)
        self.app.fresh.add(it["key"])
        self.start()
        self.wait(lambda: self.offer(it) == "minor")
        self.assertIsNone(self.notice("notice.ready")["action"])

    def test_measuring_has_a_limit(self):
        self.plan(sample_takes=0.3)
        self.app.measure_max_s = 1.4
        it = self.finished(1)
        self.start()
        self.wait(lambda: self.offer(it) == "offer")
        measure = it["opt"]["measures"][signature(self.app.device())]
        self.assertTrue(measure["estimates"] is None or len([c for c in self.calls() if "framecrc" in c]) < 6)

    def test_what_cannot_be_measured_is_offered_without_figures(self):
        self.plan(no_samples=True)
        it = self.finished(1)
        self.start()
        self.wait(lambda: self.offer(it) == "offer")
        self.assertIsNone(it["opt"]["measures"][signature(self.app.device())]["estimates"])

    def test_the_newest_first(self):
        old, new, gone = self.finished(1), self.finished(2), self.finished(3)
        os.remove(gone["path"])
        self.assertIs(self.app._next_job()[0], new)
        self.measured(new)
        self.assertIs(self.app._next_job()[0], old)
        self.measured(old)
        self.assertIsNone(self.app._next_job())
        self.assertGreater(self.app.scan_at, time.time())           # it does not go through the list every second
        self.app.save_device({"model": "pixel-9", "use": True})
        self.assertIs(self.app._next_job()[0], new)                 # another device, other figures

    def test_a_request_goes_before_measuring(self):
        self.plan(sample_takes=0.5)
        a, b = self.finished(1), self.finished(2)
        self.start()
        self.wait(lambda: (b.get("opt") or {}).get("measuring") and self.calls())
        began = time.time()
        self.ask(a)
        self.wait(lambda: self.state(a) == "done")
        self.assertLess(time.time() - began, 3)                     # measuring to the end would take longer
        self.wait(lambda: self.offer(b) == "offer")                 # and then it goes back to it

    def test_what_somebody_is_looking_at_is_measured_first(self):
        self.plan(sample_takes=0.4)
        a, b = self.finished(1), self.finished(2)
        self.start()
        self.wait(lambda: (b.get("opt") or {}).get("measuring"))
        pixel = self.app.save_device({"model": "pixel-9"})
        self.app.request_measure(a["key"], pixel)
        self.wait(lambda: signature(self.app.device(pixel)) in (a.get("opt") or {}).get("measures", {}))
        self.assertIsNone(self.offer(b))
        self.refused(404, "err.no_item", self.app.request_measure, "movie-9-abcdef")

    def test_cancelling_while_it_runs(self):
        self.plan(takes=20)
        it = self.finished(1)
        self.measured(it)
        self.ask(it)
        self.start()
        self.wait(lambda: self.state(it) == "running" and self.app.opt_process and self.encodings())
        self.app.item_action(it["key"], "opt-cancel")
        self.wait(lambda: self.app.opt_item is None)
        self.assertEqual(self.offer(it), "offer")
        self.assertUntouched(it)

    def test_cancelling_and_asking_again_at_once(self):
        self.plan(takes=1.2)
        it = self.finished(1)
        self.measured(it)
        self.ask(it)
        self.start()
        self.wait(self.encodings)
        self.app.item_action(it["key"], "opt-cancel")
        self.ask(it, level="small")
        self.wait(lambda: self.state(it) == "done")
        self.assertEqual((it["opt"]["level"], len(self.trashed)), ("small", 1))

    def test_progress_counts_frames(self):
        self.plan(takes=1.6)
        it, seen = self.finished(1), set()
        self.measured(it)
        self.ask(it)
        self.start()

        def done():
            opt = dict(it["opt"])
            if opt["state"] == "running" and not opt["message"]:
                seen.add(round(opt["progress"] or 0, 1))
            return opt["state"] == "done"
        self.wait(done)
        self.assertLessEqual({0.0, 0.2, 0.4, 0.6}, seen)
        self.assertNotIn(1.0, seen)

    def test_closing_the_app_puts_it_back_in_line(self):
        self.plan(takes=20)
        it = self.finished(1)
        self.measured(it)
        self.ask(it)
        self.start()
        self.wait(self.encodings)
        began = time.time()
        self.app.shutdown()
        self.assertLess(time.time() - began, 3)
        self.assertEqual(self.state(self.open_app().items[0]), "queued")
        self.assertUntouched(it)

    def test_if_it_weighs_almost_the_same_it_is_not_changed(self):
        self.plan(size=196000)
        it = self.finished(1)
        self.measured(it)
        self.ask(it)
        self.start()
        self.wait(lambda: self.state(it) == "kept")
        self.assertEqual(it["opt"]["note"]["id"], "opt.same_weight")
        self.assertUntouched(it)

    def fails(self, **plan):
        self.plan(**plan)
        it = self.finished(1)
        self.measured(it)
        self.ask(it)
        self.start()
        self.wait(lambda: self.state(it) == "error")
        self.assertUntouched(it)
        self.notice("notice.opt_failed")
        return it["opt"]["error"]["id"]

    def test_ffmpeg_fails(self):
        self.assertEqual(self.fails(fails="Conversion failed!"), "convert.failed")

    def test_the_result_is_shorter(self):
        self.assertEqual(self.fails(short=True), "opt.bad_length")

    def test_the_result_does_not_play(self):
        self.assertEqual(self.fails(damaged=True), "opt.bad_unreadable")

    def test_the_disk_fills_up(self):
        self.assertEqual(self.fails(fails="write: No space left on device"), "convert.no_space")
        self.assertEqual(len(self.encodings()), 1)                  # trying again would change nothing

    def test_no_room_to_begin(self):
        with mock.patch.object(optimizing.shutil, "disk_usage", return_value=mock.Mock(free=GB // 2)):
            self.assertEqual(self.fails(), "opt.no_room")
        self.assertEqual(self.encodings(), [])

    def test_a_chip_that_cannot_decode_it(self):
        self.plan(no_chip=True)
        with mock.patch.object(media, "HARDWARE_DECODING", ["-hwaccel", "videotoolbox"]):
            it = self.finished(1)
            self.start()
            self.wait(lambda: self.offer(it) == "offer")
            self.assertTrue(it["opt"]["measures"][signature(self.app.device())]["estimates"])
            self.ask(it)
            self.wait(lambda: self.state(it) == "done")

    def test_a_file_that_is_only_in_the_cloud(self):
        it, away = self.finished(1), [True]
        with mock.patch.object(platforms, "only_in_cloud", lambda st: away[0]):
            self.start()
            self.wait(lambda: (it["opt"] or {}).get("cloud"))
            self.assertEqual(self.calls(), [])                      # opening it would bring it down
            self.assertIsNone(self.offer(it))
            away[0] = False
            self.app.scan_at = 0
            self.app.optimize_wake.set()
            self.wait(lambda: self.offer(it) == "offer")
            self.assertFalse(it["opt"]["cloud"])

    def test_icloud_brings_it_down_when_asked(self):
        it, looks = self.finished(1), [3]
        self.measured(it, cloud=True)

        def away(st):
            looks[0] -= 1
            return looks[0] > 0
        with mock.patch.object(platforms, "only_in_cloud", away), mock.patch.object(platforms, "in_icloud", lambda p: True), \
                mock.patch.object(self.app, "_run", self.without_brctl(self.app._run)):
            self.ask(it)
            self.start()
            self.wait(lambda: self.state(it) == "done")
        self.assertEqual(self.brought, [it["path"]] if self.trashed else None)

    def without_brctl(self, run):
        self.brought = []

        def fake(argv, *a, **k):
            if "brctl" in argv[0]:
                self.brought.append(argv[-1])
                return 0, b"", ""
            return run(argv, *a, **k)
        return fake

    def test_a_file_that_is_not_a_video(self):
        it = self.finished(1)
        with open(it["path"], "wb") as f:
            f.write(b"rubbish" * 100)
        self.start()
        self.wait(lambda: self.offer(it) == "unsupported")
        self.assertEqual(it["opt"]["measures"][signature(self.app.device())]["why"]["id"], "opt.unreadable")
