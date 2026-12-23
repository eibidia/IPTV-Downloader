"""The application: its state, what it keeps on disk and its threads. Each trade lives in its own module.

    session.py      signing in and out, and the state of the provider's line
    catalogue.py    films, series and the series being followed
    downloads.py    the queue, how long is left, and the download thread
    converting.py   from what the provider sends to an MP4
    optimizing.py   measuring and fitting a video to a device
"""
from __future__ import annotations

import collections
import copy
import hmac
import math
import os
import secrets
import threading
import time
import traceback

from . import names, platforms
from .catalogue import Catalogue
from .common import AppError, log, msg, read_json, register_secret, to_float, to_int, to_str, unlink, write_json
from .converting import Converter
from .devices import CODECS, Devices, signature
from .downloads import RANK, Downloads
from .media import LANGUAGES, Tools
from .net import Client, Holder
from .optimize import AUDIOS, LEVELS, ORIGINALS
from .optimizing import Optimizer
from .session import Session

LANGS = tuple(names.FOLDERS)
AUDIO_LANGS = set(LANGUAGES.values()) | {"es-419", "pt-BR"}
MAX_NOTICES = 20
MAX_DEVICES = 30
CONFIG_DEFAULTS = {
    "lang": None, "audio_lang": None,               # None = the browser's
    "provider": None,                               # {kind, server, username, user_agent, insecure}; never the password
    "dest_dir": None, "folder_lang": None, "setup_done": False, "hide_adult": True,
    "devices": [], "device": None,                  # the person's screens, and the one used by default
    "opt_level": "balanced", "opt_audio": "all", "opt_original": "trash",
    "paused_all": False, "last_visit": None, "previous_visit": None}


class Rate:
    """An average that gives more weight to what is recent. `tau` is how many seconds it takes to forget."""

    def __init__(self, tau):
        self.tau, self.top, self.bottom = tau, 0.0, 0.0

    def add(self, value, seconds):
        keep = math.exp(-seconds / self.tau)
        self.top = self.top * keep + value * (1 - keep)
        self.bottom = self.bottom * keep + (1 - keep)

    def value(self):
        return self.top / self.bottom if self.bottom > 0 and self.top > 0 else None


class Tickets:
    """The address that opens the browser works once. After that, what counts is the cookie it leaves behind."""

    def __init__(self):
        self.lock = threading.Lock()
        self.valid = collections.deque(maxlen=8)

    def new(self) -> str:
        ticket = secrets.token_urlsafe(24)
        with self.lock:
            self.valid.append(ticket)
        return ticket

    def use(self, ticket) -> bool:
        with self.lock:
            found = next((t for t in self.valid if hmac.compare_digest(t.encode(), ticket.encode("utf-8", "replace"))),
                         None)
            if found:
                self.valid.remove(found)
            return bool(found)


