"""Films and series: the lists, kept for a while so as not to ask twice, and the series being followed."""
from __future__ import annotations

import os
import re
import threading
import time

from .common import AppError, FetchError, log, msg, read_json, to_float, to_int, write_json
from .names import display_name
from .sources import is_adult

LIST_TTL = 6 * 3600
INFO_TTL = 3600


class Catalogue:
    FOLLOW_EVERY = 6 * 3600

    def _fetch_lock(self, name):
        with self.lock:
            return self.fetch_locks.setdefault(name, threading.Lock())

    def cached(self, name, ttl, fetch, refresh=False):
        """{owner, fetched_at, data}. If the provider fails, what there was before is better than nothing."""
        source = self.need_source()
        path = os.path.join(self.cache_dir, re.sub(r"[^a-z0-9_]", "_", name) + ".json")
        with self._fetch_lock(name):
            entry = self.catalog.get(name)
            if entry is None or entry.get("owner") != source.owner:
                stored = read_json(path) if source.keeps_lists else None
                entry = stored if isinstance(stored, dict) and stored.get("owner") == source.owner else None
                if entry is not None:
                    self.catalog[name] = entry
            now = time.time()
            if entry is not None and not refresh and now - to_float(entry.get("fetched_at"), 0) < ttl:
                return entry
            try:
                data = fetch(source)
            except FetchError as e:
                log("Catalogue, %s: %s" % (name, e), "WARN")
                if entry is not None:
                    return entry
                raise AppError.of(502, e.message or msg("err.provider"))
            entry = {"owner": source.owner, "fetched_at": int(now), "data": data}
            self.catalog[name] = entry
            if source.keeps_lists:
                try:
                    write_json(path, entry)
                except OSError as e:
                    log("Could not keep the list %s: %s" % (name, e), "WARN")
            return entry

    def refresh_playlist(self):
        """A playlist brings everything at once: reading it again is enough for its four lists."""
        source = self.need_source()
        if not source.keeps_lists:
            try:
                source.refresh()
            except FetchError as e:
                log("Playlist: %s" % e, "WARN")

    def categories(self, kind, refresh=False):
        return self.cached("%s_categories" % kind, LIST_TTL, lambda s: s.categories(kind), refresh)

    def titles(self, kind, refresh=False):
        """kind: «movies» or «series»."""
        if refresh:
            self.refresh_playlist()
            try:
                self.categories(kind, refresh=True)
            except AppError:
                pass
        return self.cached(kind, LIST_TTL, lambda s: getattr(s, kind)(), refresh)

    def adult_categories(self, kind):
        try:
            return {c["id"] for c in self.categories(kind)["data"] if is_adult(c["name"])}
        except AppError:
            return set()

    def series_info(self, series_id, refresh=False):
        series_id = int(series_id)

        def fetch(source):
            entry = self.catalog.get("series") or {}
            known = next((s for s in entry.get("data") or [] if s["id"] == series_id), None)
            return source.series_info(series_id, known)

        try:
            return self.cached("series_%d" % series_id, INFO_TTL, fetch, refresh)["data"]
        except AppError as e:
            if e.status == 401:
                raise
            raise AppError(404, "err.no_series")

    # --- following a series --------------------------------------------------------------------

    def _follow_key(self, series_id):
        return "%d-%s" % (int(series_id), self.owner_tag())

    def is_followed(self, series_id):
        return self._follow_key(series_id) in self.followed

    def follow(self, series_id, on):
        """From now on its new episodes go to the queue by themselves; the ones already out do not."""
        key = self._follow_key(series_id)
        if on:
            info = self.series_info(series_id, refresh=True)
            seen = sorted({ep["id"] for s in info["seasons"] for ep in s["episodes"]})
            with self.lock:
                self.followed[key] = {"id": int(series_id), "seen": seen, "since": int(time.time())}
        else:
            with self.lock:
                self.followed.pop(key, None)
        self.save_state()

    def follow_check(self):
        if self.source is None:
            return 0
        total = 0
        with self.follow_lock:
            self.refresh_playlist()
            tag = self.owner_tag()
            for key in [k for k in list(self.followed) if k.endswith("-%s" % tag)]:
                entry = self.followed.get(key) or {}
                try:
                    info = self.series_info(entry["id"], refresh=True)
                except (AppError, KeyError) as e:
                    log("Followed series: %s" % e, "WARN")
                    continue
                with self.lock:
                    seen = {to_int(x) for x in entry.get("seen") or []}
                    new = [ep for s in info["seasons"] for ep in s["episodes"] if ep["id"] not in seen]
                    if not new or key not in self.followed:
                        continue
                    entry["seen"] = sorted(seen | {ep["id"] for ep in new})
                    self.save_state()
                added, _, _ = self.enqueue([self.episode_entry(info, ep) for ep in new], source="auto")
                if added:
                    total += added
                    self.notice(msg("notice.new_episodes", n=added, series=display_name(info["name"])))
        return total
