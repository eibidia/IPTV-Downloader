"""Signing in and out, and the state of the provider's line."""
from __future__ import annotations

import hashlib
import time

from .common import AppError, LoginError, log, register_secret, to_str
from .net import Client
from .sources import connect


class Session:
    def sign_in(self, kind, server, username="", password="", user_agent="", insecure=False):
        register_secret(password)
        client = Client(user_agent, insecure)
        with self.login_lock:
            source, account = connect(client, kind, server, username, password)
            with self.lock:
                self.client, self.source, self.account = client, source, account
                self.session_error = None
                # A playlist link carries the password inside: the settings only keep its host.
                self.config["provider"] = {
                    "kind": source.kind, "server": source.server, "username": source.username,
                    "user_agent": to_str(user_agent), "insecure": bool(insecure)}
                self._note_line(account)
                self.save_config()
            secret = source.password if source.kind == "xtream" else source.link
            self.remembered = self.secrets.set(self.secret_name(), secret)
            log("Signed in (%s)" % source.kind)
        self.follow_due = 0.0
        self.wake_all()

    def sign_in_again(self):
        """With the account of the last time, when the app opens."""
        provider = self.config.get("provider")
        if not isinstance(provider, dict) or not provider.get("kind"):
            return
        secret = self.secrets.get(self.secret_name())
        if not secret:
            return
        playlist = provider["kind"] == "m3u"
        try:
            self.sign_in(provider["kind"], secret if playlist else provider.get("server"),
                         "" if playlist else to_str(provider.get("username")), "" if playlist else secret,
                         provider.get("user_agent"), provider.get("insecure"))
        except LoginError as e:
            with self.lock:
                self.session_error = e.message
            log("Could not sign in again: %s" % e, "WARN")

    def sign_out(self):
        with self.lock:
            name = self.secret_name()
            self.source = self.account = self.session_error = None
            self.catalog.clear()
            self.release_line()
        self.abort_download("sign out")
        self.secrets.delete(name)
        log("Signed out")

    def secret_name(self):
        provider = self.config.get("provider") or {}
        return "playlist" if provider.get("kind") == "m3u" else to_str(provider.get("username"))

    def need_source(self):
        source = self.source
        if source is None:
            raise AppError(401, "err.signed_out")
        return source

    # --- whose titles these are ---------------------------------------------------------------

    def owner_tag(self):
        """Six letters that tell one account from another. They go in the key of every title: number 123 of one
        provider is not number 123 of the next. The server is left out because providers change it often."""
        if self.source is None:
            return None
        who = self.source.username or self.source.owner
        return hashlib.sha256(("%s|%s" % (self.source.kind, who)).encode("utf-8", "replace")).hexdigest()[:6]

    def is_mine(self, it):
        return it["key"].rsplit("-", 1)[-1] == self.owner_tag()

    # --- the line --------------------------------------------------------------------------------

    def _note_line(self, account):
        most, active = account["max_connections"], account["active_cons"]
        self.line = {"max_connections": most, "active_cons": active, "busy": bool(most and active >= most),
                     "checked_at": int(time.time())}

    def check_line(self, source):
        """«free», «busy», «unknown» (the panel does not answer: the download is tried anyway) or a LoginError."""
        if not source.has_line:
            return "free"
        just_ended = time.time() - self.dl_ended < 30       # panels take a while to notice that a download ended
        for attempt in range(4):
            try:
                account = source.account()
            except LoginError as e:
                return "unknown" if e.status == 502 else e
            with self.lock:
                if self.source is source:
                    self.account = account
                    self._note_line(account)
            most = account["max_connections"]
            if not most or account["active_cons"] < most:
                return "free"
            if not just_ended or attempt == 3:
                return "busy"
            if self.dl_stop.wait(10 * self.retry_scale):
                return "unknown"

    def wake_all(self):
        for event in (self.schedule_wake, self.download_wake, self.convert_wake, self.size_wake):
            event.set()