class App(Session, Catalogue, Downloads, Converter, Optimizer):
    def __init__(self, data_dir, demo=False):
        self.data_dir = data_dir
        self.demo = demo
        self.cache_dir = os.path.join(data_dir, "cache")
        self.staging = os.path.join(data_dir, "staging")
        for folder in (self.cache_dir, self.staging):
            os.makedirs(folder, mode=0o700, exist_ok=True)
        self.lock = threading.RLock()
        self.stopping = threading.Event()
        self.port = 0
        self.token = secrets.token_hex(32)          # the cookie; the address that opens the browser is another one
        register_secret(self.token)
        self.tickets = Tickets()

        env = os.environ                            # these four are only there for the tests
        self.retry_scale = to_float(env.get("IPTVD_RETRY_SCALE"), 1.0)
        self.recheck_s = to_float(env.get("IPTVD_LINE_RECHECK_S"), 60.0)
        self.idle_min = to_float(env.get("IPTVD_IDLE_EXIT_MIN"), 10.0)
        self.measure_max_s = to_float(env.get("IPTVD_MEASURE_MAX_S"), 240.0)

        self.secrets = platforms.SecretStore("IPTV Downloader demo" if demo else None)
        if demo:
            self.secrets.backend = "memory"
        self.tools = Tools()
        self.devices = Devices()
        self.client = Client()
        self.trash = platforms.trash_command()
        self.airdrop = platforms.airdrop_helper()
        self.awake = platforms.Awake()

        stored = read_json(self.path("config.json"), {})
        self.config = copy.deepcopy(CONFIG_DEFAULTS)
        if isinstance(stored, dict):
            self.config.update({k: v for k, v in stored.items() if k in CONFIG_DEFAULTS})
        state = read_json(self.path("state.json"), {})
        followed = state.get("followed") if isinstance(state, dict) else None
        self.followed = followed if isinstance(followed, dict) else {}

        # Provider
        self.source = None                          # XtreamSource or PlaylistSource; None = signed out
        self.account = None
        self.session_error = None
        self.remembered = True
        self.line = {"max_connections": None, "active_cons": None, "busy": False, "checked_at": None}
        self.login_lock = threading.Lock()
        self.first_login = threading.Event()        # set once the stored account has been tried
        self.catalog = {}
        self.fetch_locks = {}
        self.follow_lock = threading.Lock()
        self.follow_due = 0.0
        self.notices = []
        self.notice_seq = 0
        self.last_api = time.time()

        # Queue and downloads
        self.items = []
        self.index = {}
        self.saved_at = 0.0
        self.schedule_wake = threading.Event()
        self.download_wake = threading.Event()
        self.size_wake = threading.Event()
        self.dl_item = None
        self.dl_abort = None
        self.dl_stop = threading.Event()
        self.dl_holder = Holder()
        self.dl_ended = 0.0
        self.samples = collections.deque()
        self.rate = Rate(30)                        # for what is coming down
        self.queue_rate = Rate(600)                 # for what waits: calmer
        self.rate_mark = None
        self.sized = set()                          # films whose size has been asked for already
        self.bounce = {"key": None, "count": 0, "rejected": None, "distrust": False}

        # Converting and optimizing
        self.convert_wake = threading.Event()
        self.conv_item = None
        self.conv_process = None
        self.conv_abort = None
        self.conv_began = 0.0
        self.optimize_wake = threading.Event()
        self.opt_item = None
        self.opt_job = None                         # "run" or "measure"
        self.opt_wanted = None                      # (key, device) somebody is looking at, to measure it first
        self.opt_process = None
        self.opt_abort = None
        self.opt_stop = threading.Event()
        self.scan_at = 0.0
        self.fresh = set()                          # finished in this session and not announced yet

        self._load_queue()
        self._note_visit()
        self._clean_staging()

    # --- files ------------------------------------------------------------------------

    def path(self, name):
        return os.path.join(self.data_dir, name)

    def _save(self, name, data):
        try:
            write_json(self.path(name), data)
        except (OSError, ValueError) as e:
            log("Could not save %s: %s" % (name, e), "ERROR")

    def save_config(self):
        with self.lock:
            self._save("config.json", self.config)

    def save_state(self):
        with self.lock:
            self._save("state.json", {"followed": self.followed})

    def _note_visit(self):
        now = int(time.time())
        self.config["previous_visit"] = to_int(self.config.get("last_visit")) or now - 7 * 86400
        self.config["last_visit"] = now
        self.save_config()

    def _clean_staging(self):
        keep = set()
        for it in self.items:
            keep.update({self.part_path(it), self.raw_path(it)})
            if (it.get("opt") or {}).get("swap"):
                keep.add(self.opt_path(it))
        for entry in os.scandir(self.staging):
            if entry.path not in keep:
                unlink(entry.path)

    # --- settings ------------------------------------------------------------------------

    @property
    def lang(self):
        return self.config.get("lang") if self.config.get("lang") in LANGS else "en"

    @property
    def audio_lang(self):
        return self.config.get("audio_lang") or self.lang

    @property
    def paused_all(self):
        return bool(self.config.get("paused_all"))

    def dest_dir(self):
        return self.config.get("dest_dir")

    def device(self, ident=None):
        """One of the person's screens; without a name, the default one. None when there is none."""
        ident = ident or self.config.get("device")
        with self.lock:
            return next((dict(d) for d in self.config["devices"] if d["id"] == ident), None)

    def setup_step(self):
        """What is missing before the app can be used: provider, folder, device or nothing."""
        if self.source is None:
            return "provider"
        if not self.dest_dir():
            return "folder"
        return None if self.config.get("setup_done") else "device"

    def checks(self):
        if not self.tools.ready:
            self.tools.look()
        encoders = self.tools.encoders
        return {"ffmpeg": self.tools.ready, "optimize": self.tools.can_encode(), "trash": bool(self.trash),
                "airdrop": bool(self.airdrop), "passwords": self.secrets.lasts,
                "codecs": [c for c in CODECS if encoders is None or self.tools.encoder(c)]}

    def session_payload(self):
        with self.lock:
            provider = self.config.get("provider") or {}
            return {"signed_in": self.source is not None, "setup": self.setup_step(),
                    "first_run": not self.config.get("setup_done"), "lang": self.config.get("lang"),
                    "provider": {"kind": provider.get("kind") or "xtream", "server": provider.get("server") or "",
                                 "username": provider.get("username") or "",
                                 "user_agent": provider.get("user_agent") or "",
                                 "insecure": bool(provider.get("insecure"))},
                    "owner": self.owner_tag(), "account": dict(self.account) if self.account else None,
                    "remembered": self.remembered, "error": None if self.source else self.session_error,
                    "checks": self.checks(), "previous_visit": self.config.get("previous_visit"),
                    "version": _version(), "demo": self.demo,
                    "system": "mac" if platforms.MAC else "windows" if platforms.WINDOWS else "linux"}

    def settings_payload(self):
        with self.lock:
            dest = self.dest_dir()
            return {"dest_dir": dest, "dest_name": platforms.short_path(dest) if dest else "",
                    "dest_ok": bool(dest and os.path.isdir(dest)),
                    "in_icloud": bool(dest and platforms.in_icloud(dest)), "hide_adult": bool(self.config["hide_adult"]),
                    "lang": self.lang, "audio_lang": self.audio_lang, "audio_langs": sorted(AUDIO_LANGS),
                    "device": self.config.get("device"),
                    "devices": [dict(d, signature=signature(d)) for d in self.config["devices"]]}

    def update_settings(self, data):
        with self.lock:
            changes = {}
            if "lang" in data:
                if data["lang"] not in LANGS:
                    raise AppError(400, "err.request")
                changes["lang"] = data["lang"]
            if "audio_lang" in data:
                if data["audio_lang"] not in AUDIO_LANGS:
                    raise AppError(400, "err.request")
                changes["audio_lang"] = data["audio_lang"]
            for name in ("hide_adult", "setup_done"):
                if name in data:
                    changes[name] = bool(data[name])
            if "device" in data:
                if data["device"] is not None and not self.device(data["device"]):
                    raise AppError(404, "device.unknown")
                changes["device"] = data["device"]
            if "dest_dir" in data:
                changes["dest_dir"] = check_folder(data["dest_dir"])
                changes["folder_lang"] = folder_language(changes["dest_dir"], changes.get("lang") or self.lang)
            self.config.update(changes)
            self.save_config()
        if "device" in changes:
            self.device_changed()

    def save_device(self, data, ident=None):
        """Adds a screen to the person's own, or changes one. The first one becomes the default."""
        with self.lock:
            mine = self.config["devices"]
            old = next((d for d in mine if d["id"] == ident), None) if ident else None
            if ident and old is None:
                raise AppError(404, "device.unknown")
            model = data.get("model") or (old or {}).get("model")
            codec = data.get("codec") or (old or {}).get("codec") or "hevc"
            if model:
                new = self.devices.from_list(model, codec)
                old = old or next((d for d in mine if d.get("model") == new["model"]), None)
            else:
                new = Devices.by_hand(ident or "own-" + secrets.token_hex(3), data.get("name"), data.get("width"),
                                      data.get("height"), codec, data.get("hdr"))
            if old is not None:
                old.update(new)
            elif len(mine) >= MAX_DEVICES:
                raise AppError(409, "device.too_many", most=MAX_DEVICES)
            else:
                mine.append(new)
            if data.get("use") or not self.device():
                self.config["device"] = new["id"]
            self.save_config()
        self.device_changed()
        return new["id"]

    def remove_device(self, ident):
        with self.lock:
            if not self.device(ident):
                raise AppError(404, "device.unknown")
            self.config["devices"] = [d for d in self.config["devices"] if d["id"] != ident]
            if self.config.get("device") == ident:
                self.config["device"] = self.config["devices"][0]["id"] if self.config["devices"] else None
            self.save_config()
        self.device_changed()

    # --- notices -----------------------------------------------------------------------------

    def notice(self, message, action=None):
        """Something that happened while nobody was looking. The page collects it and shows it for a while."""
        with self.lock:
            self.notice_seq += 1
            self.notices.append({"id": self.notice_seq, "message": message, "action": action, "at": int(time.time())})
            del self.notices[:-MAX_NOTICES]

    # --- threads --------------------------------------------------------------------------------

    def safely(self, job, *args):
        """Runs something in the background without letting an error take the thread with it."""
        try:
            return job(*args)
        except Exception:
            log("Background error: %s" % traceback.format_exc(), "ERROR")

    def start_threads(self):
        self.threads = [threading.Thread(target=job, name=job.__name__, daemon=True) for job in (
            self.download_loop, self.convert_loop, self.optimize_loop, self.schedule_loop, self.size_loop)]
        for thread in self.threads:
            thread.start()

    def schedule_loop(self):
        self.safely(self.sign_in_again)
        self.first_login.set()
        while not self.stopping.is_set():
            if self.source is not None and time.time() >= self.follow_due:
                self.follow_due = time.time() + self.FOLLOW_EVERY
                self.safely(self.follow_check)
            self.schedule_wake.wait(30)
            self.schedule_wake.clear()

    def touch(self):
        self.last_api = time.time()

    def url(self):
        """An address that opens the app in a browser, once."""
        return "http://127.0.0.1:%d/?t=%s" % (self.port, self.tickets.new())

    def is_working(self):
        with self.lock:
            return any(it["state"] in ("downloading", "converting") or
                       (it.get("opt") or {}).get("state") in ("queued", "running") for it in self.items)

    def should_exit(self):
        """Nobody has looked for a while and there is nothing left to do."""
        if self.idle_min <= 0 or time.time() - self.last_api < self.idle_min * 60:
            return False
        with self.lock:
            if any(it["state"] == "converting" or (it["state"] == "queued" and it.get("raw_ready")) or
                   (it.get("opt") or {}).get("state") in ("queued", "running") for it in self.items):
                return False
            if self.paused_all or self.source is None:
                return True
            return not any(it["state"] in ("downloading", "waiting_line", "queued") and self.is_mine(it)
                           for it in self.items)

    def shutdown(self):
        self.stopping.set()
        for event in (self.schedule_wake, self.download_wake, self.convert_wake, self.size_wake):
            event.set()
        self.abort_download("quit")
        with self.lock:
            self.conv_abort = self.conv_abort or "quit"
            if self.conv_process is not None:
                platforms.kill(self.conv_process)
        self.stop_optimizing("quit")
        self.optimize_wake.set()
        for thread in getattr(self, "threads", []):
            thread.join(5)
        self.awake.keep(False)
        with self.lock:
            for it in self.items:
                opt = it.get("opt") or {}
                if opt.get("state") == "running" and not opt.get("swap"):
                    opt.update(state="queued", run_id=None, progress=None, eta_s=None, message=None)
                if it["state"] in ("downloading", "waiting_line"):
                    it.update(state="queued", message=None)
                it.update(speed_bps=None, eta_s=None)
            self.save_queue()
            self.save_config()
            self.save_state()

    # --- payloads -----------------------------------------------------------------------------------

    def downloads_payload(self):
        with self.lock:
            plan = self.timeline()
            order = {it["key"]: n for n, it in enumerate(self.items)}

            def place(it):
                rank = RANK.get(it["state"], len(RANK))
                return (rank, -(it.get("finished_at") or 0)) if it["state"] == "done" else (rank, order[it["key"]])

            return {"paused_all": self.paused_all, "line": dict(self.line), "opt_defaults": self.opt_defaults(),
                    "left": self.time_left(plan),
                    "items": [self.public_item(it, plan) for it in sorted(self.items, key=place)]}

    def status_payload(self, since=None):
        counts = dict.fromkeys(("queued", "waiting_line", "active", "paused", "error", "done"), 0)
        active = optimizing = None
        opt = {"queued": 0, "offers": 0}
        with self.lock:
            for it in self.items:
                state, o = it["state"], it.get("opt") or {}
                if o.get("state") == "running":
                    optimizing = {"key": it["key"], "item": self.item_label(it), "progress": o.get("progress"),
                                  "eta_s": o.get("eta_s")}
                elif o.get("state") == "queued":
                    opt["queued"] += 1
                elif self.offer(it) == "offer" and it.get("path") and os.path.exists(it["path"]):
                    opt["offers"] += 1
                if state in ("downloading", "converting"):
                    counts["active"] += 1
                    if active is None or state == "downloading":
                        active = {"key": it["key"], "item": self.item_label(it), "state": state,
                                  "progress": it.get("progress")}
                else:
                    counts[state] += 1
            return {"signed_in": self.source is not None, "paused_all": self.paused_all, "active": active,
                    "counts": counts, "line": dict(self.line), "optimizing": optimizing, "opt": opt,
                    "left": self.time_left(self.timeline()),
                    "notices": [n for n in self.notices if since is None or n["id"] > since]}

    def opt_defaults(self):
        allowed = {"level": LEVELS, "audio": AUDIOS, "original": ORIGINALS}
        out = {k: v if v in allowed[k] else CONFIG_DEFAULTS["opt_" + k]
               for k, v in ((k, self.config.get("opt_" + k)) for k in allowed)}
        if not self.trash:
            out["original"] = "keep"
        return out


