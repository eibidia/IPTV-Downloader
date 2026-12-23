"""From what the provider sends to an MP4 in the chosen folder, one file at a time."""
from __future__ import annotations

import errno
import os
import re
import secrets
import shutil
import time
import traceback

from . import media, names, platforms
from .common import log, msg, unlink


class Converter:
    def converted_path(self, it):
        return os.path.join(self.staging, "%s.tmp.mp4" % it["key"])

    def convert_loop(self):
        while not self.stopping.is_set():
            self.convert_wake.wait(1.0)
            self.convert_wake.clear()
            with self.lock:
                it = next((x for x in self.items if x["state"] == "queued" and x.get("raw_ready")), None)
                if it is None or self.stopping.is_set():
                    continue
                run_id = secrets.token_hex(8)
                it.update(state="converting", progress=0.0, message=None, error=None, run_id=run_id)
                self.conv_item, self.conv_abort = it, None
                self.save_queue()
            try:
                self.run_convert(it, run_id)
            except Exception:
                log("Converting %s: %s" % (it["key"], traceback.format_exc()), "ERROR")
                self._fail_convert(it, run_id, msg("convert.unexpected"))
            finally:
                with self.lock:
                    self.conv_item = self.conv_process = self.conv_abort = None
                self.convert_wake.set()

    def cancel_convert(self, it):
        """Called with the lock held."""
        if self.conv_item is it:
            self.conv_abort = "cancel"
            if self.conv_process is not None:
                platforms.kill(self.conv_process)

    def _converting(self, it, run_id):
        """Whether this attempt still counts: nobody has cancelled it or started another one."""
        with self.lock:
            return not self.conv_abort and not self.stopping.is_set() and self.index.get(it["key"]) is it and \
                it.get("run_id") == run_id

    def _fail_convert(self, it, run_id, message):
        unlink(self.converted_path(it))
        with self.lock:
            if self._converting(it, run_id):
                log("Converting %s: %s" % (it["key"], message["id"]), "WARN")
                it.update(state="error", error=message, message=None, progress=None)
                self.save_queue()

    def run_convert(self, it, run_id):
        raw, tmp, dest = self.raw_path(it), self.converted_path(it), self.dest_dir()

        def fail(key, **args):
            return self._fail_convert(it, run_id, msg(key, **args))

        if not os.path.exists(raw):
            it["raw_ready"] = False
            return fail("convert.no_raw")
        if not dest or not os.path.isdir(dest):
            return fail("convert.no_folder")            # before spending time on it: a drive that is not plugged in
        if not self.tools.look():
            return fail("convert.no_ffmpeg")
        self.tools.learn()
        info = media.probe(self.tools.ffprobe, raw)
        if info is None or media.pick_video(info) is None:
            return fail("convert.not_video")
        args, encoded = media.to_mp4_args(info, raw, tmp, self.tools.encoders, self.audio_lang)
        log("Converting %s (new picture: %s)" % (it["key"], encoded))
        try:
            code, detail = self._run_ffmpeg(it, run_id, args, media.duration(info))
        except OSError as e:
            return fail("convert.failed", detail=e.strerror or type(e).__name__)
        if not self._converting(it, run_id):
            unlink(tmp)
            if self.conv_abort == "cancel":
                unlink(raw)
            return
        if code != 0:
            return fail("convert.no_space") if "no space left" in detail.lower() else \
                fail("convert.failed", detail=detail[:160] or "ffmpeg %d" % code)
        out = media.probe(self.tools.ffprobe, tmp)
        if out is None or media.pick_video(out) is None or media.duration(out) <= 0 or \
                (media.streams(info, "audio") and not media.streams(out, "audio")):
            return fail("convert.bad_output")

        lang = self.config.get("folder_lang") or self.lang
        if it["kind"] == "movie":
            final = names.movie_path(dest, it.get("name"), it.get("year"), lang)
        else:
            final = names.episode_path(dest, it.get("series_name"), it.get("season"), it.get("episode"),
                                       it.get("name"), lang)
        final = names.unique_path(final, mine=it.get("path"))
        if not names.path_inside(dest, final):
            return fail("convert.bad_path")
        with self.lock:
            if not self._converting(it, run_id):
                return unlink(tmp)
            it.update(progress=1.0, message=msg("convert.saving"))
        try:
            move_into_place(tmp, final)
        except OSError as e:
            return fail("convert.no_space") if e.errno == errno.ENOSPC else \
                fail("convert.cannot_write", detail=e.strerror or type(e).__name__)
        with self.lock:
            if not self._converting(it, run_id):
                return                                  # cancelled while it was being saved: the file stays
            unlink(raw)
            it.update(state="done", path=final, original=None, message=None, error=None, raw_ready=False, opt=None,
                      run_id=None, finished_at=int(time.time()))
            self._prune_done()
            self.save_queue()
        log("Ready: %s" % it["key"])
        self.just_finished(it)

    def _run_ffmpeg(self, it, run_id, args, length):
        """Returns (exit code, last thing it complained about)."""
        process = platforms.start([self.tools.ffmpeg] + args)
        with self.lock:
            self.conv_process, self.conv_began = process, time.time()
            if self.conv_abort or self.stopping.is_set():
                platforms.kill(process)

        def on_line(line):
            m = re.match(rb"^out_time_us=(\d+)", line)
            if m and length > 0:
                with self.lock:
                    if it.get("run_id") == run_id:
                        it["progress"] = min(1.0, int(m.group(1)) / 1e6 / length)
                        self.save_queue(force=False)

        code, complaint = platforms.follow(process, on_line)
        with self.lock:
            self.conv_process = None
        return code, complaint


def move_into_place(tmp, final):
    """To another disk it goes under a provisional name, so a half-copied file never looks like a finished one."""
    os.makedirs(os.path.dirname(final), exist_ok=True)
    try:
        os.replace(tmp, final)
        return
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise
    partial = final + ".partial"
    try:
        shutil.copyfile(tmp, partial)
        os.replace(partial, final)
    except OSError:
        unlink(partial)
        raise
    unlink(tmp)
