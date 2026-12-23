"""The local web server: hands the page to the browser and answers what the page asks. It only listens on 127.0.0.1."""
from __future__ import annotations

import collections
import hmac
import http.server
import json
import os
import re
import socket
import socketserver
import threading
import traceback
import urllib.parse

from . import __version__, platforms
from .app import browse, make_folder
from .common import AppError, clean_text, json_bytes, log, msg, to_int, to_str
from .sources import is_adult

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
COOKIE = "iptvd_session"
HEADER = "X-IPTVD"
MAX_BODY = 64 * 1024
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' http: https: data:; connect-src 'self'; "
       "manifest-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml",
        ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8", ".png": "image/png"}
ITEM = re.compile(r"^/api/downloads/((?:movie|episode)-\d+-[0-9a-f]{6})/([a-z-]+)$")
DEVICE = re.compile(r"^/api/devices/([a-z0-9-]+)/remove$")
SERIES = re.compile(r"^/api/series/(\d+)$")
# Shown to a tab that has no permission, for instance one left open since the day before.
CLOSED = {
    "en": ("IPTV Downloader is not open in this tab", "Open it again from its icon or with the same command as before."),
    "es": ("IPTV Downloader no está abierto en esta pestaña",
           "Vuelve a abrirlo desde su icono o con el mismo comando de antes."),
}
CLOSED_PAGE = """<!doctype html><html lang="%s"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>IPTV Downloader</title><style>body{font:18px/1.5 system-ui,sans-serif;margin:20vh auto 0;max-width:30em;
padding:0 24px;color:#141414;background:#f2f2f2}h1{font-size:28px;line-height:1.2;margin:0 0 12px}p{margin:0}
@media(prefers-color-scheme:dark){body{color:#f2f2f2;background:#000}}</style><h1>%s</h1><p>%s</p></html>"""


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "IPTVDownloader/" + __version__
    sys_version = ""
    app = None

    def log_message(self, *args):
        pass

    def log_error(self, text, *args):
        log("HTTP: " + text % args, "WARN")

    # --- answers ---------------------------------------------------------------------------

    def _send(self, status, body, mime, csp=CSP, headers=()):
        self.send_response(status)
        for name, value in (("Content-Type", mime), ("Content-Length", str(len(body))),
                            ("Content-Security-Policy", csp), ("X-Content-Type-Options", "nosniff"),
                            ("Referrer-Policy", "no-referrer"), ("Cache-Control", "no-store")) + tuple(headers):
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, data, status=200):
        self._send(status, json_bytes(data), MIME[".json"])

    def _text(self, status, text):
        self._send(status, text.encode("utf-8"), "text/plain; charset=utf-8")

    def _closed(self):
        lang = to_str(self.headers.get("Accept-Language")).lower()[:2]
        lang = lang if lang in CLOSED else "en"
        self._send(401, (CLOSED_PAGE % ((lang,) + CLOSED[lang])).encode("utf-8"), MIME[".html"],
                   "default-src 'none'; style-src 'unsafe-inline'")

    # --- requests ---------------------------------------------------------------------------

    def do_GET(self):
        try:
            self._handle()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, socket.timeout):
            pass
        except AppError as e:
            self._json({"error": e.message}, e.status)
        except Exception:
            log("%s %s: %s" % (self.command, self.path.partition("?")[0], traceback.format_exc()), "ERROR")
            try:
                self._json({"error": msg("err.internal")}, 500)
            except OSError:
                pass

    do_HEAD = do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_GET

    def _has_cookie(self):
        for part in to_str(self.headers.get("Cookie")).split(";"):
            name, _, value = part.strip().partition("=")
            if name == COOKIE and hmac.compare_digest(value.encode("utf-8", "replace"), self.app.token.encode()):
                return True
        return False

    def _handle(self):
        # Another web page cannot get in by pretending to be this one: neither with a name of its own that points
        # here (Host), nor from its own scripts (Origin, a cookie that does not travel between sites and a header).
        port = self.app.port
        hosts = ("127.0.0.1:%d" % port, "localhost:%d" % port)
        origin = self.headers.get("Origin")
        if self.headers.get("Host") not in hosts or (origin is not None and origin not in
                                                     ["http://" + h for h in hosts]):
            return self._text(403, "Forbidden")
        url = urllib.parse.urlsplit(self.path)
        query = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        reading = self.command in ("GET", "HEAD")
        if reading and url.path == "/" and "t" in query:
            fresh = self.app.tickets.use(query["t"])
            if fresh or self._has_cookie():
                cookie = [("Set-Cookie", "%s=%s; HttpOnly; SameSite=Strict; Path=/" % (COOKIE, self.app.token))]
                return self._send(302, b"", MIME[".html"], headers=[("Location", "/")] + (cookie if fresh else []))
        api = url.path.startswith("/api/")
        if not self._has_cookie():
            return self._json({"error": msg("err.reopen")}, 401) if api else self._closed()
        if api:
            self.app.touch()
            if self.headers.get(HEADER) != "1":
                raise AppError(403, "err.request")
            if reading:
                return self._json(self._read(url.path, query))
            if self.command == "POST":
                return self._json(self._write(url.path, self._body()))
        elif reading:
            return self._file(url.path)
        self._text(405, "Method not allowed")

    def _file(self, path):
        relative = urllib.parse.unquote(path).lstrip("/").replace("\x00", "?") or "index.html"
        full = os.path.realpath(os.path.join(WEB, relative))
        mime = MIME.get(os.path.splitext(full)[1])
        if not full.startswith(os.path.realpath(WEB) + os.sep) or not mime or not os.path.isfile(full):
            return self._text(404, "Not found")
        with open(full, "rb") as f:
            self._send(200, f.read(), mime)

    def _body(self):
        length = to_int(self.headers.get("Content-Length"), 0) or 0
        if length > MAX_BODY:
            self.close_connection = True
            raise AppError(413, "err.request")
        raw = self.rfile.read(length) if length > 0 else b""
        try:
            data = json.loads(raw.decode("utf-8")) if raw.strip() else {}
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise AppError(400, "err.request")
        return data

    # --- GET ----------------------------------------------------------------------------------

    def _read(self, path, query):
        app, refresh = self.app, query.get("refresh") == "1"
        if path == "/api/ping":
            return {"ok": True, "url": app.url()}
        if path == "/api/session":
            app.first_login.wait(40)
            return app.session_payload()
        if path == "/api/settings":
            return app.settings_payload()
        if path == "/api/devices":
            return {"groups": app.devices.groups}
        if path == "/api/folders":
            return browse(query.get("path"))
        if path == "/api/downloads":
            return app.downloads_payload()
        if path == "/api/status":
            return app.status_payload(to_int(query.get("since")))
        if path == "/api/categories" and query.get("type") in ("movies", "series"):
            return self._categories(query["type"])
        if path in ("/api/movies", "/api/series"):
            return self._titles(path[5:], refresh)
        m = SERIES.match(path)
        if m:
            return self._series(int(m.group(1)), refresh)
        raise AppError(404, "err.request")

    def _hidden(self, kind):
        return self.app.adult_categories(kind) if self.app.config["hide_adult"] else set()

    def _categories(self, kind):
        count = collections.Counter(t["category_id"] for t in self.app.titles(kind)["data"])
        hide = self.app.config["hide_adult"]
        return {"items": [dict(c, count=count[c["id"]]) for c in self.app.categories(kind)["data"]
                          if not (hide and is_adult(c["name"]))]}

    def _titles(self, kind, refresh):
        app = self.app
        entry, hidden = app.titles(kind, refresh), self._hidden(kind)
        date, since = "added" if kind == "movies" else "last_modified", app.config.get("previous_visit") or 0
        states, tag, items = app.title_states(), app.owner_tag(), []
        for title in entry["data"]:
            if title["category_id"] in hidden:
                continue
            item = dict(title, is_new=title[date] > since)
            if kind == "movies":
                item["state"] = states.get("movie-%d-%s" % (title["id"], tag))
            else:
                item["followed"] = app.is_followed(title["id"])
            items.append(item)
        items.sort(key=lambda t: t[date], reverse=True)         # equal dates keep the provider's order
        if refresh and kind == "series":
            threading.Thread(target=app.safely, args=(app.follow_check,), daemon=True).start()
        return {"updated_at": entry["fetched_at"], "previous_visit": since, "items": items}

    def _series(self, series_id, refresh):
        app = self.app
        info, states = app.series_info(series_id, refresh), app.title_states()
        return dict(info, followed=app.is_followed(series_id), seasons=[
            dict(s, episodes=[dict(ep, state=states.get(app.item_key("episode", ep["id"]))) for ep in s["episodes"]])
            for s in info["seasons"]])

    # --- POST ----------------------------------------------------------------------------------

    def _write(self, path, body):
        app = self.app
        if path == "/api/sign-in":
            return self._sign_in(body)
        if path == "/api/sign-out":
            app.sign_out()
            return app.session_payload()
        if path == "/api/settings":
            app.update_settings(body)
            return app.settings_payload()
        if path == "/api/folders":
            return {"path": make_folder(body.get("parent"), body.get("name"))}
        if path == "/api/open-folder":
            return self._open_folder()
        if path == "/api/devices":
            ident = app.save_device(body, body.get("id"))
            return dict(app.settings_payload(), saved=ident)
        m = DEVICE.match(path)
        if m:
            app.remove_device(m.group(1))
            return app.settings_payload()
        if path == "/api/follow":
            app.follow(_number(body.get("series_id")), bool(body.get("follow")))
            return {"followed": app.is_followed(body.get("series_id"))}
        if path == "/api/follow/check":
            app.need_source()
            return {"new_episodes": app.follow_check()}
        if path in ("/api/queue", "/api/queue/season"):
            if not app.dest_dir():
                raise AppError(409, "folder.none")
            entries, skipped = self._season(body) if path.endswith("season") else self._entries(body)
            added, there, keys = app.enqueue(entries)
            return {"added": added, "skipped": skipped + there, "keys": keys}
        if path in ("/api/queue/pause", "/api/queue/resume"):
            app.pause_all(path.endswith("pause"))
            return {"paused_all": app.paused_all}
        if path == "/api/optimize":
            return app.request_optimize(body.get("keys"), body.get("device"), body.get("level"), body.get("audio"),
                                        body.get("original"))
        if path == "/api/measure":
            app.request_measure(to_str(body.get("key")), body.get("device"))
            return {"ok": True}
        m = ITEM.match(path)
        if m:
            app.item_action(m.group(1), m.group(2))
            return {"ok": True}
        if path == "/api/quit":
            threading.Timer(0.3, app.stopping.set).start()
            return {"ok": True}
        raise AppError(404, "err.request")

    def _sign_in(self, body):
        app = self.app
        kind = "m3u" if body.get("kind") == "m3u" else "xtream"
        password = body.get("password")
        password = clean_text(password) if isinstance(password, str) else ""
        server, username = to_str(body.get("server")), to_str(body.get("username"))
        before = app.config.get("provider") or {}
        if not (password or (kind == "m3u" and "/" in server)) and before.get("kind") == kind and \
                before.get("username") == username and before.get("server") == server:
            # Nothing but the password is missing, and the system still has it.
            stored = app.secrets.get(app.secret_name()) or ""
            server, password = (stored or server, "") if kind == "m3u" else (server, stored)
        app.sign_in(kind, server, username, password, body.get("user_agent"), bool(body.get("insecure")))
        return app.session_payload()

    def _open_folder(self):
        dest = self.app.dest_dir()
        if not dest or not os.path.isdir(dest):
            raise AppError(404, "folder.missing")
        try:
            platforms.open_folder(dest)
        except OSError:
            raise AppError(500, "err.cannot_open")
        return {"ok": True}

    def _season(self, body):
        info, season = self.app.series_info(_number(body.get("series_id"))), _number(body.get("season"))
        episodes = [ep for s in info["seasons"] if s["season"] == season for ep in s["episodes"]]
        if not episodes:
            raise AppError(404, "err.no_season")
        return [self.app.episode_entry(info, ep) for ep in episodes], 0

    def _entries(self, body):
        """The titles asked for, looked up in the catalogue: the page only sends their numbers."""
        app, wanted = self.app, body.get("items")
        if not isinstance(wanted, list) or not all(isinstance(w, dict) for w in wanted):
            raise AppError(400, "err.request")
        entries, movies = [], None
        for w in wanted:
            ident = _number(w.get("id"))
            if w.get("kind") == "movie":
                if movies is None:
                    movies = {m["id"]: m for m in app.titles("movies")["data"]}
                if ident in movies:
                    entries.append(app.movie_entry(movies[ident]))
                continue
            for refresh in (False, True):               # it may be newer than the list there is
                info = app.series_info(_number(w.get("series_id")), refresh)
                found = [ep for s in info["seasons"] for ep in s["episodes"] if ep["id"] == ident]
                if found:
                    entries.append(app.episode_entry(info, found[0]))
                    break
        return entries, len(wanted) - len(entries)


def _number(value) -> int:
    number = to_int(value)
    if number is None:
        raise AppError(400, "err.request")
    return number


class Server(socketserver.ThreadingTCPServer):
    """The one in http.server asks the network for the name of this computer before it starts. Nothing here uses it,
    and on some networks the answer takes half a minute."""
    daemon_threads = True
    request_queue_size = 128        # a page asks for all its modules at once, and with the usual 5 some are turned away


def serve(app, port=0):
    """Starts answering on 127.0.0.1 and returns the server, for whoever has to close it."""
    httpd = Server(("127.0.0.1", port), type("AppHandler", (Handler,), {"app": app}))
    app.port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.25}, name="http", daemon=True).start()
    return httpd