# ---------------------------------------------------------------------------

def _version():
    from . import __version__
    return __version__


def check_folder(path) -> str:
    """The folder, once we know that files can be saved in it."""
    path = os.path.expanduser(to_str(path))
    if not os.path.isabs(path):
        raise AppError(400, "folder.not_absolute")
    path = os.path.normpath(path)
    if not os.path.isdir(path):
        raise AppError(404, "folder.missing")
    probe = os.path.join(path, ".iptv-downloader-%s" % secrets.token_hex(4))
    try:
        with open(probe, "w"):
            pass
    except OSError:
        raise AppError(403, "folder.read_only")
    unlink(probe)
    return path


def folder_language(path, lang) -> str:
    """The language of the folders inside: the one already in use there or, in an empty place, the app's."""
    there = [k for k, words in names.FOLDERS.items() if os.path.isdir(os.path.join(path, words[0]))]
    return there[0] if len(there) == 1 else lang


def browse(path=None) -> dict:
    """Folders inside a folder, for the picker. Without a path, only the starting points."""
    places = [{"key": key, "name": os.path.basename(p.rstrip("\\/")) or p, "path": p} for key, p in platforms.places()]
    if not path:
        return {"path": None, "parent": None, "folders": [], "places": places, "writable": False}
    path = os.path.normpath(os.path.expanduser(to_str(path)))
    if not os.path.isabs(path) or not os.path.isdir(path):
        raise AppError(404, "folder.missing")
    try:
        found = sorted((e.name for e in os.scandir(path) if not platforms.is_hidden(e) and e.is_dir()),
                       key=lambda n: n.lower())
    except OSError:
        raise AppError(403, "folder.no_access")
    parent = os.path.dirname(path)
    return {"path": path, "parent": None if parent == path else parent, "places": places,
            "folders": [{"name": platforms.shown_name(n), "path": os.path.join(path, n)} for n in found],
            "writable": os.access(path, os.W_OK)}


def make_folder(parent, name) -> str:
    name = names.file_name(name, "")
    parent = os.path.normpath(os.path.expanduser(to_str(parent)))
    if not name:
        raise AppError(400, "folder.no_name")
    if not os.path.isabs(parent) or not os.path.isdir(parent):
        raise AppError(404, "folder.missing")
    path = os.path.join(parent, name)
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        raise AppError(403, "folder.read_only")
    return path
