"""HTTP: what the provider answers, and the download engine (resuming, redirects, busy lines)."""
from __future__ import annotations

import gzip
import http.client
import json
import os
import re
import socket
import ssl
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
import zlib

from .common import FetchError, msg, redact, to_int, to_str, unlink

# Some panels turn away programs they do not know, so requests look like a browser's. It can be changed when signing in.
USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
              "(KHTML, like Gecko) Version/27.2 Safari/605.1.15")
MAX_PACKED = 64 * 1024 * 1024
MAX_JSON = 256 * 1024 * 1024
MAX_PLAYLIST = 512 * 1024 * 1024
CHUNK = 1 << 20
MIN_VIDEO_BYTES = 1000 * 1000       # below 1 MB it is an error page
CONNECT_TIMEOUT = 20
READ_TIMEOUT = 60


def tls_context(insecure=False):
    context = ssl.create_default_context()
    if insecure:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    elif sys.platform == "darwin" and not context.get_ca_certs() and os.path.exists("/etc/ssl/cert.pem"):
        context.load_verify_locations("/etc/ssl/cert.pem")      # python.org builds come without certificates
    return context


def _is_certificate_error(error) -> bool:
    return isinstance(error, ssl.SSLCertVerificationError) or \
        isinstance(getattr(error, "reason", None), ssl.SSLCertVerificationError)


def _read_limited(response, limit) -> bytes:
    parts, total = [], 0
    while True:
        chunk = response.read(min(CHUNK, limit + 1 - total))
        if not chunk:
            return b"".join(parts)
        parts.append(chunk)
        total += len(chunk)
        if total > limit:
            raise FetchError("answer over %d bytes" % limit, message=msg("err.too_big"))


def _gunzip_limited(raw, limit) -> bytes:
    unpacker = zlib.decompressobj(16 + zlib.MAX_WBITS)
    out = unpacker.decompress(raw, limit)
    if unpacker.unconsumed_tail:
        raise FetchError("gzip over %d bytes" % limit, message=msg("err.too_big"))
    out += unpacker.flush()
    if len(out) > limit:
        raise FetchError("gzip over %d bytes" % limit, message=msg("err.too_big"))
    return out


class Client:
    """The two choices that belong to a provider: how the app introduces itself and whether its certificate counts."""

    def __init__(self, user_agent=None, insecure=False):
        self.user_agent = to_str(user_agent) or USER_AGENT
        self.insecure = bool(insecure)
        self._opener = None

    def _open(self, url, accept, timeout):
        if self._opener is None:
            self._opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({}),
                urllib.request.HTTPSHandler(context=tls_context(self.insecure)))
        request = urllib.request.Request(url, headers={
            "User-Agent": self.user_agent, "Accept": accept, "Accept-Encoding": "gzip"})
        try:
            return self._opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as e:
            e.close()
            raise FetchError("HTTP %d" % e.code, e.code)

    def get_json(self, url, timeout=30):
        try:
            with self._open(url, "application/json, text/plain, */*", timeout) as r:
                packed = to_str(r.headers.get("Content-Encoding")).lower() == "gzip"
                raw = _read_limited(r, MAX_PACKED if packed else MAX_JSON)
                if packed:
                    raw = _gunzip_limited(raw, MAX_JSON)
        except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError, EOFError, zlib.error) as e:
            raise FetchError(redact(e), message=msg("err.certificate") if _is_certificate_error(e) else None)
        try:
            return json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            raise FetchError("the answer is not JSON", 200)

    def lines(self, url, timeout=60, limit=MAX_PLAYLIST):
        """The lines of a playlist, one by one: some weigh over a hundred megabytes."""
        total = 0
        try:
            with self._open(url, "*/*", timeout) as r:
                packed = to_str(r.headers.get("Content-Encoding")).lower() == "gzip"
                for line in gzip.GzipFile(fileobj=r) if packed else r:
                    total += len(line)
                    if total > limit:
                        raise FetchError("playlist over %d bytes" % limit, message=msg("err.too_big"))
                    yield line.decode("utf-8", "replace").rstrip("\r\n")
        except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError, EOFError, zlib.error) as e:
            raise FetchError(redact(e), message=msg("err.certificate") if _is_certificate_error(e) else None)

    def download(self, url, part_path, **kwargs):
        return download_once(self, url, part_path, **kwargs)


