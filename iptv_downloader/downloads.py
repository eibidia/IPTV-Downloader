"""The queue: what is waiting, how long is left, and the thread that downloads, one title at a time."""
from __future__ import annotations

import errno
import math
import os
import statistics
import time
import traceback

from . import platforms
from .common import AppError, FetchError, LoginError, file_size, log, msg, read_json, unlink
from .names import clean_ext, display_name, episode_title

RANK = {"downloading": 0, "converting": 0, "waiting_line": 1, "queued": 2, "paused": 3, "error": 4, "done": 5}
RETRY_WAITS = (5, 15, 30, 60, 120, 120, 300, 300)
MAX_DONE = 300
CONVERT_BPS = 250 * 1000 * 1000         # going to MP4 without touching the picture is about as fast as copying a file
PUBLIC = ("key", "kind", "id", "series_id", "cover", "state", "progress", "bytes_done", "bytes_total", "speed_bps",
          "eta_s", "message", "error", "path", "source", "added_at", "finished_at")
IDLE = {"speed_bps": None, "eta_s": None}


class Downloads:
    # --- files ---------------------------------------------------------------------------

    def part_path(self, it):
        return os.path.join(self.staging, "%s.%s.part" % (it["key"], clean_ext(it.get("ext"))))

    def raw_path(self, it):
        return os.path.join(self.staging, "%s.%s" % (it["key"], clean_ext(it.get("ext"))))

    def save_queue(self, force=True):
        with self.lock:
            now = time.time()
            if force or now - self.saved_at >= 1.0:
                self.saved_at = now
                self._save("queue.json", {"items": self.items})

    def _load_queue(self):
        stored = read_json(self.path("queue.json"), {})
        items = stored.get("items") if isinstance(stored, dict) else None
        for it in items if isinstance(items, list) else []:
            if not isinstance(it, dict) or not it.get("key") or it["key"] in self.index:
                continue
            state = it.get("state")
            if state in ("downloading", "waiting_line", "converting") or state not in RANK:
                it["state"] = "queued"
            it["raw_ready"] = bool(it.get("raw_ready") or state == "converting") and os.path.exists(self.raw_path(it))
            it.update(IDLE, run_id=None)
            if it["state"] in ("queued", "paused"):
                done, total = it.get("bytes_done"), it.get("bytes_total")
                it["progress"] = done / total if done and total else None
                it["message"] = msg("download.to_convert") if it["raw_ready"] and it["state"] == "queued" else None
            it["opt"] = self.stored_opt(it)
            self.items.append(it)
            self.index[it["key"]] = it
        self._prune_done()

    # --- the queue ---------------------------------------------------------------------------

    @staticmethod
    def movie_entry(movie):
        return {"kind": "movie", "id": movie["id"], "name": movie["name"], "ext": movie["ext"],
                "cover": movie.get("cover"), "year": movie.get("year")}

    @staticmethod
    def episode_entry(info, ep):
        return {"kind": "episode", "id": ep["id"], "series_id": info["id"], "name": ep.get("title") or "",
                "series_name": info["name"], "season": ep["season"], "episode": ep["num"], "ext": ep["ext"],
                "cover": info.get("cover"), "year": info.get("year"), "secs": ep.get("secs"),
                "size_est": ep.get("size_est")}

    def item_key(self, kind, ident):
        return "%s-%d-%s" % (kind, int(ident), self.owner_tag())

    def enqueue(self, entries, source="manual"):
        """Returns (added, already there, keys)."""
        self.need_source()
        keys, added = [], 0
        with self.lock:
            for entry in entries:
                key = self.item_key(entry["kind"], entry["id"])
                keys.append(key)
                old = self.index.get(key)
                if old is not None:
                    busy = (old.get("opt") or {}).get("state") in ("queued", "running")
                    if old["state"] != "done" or busy or self._file_there(old):
                        continue
                    self._forget(key)           # it was finished, but the file is gone: again
                it = dict(entry, key=key, state="queued", source=source, added_at=int(time.time()), finished_at=None,
                          ext=clean_ext(entry.get("ext")), progress=None, bytes_done=0, bytes_total=None,
                          message=None, error=None, path=None, original=None, raw_ready=False, opt=None, **IDLE)
                self.items.append(it)
                self.index[key] = it
                added += 1
            if added:
                self.save_queue()
        if added:
            self.download_wake.set()
            self.size_wake.set()
        return added, len(keys) - added, keys

    @staticmethod
    def _file_there(it):
        return bool(it.get("path") and os.path.exists(it["path"]))

    def _forget(self, key):
        self.index.pop(key, None)
        self.items = [x for x in self.items if x["key"] != key]

    def _prune_done(self):
        done = sorted((it for it in self.items if it["state"] == "done" and
                       (it.get("opt") or {}).get("state") not in ("queued", "running")),
                      key=lambda it: it.get("finished_at") or 0, reverse=True)
        for it in done[MAX_DONE:]:
            self._forget(it["key"])

    def title_states(self):
        """{key: state} for the marks on the covers."""
        out = {}
        with self.lock:
            for it in self.items:
                state = it["state"]
                if state in ("queued", "waiting_line", "paused"):
                    out[it["key"]] = "queued"
                elif state in ("downloading", "converting"):
                    out[it["key"]] = "active"
                elif state == "error" or self._file_there(it):
                    out[it["key"]] = state
        return out

    # --- how long is left ----------------------------------------------------------------------

    def _size_of(self, it):
        """(bytes, whether it is a guess): what the server said, what the panel said, or what similar titles weigh."""
        for known in (it.get("bytes_total"), it.get("size_est")):
            if known:
                return known, False
        others = [x for x in self.items if x.get("bytes_total") and x["kind"] == it["kind"]]
        pool = [x for x in others if it.get("series_id") is not None and x.get("series_id") == it["series_id"]]
        pool = pool or (others if len(others) >= 3 else [])
        if not pool:
            return None, True

        def seconds(x):
            return x.get("secs") or (((x.get("opt") or {}).get("info") or {}).get("minutes") or 0) * 60

        density = [x["bytes_total"] / seconds(x) for x in pool if seconds(x)]
        if it.get("secs") and density:
            return int(statistics.median(density) * it["secs"]), True
        return int(statistics.median(x["bytes_total"] for x in pool)), True

    def _download_left(self, it):
        if it["state"] == "downloading" and it.get("eta_s") is not None:
            return it["eta_s"]
        size, rate = self._size_of(it)[0], self.queue_rate.value()
        return max(0, size - (it.get("bytes_done") or 0)) / rate if size and rate else None

    def _convert_left(self, it):
        done = it.get("progress") or 0
        if it["state"] != "converting" or done < 0.05:
            return (it.get("bytes_done") or 0) / CONVERT_BPS
        return (time.time() - self.conv_began) * (1 - done) / done

    def timeline(self):
        """{key: {starts_s, ready_s, ahead}} of everything under way or waiting, in seconds from now.

        One download goes at a time, and so do converting and optimizing. Whatever cannot be known (a size, the
        speed, a busy line, everything paused) leaves that title and the ones behind it without a time."""
        plan = {}

        def put(it, start, ready, ahead):
            plan[it["key"]] = {"starts_s": None if start is None else math.ceil(start),
                               "ready_s": None if ready is None else math.ceil(ready), "ahead": ahead}

        with self.lock:
            converting = 0.0
            for it in sorted((x for x in self.items if x["state"] == "converting" or
                              (x["state"] == "queued" and x.get("raw_ready"))),
                             key=lambda x: x["state"] != "converting"):
                left = self._convert_left(it)
                put(it, converting, converting + left, 0)
                converting += left
            line = sorted((x for x in self.items if x["state"] in ("downloading", "waiting_line", "queued") and
                           not x.get("raw_ready") and self.is_mine(x)), key=lambda x: RANK[x["state"]])
            stopped = self.paused_all or any(x["state"] == "waiting_line" for x in line)
            free = None if stopped else 0.0
            for ahead, it in enumerate(line):
                start, left = free, self._download_left(it)
                free = None if start is None or left is None else start + left
                if free is not None:
                    converting = max(free, converting) + (self._size_of(it)[0] or 0) / CONVERT_BPS
                put(it, start, None if free is None else converting, ahead)
            free = 0.0
            for ahead, it in enumerate(self.optimize_line()):
                start, left = free, self.optimize_left(it["opt"])
                free = None if start is None or left is None else start + left
                put(it, start, free, ahead)
        return plan

    @staticmethod
    def time_left(plan):
        """When it will all be done, how many titles are left and how many of them have no estimate."""
        known = [p["ready_s"] for p in plan.values() if p["ready_s"] is not None]
        return {"secs": max(known) if known else None, "pending": len(plan), "unknown": len(plan) - len(known)}

    # --- what the page sees ---------------------------------------------------------------------

    @staticmethod
    def item_label(it):
        """A title in pieces; the page puts them together in its language."""
        if it["kind"] == "movie":
            return {"kind": "movie", "title": display_name(it.get("name")), "year": it.get("year")}
        return {"kind": "episode", "title": episode_title(it.get("series_name"), it.get("name")),
                "series": display_name(it.get("series_name")), "season": it.get("season"),
                "episode": it.get("episode"), "year": it.get("year")}

    def public_item(self, it, plan):
        out = {name: it.get(name) for name in PUBLIC}
        out.update(self.item_label(it))
        out.update(plan.get(it["key"]) or {"starts_s": None, "ready_s": None, "ahead": None})
        done = it["state"] == "done"
        size, rough = (None, False) if done or it.get("bytes_total") else self._size_of(it)
        out.update(size_est=size, size_rough=bool(size and rough), mine=self.is_mine(it),
                   file_size=file_size(it["path"]) if done and it.get("path") else None)
        out["file_exists"] = out["file_size"] is not None or bool(done and (it.get("opt") or {}).get("swap"))
        out["opt"] = self.public_opt(it) if done else None
        return out

    # --- actions ----------------------------------------------------------------------------------

    def item_action(self, key, action):
        with self.lock:
            it = self.index.get(key)
            if it is None:
                raise AppError(404, "err.no_item")
            state = it["state"]
            if action == "pause":
                if state == "converting":
                    raise AppError(409, "err.converting")
                if state not in ("queued", "waiting_line", "downloading"):
                    raise AppError(409, "err.not_now")
                it.update(IDLE, state="paused", message=None)
                self.save_queue()
                if self.dl_item is it:
                    self.abort_download("pause")
            elif action in ("resume", "retry"):
                if state not in ("paused", "error"):
                    raise AppError(409, "err.not_now")
                it["raw_ready"] = bool(it.get("raw_ready")) and os.path.exists(self.raw_path(it))
                it.update(state="queued", error=None, progress=None, rejected=False,
                          message=msg("download.to_convert") if it["raw_ready"] else None)
                self.save_queue()
                self.wake_all()
            elif action == "cancel":
                if state == "done":
                    raise AppError(409, "err.not_now")
                self._forget(key)
                self.save_queue()
                if self.dl_item is it:
                    self.abort_download("cancel")
                self.cancel_convert(it)
                self._delete_temporary(it)
            elif action == "remove":
                if state not in ("done", "error", "paused"):
                    raise AppError(409, "err.not_now")
                if (it.get("opt") or {}).get("state") == "running":
                    raise AppError(409, "err.optimizing")
                if self.opt_item is it:
                    self.stop_optimizing("cancel")
                self._forget(key)
                self.save_queue()
                if state != "done":
                    self._delete_temporary(it)
            elif action in ("opt-cancel", "opt-keep"):
                self.optimize_action(it, action)
            elif action in ("reveal", "airdrop"):
                if state != "done" or not self._file_there(it):
                    raise AppError(409, "err.no_file")
                if action == "airdrop" and not self.airdrop:
                    raise AppError(409, "err.not_now")
                try:
                    platforms.reveal(it["path"]) if action == "reveal" else platforms.launch([self.airdrop, it["path"]])
                except OSError as e:
                    log("Could not open: %s" % e, "WARN")
                    raise AppError(500, "err.cannot_open")
            else:
                raise AppError(404, "err.request")

    def _delete_temporary(self, it):
        for path in (self.part_path(it), self.raw_path(it), self.converted_path(it)):
            unlink(path)

    def pause_all(self, paused):
        with self.lock:
            self.config["paused_all"] = bool(paused)
            self.save_config()
            if paused:
                self.release_line()
        if paused:
            self.abort_download("pause_all")
        else:
            self.wake_all()

    def release_line(self):
        """Whoever was waiting for the line goes back to the queue."""
        with self.lock:
            for it in self.items:
                if it["state"] == "waiting_line":
                    it.update(state="queued", message=None)
            self.save_queue()

    # --- the download thread --------------------------------------------------------------------------

    def _next_download(self):
        mine = [it for it in self.items if not it.get("raw_ready") and self.is_mine(it)]
        return next((it for it in mine if it["state"] == "waiting_line"), None) or \
            next((it for it in mine if it["state"] == "queued"), None)

    def download_loop(self):
        while not self.stopping.is_set():
            self.download_wake.wait(1.0)
            self.download_wake.clear()
            with self.lock:
                if self.stopping.is_set() or self.paused_all or self.source is None:
                    continue
                it = self._next_download()
                if it is None or (it["state"] == "waiting_line" and time.time() < (it.get("next_check_at") or 0)):
                    continue
                self.dl_item, self.dl_abort = it, None
                self.dl_stop.clear()
            try:
                self.run_download(it)
            except Exception as e:
                full = isinstance(e, OSError) and e.errno == errno.ENOSPC
                log("Download %s: %s" % (it["key"], "disk full" if full else traceback.format_exc()), "ERROR")
                if self.dl_stop.is_set():
                    self._download_stopped(it)
                else:
                    self._fail_download(it, msg("download.no_space") if full else msg("download.unexpected"))
            finally:
                with self.lock:
                    self.dl_item = self.dl_abort = None
                    self.dl_stop.clear()
                self.download_wake.set()

    def abort_download(self, reason):
        with self.lock:
            if self.dl_item is None:
                return
            self.dl_abort = reason
            self.dl_stop.set()
        self.dl_holder.abort()

    def _update_download(self, it, save=True, **fields):
        """Changes the item unless it has been stopped or is no longer in the queue."""
        with self.lock:
            if self.dl_stop.is_set() or self.index.get(it["key"]) is not it:
                return False
            it.update(fields)
            if save:
                self.save_queue()
            return True

    def _fail_download(self, it, message, **fields):
        self._update_download(it, state="error", error=message, message=None, **dict(IDLE, **fields))

    def _download_stopped(self, it):
        """After cutting it, the state is the one the person chose."""
        with self.lock:
            now = self.index.get(it["key"])
            if now is not it:
                if now is None:
                    unlink(self.part_path(it))
                return
            if it["state"] in ("downloading", "waiting_line"):
                it.update(state="paused" if self.dl_abort == "pause" else "queued", message=None)
            it.update(IDLE)
            self.save_queue()

    def _wait_for_line(self, it):
        again = time.time() + self.recheck_s
        with self.lock:
            self.line.update(busy=True, checked_at=int(time.time()))
        if self._update_download(it, state="waiting_line", next_check_at=again,
                                 message=msg("download.line_busy", at=int(again)), **IDLE):
            log("The line is busy; %s waits" % it["key"])
        else:
            self._download_stopped(it)

    def _bounced(self, it):
        """The server says «busy» although the account says the line is free. True when it is time to give up on it.

        The first title that bounces three times is left with an error. If a different one bounces too before
        anything gets through, what is wrong is the panel's count: from then on it is treated as a busy line."""
        b, key = self.bounce, it["key"]
        with self.lock:
            if b["distrust"]:
                return False
            if b["rejected"] not in (None, key):
                b["distrust"] = True
                log("The panel counts connections wrong: from now on, «busy» means busy", "WARN")
                before = self.index.get(b["rejected"])
                if before is not None and before["state"] == "error" and before.get("rejected"):
                    before.update(state="queued", error=None, message=None, rejected=False)
                    self.items.remove(before)
                    self.items.insert(self.items.index(it), before)
                    self.save_queue()
                return False
            b["count"] = b["count"] + 1 if b["key"] == key else 1
            b["key"] = key
            if b["count"] < 3:
                return False
            b.update(key=None, count=0, rejected=key)
            return True

    def _download_progress(self, it, done, total):
        now = time.time()
        if done and (self.bounce["count"] or self.bounce["rejected"] or self.bounce["distrust"]):
            self.bounce = {"key": None, "count": 0, "rejected": None, "distrust": False}
        self.samples.append((now, done))
        while now - self.samples[0][0] > 5.0:
            self.samples.popleft()
        (t0, b0), speed = self.samples[0], None
        if now - t0 >= 0.1:
            speed = int((done - b0) / (now - t0))
        mark = self.rate_mark
        if mark is None or done < mark[1]:
            self.rate_mark = (now, done)
        elif now - mark[0] >= 1.0:
            for rate in (self.rate, self.queue_rate):
                rate.add((done - mark[1]) / (now - mark[0]), now - mark[0])
            self.rate_mark = (now, done)
        pace = self.rate.value() or speed
        with self.lock:
            if self.index.get(it["key"]) is it:
                it.update(bytes_done=done, bytes_total=total, progress=done / total if total else None,
                          speed_bps=speed, eta_s=int((total - done) / pace) if pace and total else None)
                self.save_queue(force=False)

    def run_download(self, it):
        source, key, part = self.source, it["key"], self.part_path(it)
        if source is None:
            return
        line = self.check_line(source)
        if self.dl_stop.is_set():
            return self._download_stopped(it)
        if isinstance(line, LoginError):
            return self._fail_download(it, msg("download.unauthorized") if line.status == 401 else line.message)
        if line == "busy":
            return self._wait_for_line(it)
        try:
            url = source.stream_url(it["kind"], it["id"], it["ext"])
        except AppError as e:
            return self._fail_download(it, e.message)
        with self.lock:
            self.line["busy"] = False
        self.samples.clear()
        if not self._update_download(it, state="downloading", message=None, error=None, next_check_at=None, **IDLE):
            return self._download_stopped(it)
        log("Downloading %s" % key)
        attempts = 0
        while True:
            self.rate_mark = None               # the time it takes to connect again does not count as speed
            r = self.client.download(url, part, known_total=it.get("bytes_total"), stop=self.dl_stop,
                                     holder=self.dl_holder,
                                     on_progress=lambda done, total: self._download_progress(it, done, total))
            self.dl_ended = time.time()
            if r.kind == "aborted" or self.dl_stop.is_set():
                return self._download_stopped(it)
            if r.kind == "complete":
                return self._downloaded(it, part, r)
            if r.kind == "busy":
                log("Download %s: the server says the line is busy (%s)" % (key, r.reason))
                if line == "free" and self._bounced(it):
                    return self._fail_download(it, msg("download.rejected", status=r.status or 0), rejected=True)
                return self._wait_for_line(it)
            if r.kind == "error":
                log("Download %s: %s" % (key, r.reason), "WARN")
                return self._fail_download(it, r.message)
            attempts = 0 if r.progressed else attempts
            if attempts >= len(RETRY_WAITS):
                log("Download %s: giving up (%s)" % (key, r.reason), "WARN")
                return self._fail_download(it, msg("download.no_connection"))
            wait = RETRY_WAITS[attempts] * self.retry_scale
            attempts += 1
            log("Download %s: %s; attempt %d in %.1f s" % (key, r.reason, attempts, wait), "WARN")
            self._update_download(it, message=msg("download.retry", n=attempts, of=len(RETRY_WAITS),
                                                  at=int(time.time() + wait)), **IDLE)
            if self.dl_stop.wait(wait):
                return self._download_stopped(it)
            self._update_download(it, message=None, save=False)

    def _downloaded(self, it, part, r):
        with self.lock:
            now = self.index.get(it["key"])
            if now is not it:
                if now is None:
                    unlink(part)
                return
            os.replace(part, self.raw_path(it))
            paused = it["state"] == "paused"
            it.update(IDLE, state="paused" if paused else "queued", raw_ready=True, bytes_done=r.done,
                      bytes_total=r.total, progress=None, error=None,
                      message=None if paused else msg("download.to_convert"))
            self.save_queue()
        log("Downloaded %s (%d bytes)" % (it["key"], r.done))
        self.convert_wake.set()

    # --- sizes of what is waiting -------------------------------------------------------------------

    def size_loop(self):
        """Asks the panel how long each queued film is and its bitrate, to know how much is left. It is data, not
        video, so it does not take up the line. Once per title; if it fails, nothing happens."""
        while not self.stopping.is_set():
            self.size_wake.wait(30)
            self.size_wake.clear()
            while not self.stopping.wait(0.2):
                source = self.source
                with self.lock:
                    it = next((x for x in self.items if x["kind"] == "movie" and x["key"] not in self.sized and
                               x["state"] in ("queued", "waiting_line", "paused") and not x.get("bytes_total") and
                               not x.get("size_est") and self.is_mine(x)), None)
                if it is None:
                    break
                self.sized.add(it["key"])
                try:
                    info = source.movie_info(it["id"])
                except FetchError as e:
                    log("Details of %s: %s" % (it["key"], e), "WARN")
                    continue
                with self.lock:
                    it.update(info)
                    self.save_queue()
