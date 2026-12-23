"""Measuring how much a finished title would shrink on a device, and doing it. One job at a time, behind the rest."""
from __future__ import annotations

import collections
import errno
import os
import secrets
import shutil
import time
import traceback

from . import media, names, optimize, platforms
from .common import AppError, file_size, fmt_size, log, msg, to_int, unlink
from .devices import signature

NEW = {"state": None, "device": None, "level": None, "audio": None, "original": None, "measures": {}, "info": None,
       "src_size": None, "cloud": False, "measuring": None, "queued_at": None, "run_id": None, "progress": None,
       "eta_s": None, "message": None, "error": None, "note": None, "swap": None, "size_before": None,
       "size_after": None, "finished_at": None}
STOPPED = {"run_id": None, "measuring": None, "progress": None, "eta_s": None, "message": None}
PUBLIC = ("state", "level", "audio", "original", "cloud", "measuring", "progress", "eta_s", "message", "error", "note",
          "src_size", "size_before", "size_after", "queued_at", "finished_at")
MAX_MEASURES = 4                # per title: whoever has five devices waits a minute for the fifth
SPARE = 10 ** 9                 # bytes that have to be left on the disk
CLOUD_PATIENCE = 3 * 3600


class Optimizer:
    def opt_path(self, it):
        return os.path.join(self.staging, "%s.opt.mp4" % it["key"])

    @staticmethod
    def source_path(it):
        """What would be optimized: the original if it was kept or, if not, the file there is."""
        original = it.get("original")
        return original if original and os.path.exists(original) else it.get("path")

    @staticmethod
    def stored_opt(it):
        """What was saved about this title. Whatever was halfway starts again, except changing the files over."""
        saved = it.get("opt")
        if it["state"] != "done" or not isinstance(saved, dict):
            return None
        opt = dict(NEW, measures={})
        opt.update({k: v for k, v in saved.items() if k in NEW})
        opt.update(STOPPED)
        if opt["state"] == "running" and not opt["swap"]:
            opt["state"] = "queued"
        if opt["state"] == "queued" and not opt["device"]:
            opt["state"] = None
        return opt

    def public_opt(self, it):
        opt = it.get("opt")
        if not opt:
            return None
        out = {name: opt[name] for name in PUBLIC}
        out["device"] = dict(opt["device"], signature=signature(opt["device"])) if opt["device"] else None
        out["measures"] = {sig: {"offer": m["offer"], "why": m["why"], "estimates": self._current(m)}
                           for sig, m in opt["measures"].items()}
        out["info"] = info = dict(opt["info"]) if opt["info"] else None
        if info:
            info["audios"] = sorted((dict(a, wanted=media.match(a["lang"], self.audio_lang) > 0)
                                     for a in info["audios"]), key=lambda a: -media.match(a["lang"], self.audio_lang))
        out["again"] = opt["state"] == "done" and self.source_path(it) != it.get("path")
        return out

    def _current(self, measure):
        """The estimates. The one for a single audio track only counts for the language it was made with."""
        if not measure["estimates"] or measure["audio_lang"] == self.audio_lang:
            return measure["estimates"]
        return {level: dict(row, one=None) for level, row in measure["estimates"].items()}

    def offer(self, it):
        """«offer», «minor» or «unsupported» for the default device. None while it has not been measured."""
        device, opt = self.device(), it.get("opt") or {}
        measure = (opt.get("measures") or {}).get(signature(device)) if device else None
        return measure["offer"] if measure and opt.get("state") is None else None

    # --- requests --------------------------------------------------------------------------------

    def _refusal(self, it):
        """(HTTP status, message) when it cannot be asked for right now, or None."""
        if it is None:
            return 404, msg("err.no_item")
        opt = it.get("opt") or {}
        state = opt.get("state")
        if it["state"] != "done" or state in ("queued", "running"):
            return 409, msg("err.not_now")
        if not self.tools.can_encode():
            return 409, msg("opt.no_encoder", codec="hevc") if self.tools.ready else msg("convert.no_ffmpeg")
        path = self.source_path(it)
        if state == "done" and path == it.get("path"):
            return 409, msg("opt.already")
        if not opt.get("swap") and not (path and os.path.exists(path)):
            return 409, msg("err.no_file")
        return None

    def request_optimize(self, keys, device=None, level=None, audio=None, original=None):
        """Puts finished titles in line. Returns {queued, skipped}."""
        want = self.opt_defaults()
        for name, value, allowed in (("level", level, optimize.LEVELS), ("audio", audio, optimize.AUDIOS),
                                     ("original", original, optimize.ORIGINALS)):
            if value is not None:
                if value not in allowed:
                    raise AppError(400, "err.request")
                want[name] = value
        if not self.trash:
            want["original"] = "keep"
        target = self.device(device)
        if target is None:
            raise AppError(404 if device else 409, "device.unknown" if device else "device.none")
        if not isinstance(keys, list) or not keys or len(keys) > 500 or not all(isinstance(k, str) for k in keys):
            raise AppError(400, "err.request")
        queued = skipped = 0
        with self.lock:
            first = max([time.time()] + [(it["opt"].get("queued_at") or 0) + 0.001 for it in self.optimize_line()])
            for n, key in enumerate(keys):
                it = self.index.get(key)
                why = self._refusal(it)
                opt = dict(NEW, measures={}) if it is None or not it.get("opt") else it["opt"]
                measure = opt["measures"].get(signature(target))
                if not why and not opt["swap"] and measure:
                    if measure["offer"] == "unsupported":
                        why = 409, measure["why"]
                    elif not optimize.saves(self._current(measure), opt["src_size"], want["level"], want["audio"]):
                        why = 409, msg("opt.no_saving")
                if why:
                    if len(keys) == 1:
                        raise AppError.of(*why)
                    skipped += 1
                    continue
                opt.update(want, state="queued", device=target, queued_at=first + n * 0.001, error=None, note=None,
                           **STOPPED)
                it["opt"] = opt
                queued += 1
            if queued:
                self.config.update({"opt_" + k: v for k, v in want.items()})
                self.save_config()
                self.save_queue()
                if self.opt_job == "measure":
                    self.stop_optimizing("make way")
        self.optimize_wake.set()
        return {"queued": queued, "skipped": skipped}

    def request_measure(self, key, device=None):
        """Somebody is looking at this title for this device: it goes before the ones measured in idle moments."""
        with self.lock:
            it, target = self.index.get(key), self.device(device)
            if it is None or it["state"] != "done":
                raise AppError(404, "err.no_item")
            if target is None:
                raise AppError(404, "device.unknown")
            sig = signature(target)
            opt = it.get("opt") or {}
            if sig in (opt.get("measures") or {}) or opt.get("measuring") == sig:
                return
            self.opt_wanted = (key, target)
            if self.opt_job == "measure":
                self.stop_optimizing("make way")
        self.optimize_wake.set()

    def optimize_action(self, it, action):
        """Cancel, or «leave it as it is». Called with the lock held."""
        opt = it.get("opt") or {}
        state = opt.get("state")
        if opt.get("swap"):
            raise AppError(409, "opt.finishing")
        if action == "opt-keep":
            if state not in (None, "error"):
                raise AppError(409, "err.not_now")
            it["opt"] = dict(opt or dict(NEW, measures={}), state="kept", error=None, note=None)
        else:
            if state not in ("queued", "running"):
                raise AppError(409, "err.not_now")
            opt.update(STOPPED, state="done" if opt.get("size_after") and it.get("original") else None)
            if self.opt_item is it:
                self.stop_optimizing("cancel")
        self.scan_at = 0.0
        self.save_queue()
        self.optimize_wake.set()

    def device_changed(self):
        self.scan_at = 0.0
        self.optimize_wake.set()

    # --- the line ------------------------------------------------------------------------------------

    def optimize_line(self):
        jobs = [it for it in self.items if (it.get("opt") or {}).get("state") in ("running", "queued")]
        return sorted(jobs, key=lambda it: (it["opt"]["state"] != "running", it["opt"].get("queued_at") or 0))

    def optimize_left(self, opt):
        running = opt["state"] == "running"
        if running and opt.get("eta_s") is not None:
            return opt["eta_s"]
        done = (opt.get("progress") or 0) if running else 0
        if done >= 1:
            return 0                            # checking it or putting it in its place
        measure = opt["measures"].get(signature(opt["device"])) or {}
        secs = ((measure.get("estimates") or {}).get(opt["level"]) or {}).get("secs")
        return secs * (1 - done) if secs else None

    def _next_job(self):
        """(item, «run» or «measure», device), or None. What somebody asked for goes first."""
        line = self.optimize_line()
        if line:
            return line[0], "run", line[0]["opt"]["device"]
        wanted, self.opt_wanted = self.opt_wanted, None
        if wanted and self.index.get(wanted[0]) and self.tools.can_encode():
            return self.index[wanted[0]], "measure", wanted[1]
        device = self.device()
        if device is None or time.time() < self.scan_at or not self.tools.can_encode():
            return None
        sig = signature(device)
        for it in sorted((x for x in self.items if x["state"] == "done"), key=lambda x: -(x.get("finished_at") or 0)):
            opt, path = it.get("opt") or {}, self.source_path(it)
            if opt.get("state") is not None or sig in (opt.get("measures") or {}) or not path:
                continue
            try:
                st = os.stat(path)
            except OSError:
                continue
            if not (opt.get("cloud") and platforms.only_in_cloud(st)):
                return it, "measure", device
        self.scan_at = time.time() + 15
        return None

    def optimize_loop(self):
        self.tools.learn()
        for it in [x for x in self.items if (x.get("opt") or {}).get("swap")]:
            log("Finishing with %s, which was left halfway" % it["key"])
            self._change_over(it)
        while not self.stopping.is_set():
            self.optimize_wake.wait(1.0)
            self.optimize_wake.clear()
            with self.lock:
                job = None if self.stopping.is_set() else self._next_job()
                if job is None:
                    continue
                it, kind, device = job
                run_id = secrets.token_hex(8)
                opt = it["opt"] = it.get("opt") or dict(NEW, measures={})
                if kind == "run":
                    opt.update(STOPPED, state="running", run_id=run_id, progress=0.0)
                else:
                    opt.update(run_id=run_id, measuring=signature(device))
                self.opt_item, self.opt_job, self.opt_abort = it, kind, None
                self.opt_stop.clear()
                self.save_queue()
            try:
                self.tools.look()
                self.tools.learn()
                (self.run_optimize if kind == "run" else self.run_measure)(it, run_id, device)
            except Exception:
                log("Optimizing %s (%s): %s" % (it["key"], kind, traceback.format_exc()), "ERROR")
                if kind == "run":
                    self._fail(it, run_id, msg("opt.unexpected"))
                else:
                    self._measured(it, run_id, device, "offer")
            finally:
                with self.lock:
                    if opt.get("run_id") == run_id:         # cut short without anybody deciding anything else
                        opt.update(STOPPED)
                        if kind == "run" and opt["state"] == "running":
                            opt["state"] = "queued"
                        self.save_queue()
                    self.opt_item = self.opt_job = self.opt_abort = None
                    self.opt_stop.clear()
                self.optimize_wake.set()

    def stop_optimizing(self, reason):
        """Cuts whatever is under way, except changing the files over, which takes a moment."""
        with self.lock:
            self.opt_abort = self.opt_abort or reason
            self.opt_stop.set()
            if self.opt_process is not None:
                platforms.kill(self.opt_process)

    def _alive(self, it, run_id):
        with self.lock:
            return self.opt_abort is None and not self.stopping.is_set() and self.index.get(it["key"]) is it and \
                (it.get("opt") or {}).get("run_id") == run_id

    def _update(self, it, run_id, /, save=True, **fields):
        with self.lock:
            if not self._alive(it, run_id):
                return False
            it["opt"].update(fields)
            if save:
                self.save_queue()
            return True

    def _run(self, argv, on_line=None, timeout=None):
        """Runs a tool behind everything else on the computer. Returns (exit code, output, last complaint)."""
        process = platforms.start(argv, low=True)
        with self.lock:
            self.opt_process = process
            if self.opt_abort is not None or self.stopping.is_set():
                platforms.kill(process)
        out = []
        code, complaint = platforms.follow(process, on_line or out.append, timeout)
        with self.lock:
            self.opt_process = None
        return code, b"".join(out), complaint

    def _probe(self, path):
        code, out, _ = self._run(media.probe_command(self.tools.ffprobe, path), timeout=180)
        return media.parse_probe(out) if code == 0 else None

    # --- measuring ----------------------------------------------------------------------------------------

    def run_measure(self, it, run_id, device):
        path = self.source_path(it)
        try:
            st = os.stat(path)
        except (OSError, TypeError):
            return
        if platforms.only_in_cloud(st):
            if self._update(it, run_id, run_id=None, measuring=None, cloud=True, src_size=st.st_size):
                self.announce(it)
            return
        info = self._probe(path)
        if not self._alive(it, run_id):
            return
        why = msg("opt.unreadable") if info is None else optimize.refusal(info, device, self.tools)
        if why:
            return self._measured(it, run_id, device, "unsupported", why=why, src_size=st.st_size)
        estimates = self._measure(it, run_id, path, info, device)
        if self._alive(it, run_id):
            self._measured(it, run_id, device, "offer" if optimize.worth_it(estimates, st.st_size) else "minor",
                           estimates, src_size=st.st_size, info=optimize.describe(info))

    def _measured(self, it, run_id, device, offer, estimates=None, why=None, **fields):
        with self.lock:
            if not self._update(it, run_id, run_id=None, measuring=None, cloud=False, **fields):
                return
            measures = it["opt"]["measures"]
            measures[signature(device)] = {"offer": offer, "estimates": estimates, "why": why,
                                           "audio_lang": self.audio_lang}
            for old in list(measures)[:-MAX_MEASURES]:
                del measures[old]
            self.save_queue()
        size = ((estimates or {}).get("balanced") or {}).get("all")
        log("Measured %s for %s: %s%s" % (it["key"], signature(device), offer, ", %s to %s" % (
            fmt_size(it["opt"]["src_size"]), fmt_size(size)) if size else ""))
        self.announce(it)

    def _measure(self, it, run_id, path, info, device):
        """Encodes pieces at the three levels and works out sizes and time. None when it cannot be done."""
        length, video = media.duration(info), media.pick_video(info)
        if length <= 0:
            return None
        rate = media.fps(video)
        outs = {lv: os.path.join(self.staging, "%s.%s.txt" % (it["key"], lv)) for lv in optimize.LEVELS}
        sizes, spent = {lv: [] for lv in optimize.LEVELS}, []
        hardware = bool(media.HARDWARE_DECODING)
        deadline = time.time() + self.measure_max_s
        try:
            code, out, _ = self._run([self.tools.ffprobe, "-v", "error", "-select_streams", str(video.get("index", 0)),
                                      "-show_entries", "packet=pts_time,size", "-of", "csv=p=0", path], timeout=60)
            windows = optimize.sample_windows(length, optimize.packet_load(out) if code == 0 else ())
            for start, seconds, _ in windows:
                if time.time() > deadline and len(spent) > optimize.SAMPLES // 4:
                    break
                while True:
                    began = time.time()
                    args = optimize.sample_args(info, path, start, seconds, outs, device, self.tools, hardware)
                    code, _, complaint = self._run([self.tools.ffmpeg] + args, timeout=max(1.0, deadline - began))
                    if not self._alive(it, run_id):
                        return None
                    if code == 0 or not hardware:
                        break
                    hardware = False            # this chip cannot decode this video
                if code != 0:
                    log("Measuring %s: %s" % (it["key"], complaint or "exit code %d" % code), "WARN")
                    return None
                spent.append(time.time() - began)
                for level, name in outs.items():
                    sizes[level].append(optimize.frame_sizes(name))
            total = {lv: optimize.video_bytes(sizes[lv], windows, rate) for lv in optimize.LEVELS}
        except (OSError, ValueError) as e:
            log("Measuring %s: %s" % (it["key"], e), "WARN")
            return None
        finally:
            for name in outs.values():
                unlink(name)
        # What one second of video costs, without counting how long ffmpeg takes to start for each piece.
        if len(spent) == 1:
            cost = spent[0] / length
        else:
            short = sum(spent[2:]) / len(spent[2:])
            cost = max((sum(spent[:2]) / 2 - short) / (optimize.EDGE_S - 1), short / 10)
        pixels = 0
        for level in optimize.LEVELS:
            w, h, _ = optimize.fitted_size(video, optimize.box_for(device, level))
            pixels += w * h * rate
        return optimize.estimates(info, device, total, pixels / max(cost, 0.001), self.audio_lang, self.tools.encoders)

    # --- telling that a download is ready ------------------------------------------------------------------

    def just_finished(self, it):
        """If it can be measured straight away, the notice waits a moment and brings the offer with it."""
        with self.lock:
            self.fresh.add(it["key"])
            self.scan_at = 0.0
            soon = self.device() and self.tools.can_encode() and self.opt_job != "run" and not self.optimize_line()
        self.optimize_wake.set()
        if not soon:
            self.announce(it)

    def announce(self, it):
        with self.lock:
            if it["key"] not in self.fresh:
                return
            self.fresh.discard(it["key"])
            device, opt = self.device(), it.get("opt") or {}
            label, offer = self.item_label(it), self.offer(it)
            action = None
            if device and self.tools.can_encode() and offer in (None, "offer") and opt.get("state") is None:
                action = {"type": "optimize", "key": it["key"]}
            message = msg("notice.ready", item=label)
            if offer == "offer":
                usual = self.opt_defaults()
                estimates = self._current(opt["measures"][signature(device)])
                level = usual["level"] if optimize.saves(estimates, opt["src_size"], usual["level"], usual["audio"]) \
                    else "balanced"
                after = ((estimates or {}).get(level) or {}).get(usual["audio"])
                if after:
                    message = msg("notice.ready_offer", item=label, device=device["name"], before=opt["src_size"],
                                  after=after)
        self.notice(message, action)

    # --- optimizing ---------------------------------------------------------------------------------------------

    def _fail(self, it, run_id, why):
        if not it["opt"]["swap"]:           # halfway through changing over, the result may be the only copy
            unlink(self.opt_path(it))
        if self._update(it, run_id, state="error", error=why, **STOPPED):
            log("Optimizing %s: %s" % (it["key"], why["id"]), "WARN")
            self.notice(msg("notice.opt_failed", item=self.item_label(it)))

    def run_optimize(self, it, run_id, device):
        opt = it["opt"]
        if opt["swap"]:
            return self._change_over(it)
        path, tmp, level, audio = self.source_path(it), self.opt_path(it), opt["level"], opt["audio"]

        def fail(key, **args):
            self._fail(it, run_id, msg(key, **args))

        unlink(tmp)
        if not self.tools.ready:
            return fail("convert.no_ffmpeg")
        try:
            st = os.stat(path)
        except (OSError, TypeError):
            return fail("err.no_file")
        away = platforms.only_in_cloud(st)
        measure = opt["measures"].get(signature(device)) or {}
        guess = ((measure.get("estimates") or {}).get(level) or {}).get(audio) or int(st.st_size * 0.6)
        need, free = int(guess * 1.15) + SPARE + (st.st_size if away else 0), shutil.disk_usage(self.staging).free
        if free < need:
            return fail("opt.no_room", need=need, free=free)
        if away and platforms.in_icloud(path) and not self._bring_from_icloud(it, run_id, path):
            return fail("opt.still_in_cloud")
        size = os.stat(path).st_size
        mark = file_mark(path)
        info = self._probe(path)
        if not self._alive(it, run_id):
            return
        why = msg("opt.unreadable") if info is None else optimize.refusal(info, device, self.tools)
        if why:
            return self._fail(it, run_id, why)
        length = media.duration(info)
        self._update(it, run_id, info=optimize.describe(info), src_size=size, cloud=False)
        log("Optimizing %s for %s (%s, %s, %s)" % (it["key"], signature(device), level, audio, fmt_size(size)))
        began = time.time()
        for hardware in ((True, False) if media.HARDWARE_DECODING else (False,)):
            why, tracks = self._encode(it, run_id, info, path, tmp, device, level, audio, size, hardware)
            if not self._alive(it, run_id):
                return unlink(tmp)
            if why == "heavy":
                return self._not_worth_it(it, run_id, size)
            if not why:
                self._update(it, run_id, save=False, progress=1.0, eta_s=None, message=msg("opt.checking"))
                why = optimize.problem_with(info, self._probe(tmp), tracks, device["codec"]) or \
                    self._damaged(tmp, length)
                if not self._alive(it, run_id):
                    return unlink(tmp)
            if not why or why["id"] == "convert.no_space":
                break
            log("Optimizing %s: %s" % (it["key"], why["id"]), "WARN")
        if why:
            return self._fail(it, run_id, why)
        after = os.path.getsize(tmp)
        if after >= size * optimize.GIVE_UP:
            return self._not_worth_it(it, run_id, size)
        log("Optimized %s in %d s: %s to %s" % (it["key"], time.time() - began, fmt_size(size), fmt_size(after)))
        if self._update(it, run_id, progress=1.0, eta_s=None, message=msg("convert.saving"), swap={
                "from": path, "mark": mark, "mode": opt["original"] if self.trash else "keep", "size_after": after,
                "name": device["name"]}):
            self._change_over(it)
        else:
            unlink(tmp)

    def _encode(self, it, run_id, info, src, tmp, device, level, audio, size, hardware):
        """Returns (None, «heavy» or what went wrong; how many audio tracks it should have)."""
        args, plan = optimize.optimize_args(info, src, tmp, device, level, audio, self.audio_lang, self.tools, hardware)
        # It counts frames: ffmpeg's clock follows the track that is furthest ahead, usually the subtitles.
        video = media.pick_video(info)
        total = to_int(video.get("nb_frames"), 0) or int(media.duration(info) * media.fps(video)) or 1
        seen = {"frame": 0, "heavy": False}
        window = collections.deque()

        def on_line(line):
            name, _, value = line.strip().partition(b"=")
            if name == b"frame":
                seen["frame"] = max(seen["frame"], to_int(value.decode("ascii", "replace"), 0))
            elif name == b"total_size" and (to_int(value.decode("ascii", "replace"), 0)) > size * optimize.GIVE_UP:
                seen["heavy"] = True
                return False
            elif name == b"progress":
                now = time.time()
                window.append((now, seen["frame"]))
                while len(window) > 2 and now - window[0][0] > 30:
                    window.popleft()
                span, frames = now - window[0][0], seen["frame"] - window[0][1]
                eta = int(max(0, total - seen["frame"]) * span / frames) if span >= 3 and frames > 0 else None
                self._update(it, run_id, save=False, progress=min(1.0, seen["frame"] / total), eta_s=eta)
            return True

        try:
            code, _, complaint = self._run([self.tools.ffmpeg] + args, on_line=on_line)
        except OSError as e:
            return msg("convert.failed", detail=e.strerror or type(e).__name__), 0
        if seen["heavy"]:
            return "heavy", 0
        if code == 0:
            return None, len(plan)
        if "no space left" in complaint.lower():
            return msg("convert.no_space"), 0
        return msg("convert.failed", detail=complaint[:160] or "ffmpeg %d" % code), 0

    def _damaged(self, path, length):
        """Plays one second at three points of the result."""
        for at in (0.1, 0.5, 0.9):
            code, _, complaint = self._run([self.tools.ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error",
                                            "-ss", "%.2f" % (length * at), "-t", "1", "-i", path, "-map", "0:v:0",
                                            "-f", "null", "-"], timeout=60)
            if code != 0 or complaint:
                return msg("opt.bad_unreadable")
        return None

    def _not_worth_it(self, it, run_id, size):
        unlink(self.opt_path(it))
        with self.lock:
            opt = it["opt"]
            before = "done" if opt.get("size_after") and it.get("original") else "kept"
            self._update(it, run_id, state=before, note=msg("opt.same_weight"), **STOPPED)
        log("Optimizing %s is not worth it (%s)" % (it["key"], fmt_size(size)))

    def _bring_from_icloud(self, it, run_id, path):
        self._update(it, run_id, message=msg("opt.from_cloud"))
        try:
            self._run(["/usr/bin/brctl", "download", path], timeout=60)
            limit = time.time() + CLOUD_PATIENCE
            while time.time() < limit and self._alive(it, run_id):
                if not platforms.only_in_cloud(os.stat(path)):
                    return self._update(it, run_id, message=None)
                self.opt_stop.wait(2.0)
        except OSError:
            pass
        return False

    # --- changing the files over --------------------------------------------------------------------------------

    @staticmethod
    def _partial_path(it, orig):
        return os.path.join(os.path.dirname(orig), ".%s.partial" % it["key"])

    def _change_over(self, it):
        """Puts the result in its place. It can be repeated from any point if the app was closed halfway."""
        opt = it["opt"]
        swap = dict(opt["swap"])
        tmp, orig = self.opt_path(it), swap["from"]
        try:
            final, note = self._put_in_place(it, swap, tmp, orig)
        except OSError as e:
            log("Saving the result of %s: %s" % (it["key"], e.strerror or type(e).__name__), "ERROR")
            unlink(self._partial_path(it, orig))
            with self.lock:
                detail = e.strerror or type(e).__name__
                if os.path.exists(orig):
                    unlink(tmp)
                    opt["swap"], why = None, msg("convert.cannot_write", detail=detail)
                elif os.path.exists(tmp):           # the original is already in the trash: everything stays, to repeat it
                    why = msg("opt.in_trash_retry", detail=detail)
                else:
                    opt["swap"], why = None, msg("opt.in_trash_lost")
                opt.update(STOPPED, state="error", error=why)
                self.save_queue()
            return
        with self.lock:
            it.update(path=final, original=orig if final != orig and os.path.exists(orig) else None)
            opt.update(STOPPED, state="done", swap=None, error=None, note=note, cloud=False,
                       size_before=swap["mark"][0], size_after=swap["size_after"], finished_at=int(time.time()))
            self.save_queue()
        self.notice(msg("notice.optimized", item=self.item_label(it), device=opt["device"]["name"],
                        before=swap["mark"][0], after=swap["size_after"]))

    def _put_in_place(self, it, swap, tmp, orig):
        """Returns (final path, note). Raises OSError when it cannot."""
        final, note = swap.get("final"), swap.get("note")
        if final and file_size(final) == swap["size_after"]:
            unlink(tmp)
            return final, note
        if not os.path.exists(tmp):
            raise OSError(errno.ENOENT, os.strerror(errno.ENOENT))
        folder = os.path.dirname(orig)
        os.makedirs(folder, exist_ok=True)
        replace = swap["mode"] == "trash"
        if replace and os.path.exists(orig) and file_mark(orig) != swap["mark"]:
            replace, note = False, msg("opt.original_changed")
        # To another disk, the copy comes before touching the original: then only renaming is left.
        ready = tmp
        if os.stat(tmp).st_dev != os.stat(folder).st_dev:
            ready = self._partial_path(it, orig)
            shutil.copyfile(tmp, ready)
        if replace and os.path.exists(orig) and not platforms.to_trash(orig):
            replace, note = False, msg("opt.no_trash")
        final = orig if replace else names.with_suffix(orig, swap["name"])
        with self.lock:
            it["opt"]["swap"].update(final=final, note=note)
            self.save_queue()
        os.replace(ready, final)
        unlink(tmp)
        return final, note


def file_mark(path) -> list:
    """To know whether a file is still the same one."""
    st = os.stat(path)
    return [st.st_size, int(st.st_mtime)]