class Holder:
    """Keeps the connection of the running download, so another thread can cut it."""

    def __init__(self):
        self.lock = threading.Lock()
        self.connection = None

    def set(self, connection):
        with self.lock:
            self.connection = connection

    def abort(self):
        with self.lock:
            sock = getattr(self.connection, "sock", None)
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


class Outcome:
    """How one download attempt ended. kind: complete, retry, busy, error or aborted."""

    def __init__(self, kind, reason="", message=None, done=0, total=None, status=None, progressed=False):
        self.kind = kind
        self.reason = reason            # for the log
        self.message = message          # for the user
        self.done = done
        self.total = total
        self.status = status
        self.progressed = progressed

    def __repr__(self):
        return "Outcome(%s, %s, done=%s, total=%s, status=%s)" % (
            self.kind, self.reason, self.done, self.total, self.status)


def _follow(client, url, headers, holder, connect_timeout, read_timeout):
    """GET following redirects by hand: the panel sends each download to another server, and Range has to survive."""
    for _ in range(10):
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname or ""
        if parts.scheme == "https":
            connection = http.client.HTTPSConnection(host, parts.port or 443, timeout=connect_timeout,
                                                     context=tls_context(client.insecure))
        elif parts.scheme == "http":
            connection = http.client.HTTPConnection(host, parts.port or 80, timeout=connect_timeout)
        else:
            raise http.client.HTTPException("unsupported scheme")
        if holder is not None:
            holder.set(connection)
        connection.connect()
        connection.sock.settimeout(read_timeout)
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        connection.request("GET", urllib.parse.quote(path, safe="/%?&=+:@!$'()*,;~#[]"), headers=headers)
        response = connection.getresponse()
        if response.status not in (301, 302, 303, 307, 308):
            return connection, response
        target = response.getheader("Location")
        _safe_read(response, 65536)
        connection.close()
        if not target:
            raise http.client.HTTPException("redirect without a target")
        url = urllib.parse.urljoin(url, target)
    raise http.client.HTTPException("too many redirects")


def _content_range(value):
    """(start, end, total) of a Content-Range header; None where it does not say."""
    m = re.match(r"^\s*bytes\s+(\d+)-(\d+)/(\d+|\*)\s*$", value or "")
    if m:
        return int(m.group(1)), int(m.group(2)), None if m.group(3) == "*" else int(m.group(3))
    m = re.match(r"^\s*bytes\s+\*/(\d+)\s*$", value or "")
    return (None, None, int(m.group(1))) if m else None


_BUSY = re.compile(r"(?i)max(?:imum)?[\s_-]*(?:number\s+of\s+)?connections?|connections?[\s_-]*limit"
                   r"|too\s+many\s+connections?|max_connections")


def _says_busy(body: bytes) -> bool:
    """Only the exact phrases of a busy line: «max» on its own also appears in any style sheet."""
    return bool(_BUSY.search(body.decode("utf-8", "replace")))


def _is_text(body: bytes) -> bool:
    """HTML, JSON or a message, and not the start of a video."""
    if not body:
        return True
    if b"\x00" in body[:4096]:
        return False
    head = body[:65536]
    try:
        head.decode("utf-8")
        return True
    except UnicodeDecodeError as e:
        return e.start >= len(head) - 3         # a letter cut in half at the end does not count


def _safe_read(response, n) -> bytes:
    try:
        return response.read(n) or b""
    except (OSError, http.client.HTTPException, ValueError):
        return b""


def download_once(client, url, part_path, known_total=None, stop=None, holder=None, on_progress=None,
                  connect_timeout=CONNECT_TIMEOUT, read_timeout=READ_TIMEOUT) -> Outcome:
    """One attempt at downloading to part_path, going on from what is already there."""
    def stopped():
        return stop is not None and stop.is_set()

    for _ in range(3):
        size = os.path.getsize(part_path) if os.path.exists(part_path) else 0
        headers = {"User-Agent": client.user_agent, "Accept": "*/*", "Connection": "close"}
        if size > 0:
            headers["Range"] = "bytes=%d-" % size
        connection = None
        try:
            try:
                connection, response = _follow(client, url, headers, holder, connect_timeout, read_timeout)
            except (OSError, http.client.HTTPException, ValueError) as e:
                if stopped():
                    return Outcome("aborted", done=size)
                if _is_certificate_error(e):
                    return Outcome("error", "certificate", msg("err.certificate"), done=size)
                return Outcome("retry", "no connection: %s" % redact(e), done=size)
            if stopped():
                return Outcome("aborted", done=size)
            status = response.status
            kind = to_str(response.getheader("Content-Type")).lower()
            length = to_int(response.getheader("Content-Length"))

            if status == 416:
                ranges = _content_range(response.getheader("Content-Range"))
                total = (ranges[2] if ranges else None) or known_total
                if size > 0 and total and size == total:
                    return Outcome("complete", done=size, total=total, status=status)
                unlink(part_path)
                continue
            if status == 401:
                return Outcome("error", "HTTP 401", msg("download.unauthorized"), done=size, status=status)
            if status == 404:
                return Outcome("error", "HTTP 404", msg("download.gone"), done=size, status=status)
            if status in (403, 429, 458, 509):
                return Outcome("busy", "HTTP %d" % status, done=size, status=status)
            if status >= 500:
                return Outcome("retry", "HTTP %d" % status, done=size, status=status)
            if status not in (200, 206):
                if _says_busy(_safe_read(response, 65536)):
                    return Outcome("busy", "HTTP %d" % status, done=size, status=status)
                return Outcome("error", "HTTP %d" % status, msg("download.http", status=status), done=size, status=status)

            texty = "text/" in kind or "json" in kind
            if status == 206:
                ranges = _content_range(response.getheader("Content-Range"))
                if not ranges or ranges[0] != size:
                    unlink(part_path)
                    continue
                if texty:
                    if _says_busy(_safe_read(response, MIN_VIDEO_BYTES)):
                        return Outcome("busy", "text", done=size, status=status)
                    return Outcome("error", "text", msg("download.page"), done=size, status=status)
                offset, total, mode = size, ranges[2] or known_total, "ab"
            else:
                if texty or (length is not None and length < MIN_VIDEO_BYTES):
                    body = _safe_read(response, MIN_VIDEO_BYTES)
                    if texty or _is_text(body) or (length is not None and len(body) < length):
                        if _says_busy(body):
                            return Outcome("busy", "text", done=0, status=status)
                        return Outcome("error", "page", msg("download.page"), done=0, status=status)
                    with open(part_path, "wb") as f:
                        f.write(body)
                    if on_progress is not None:
                        on_progress(len(body), length)
                    return Outcome("complete", done=len(body), total=length, status=status, progressed=True)
                offset, total, mode = 0, length, "wb"

            done, progressed = offset, False
            with open(part_path, mode) as f:
                while True:
                    if stopped():
                        return Outcome("aborted", done=done, total=total, status=status, progressed=progressed)
                    try:
                        chunk = response.read1(CHUNK)
                    except (OSError, http.client.HTTPException, ValueError) as e:
                        f.flush()
                        if stopped():
                            return Outcome("aborted", done=done, total=total, status=status)
                        return Outcome("retry", "cut: %s" % redact(e), done=done, total=total, status=status,
                                       progressed=progressed)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    progressed = True
                    if on_progress is not None:
                        on_progress(done, total)
            if stopped():
                return Outcome("aborted", done=done, total=total, status=status)
            if total is not None and done < total:
                return Outcome("retry", "cut halfway", done=done, total=total, status=status, progressed=progressed)
            if total is not None and done > total:
                unlink(part_path)
                return Outcome("retry", "unexpected size", done=0, total=total, status=status)
            if total is None and done < MIN_VIDEO_BYTES:
                with open(part_path, "rb") as f:
                    head = f.read(MIN_VIDEO_BYTES)
                if _is_text(head):
                    unlink(part_path)
                    if _says_busy(head):
                        return Outcome("busy", "text", done=0, status=status)
                    return Outcome("error", "too small", msg("download.page"), done=0, status=status)
            return Outcome("complete", done=done, total=done if total is None else total, status=status,
                           progressed=progressed)
        finally:
            if connection is not None:
                connection.close()
            if holder is not None:
                holder.set(None)
    return Outcome("retry", "the server does not honour resuming")
