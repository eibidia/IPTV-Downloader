"""Helpers every module uses: text and numbers, messages, JSON files, the log and the filter that keeps secrets out."""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
import urllib.parse

# ---------------------------------------------------------------------------
# Text and numbers. Providers send numbers as text, text as numbers and nulls anywhere.
# ---------------------------------------------------------------------------

_SURROGATES = re.compile("[\ud800-\udfff]")


def clean_text(value) -> str:
    """Text that can always be written as UTF-8. Some catalogues carry half an emoji."""
    text = str(value)
    try:
        text.encode("utf-8")
        return text
    except UnicodeEncodeError:
        return _SURROGATES.sub("\ufffd", text)


def to_str(value) -> str:
    return "" if value is None else clean_text(value).strip()


def to_int(value, default=None):
    if value is None:
        return default
    if isinstance(value, (bool, int)):
        return int(value)
    if isinstance(value, float):
        return int(value) if value == value and abs(value) != float("inf") else default
    text = str(value).strip()
    if re.match(r"^-?\d+(\.\d+)?$", text):
        try:
            return int(float(text)) if "." in text else int(text)
        except (ValueError, OverflowError):
            return default
    return default


def to_float(value, default=None):
    if value is None or isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return default if number != number or abs(number) == float("inf") else number


# ---------------------------------------------------------------------------
# Messages and errors
# ---------------------------------------------------------------------------

def msg(key, /, **args) -> dict:
    """Something to tell the user. The server never writes sentences: it sends the key of a text in
    web/locales/*.json and the values that fill its gaps, and the page puts them in the user's language."""
    return {"id": key, "args": args}


class AppError(Exception):
    """An error with an HTTP status and a message for the user."""

    def __init__(self, status, key, /, **args):
        Exception.__init__(self, key)
        self.status = status
        self.message = msg(key, **args)

    @classmethod
    def of(cls, status, message):
        """The same error, from a message that already exists."""
        error = cls(status, message["id"])
        error.message = message
        return error


class LoginError(AppError):
    pass


class FetchError(Exception):
    """A request that failed. `str(e)` goes to the log; `message` is for the user, when there is something precise."""

    def __init__(self, detail, status=None, message=None):
        Exception.__init__(self, detail)
        self.status = status
        self.message = message


# ---------------------------------------------------------------------------
# Secrets
# ---------------------------------------------------------------------------

_secrets = set()
_secrets_lock = threading.Lock()
_PATH_CREDENTIALS = re.compile(r"(/(?:movie|series|live|timeshift)/)[^/\s?#]+/[^/\s?#]+/")
_QUERY_CREDENTIALS = re.compile(r"(?i)\b(username|user|password|pass|pwd|token|key|auth|mac)=[^&\s\"'#]*")
_SESSION_TOKEN = re.compile(r"([?&]t=)[0-9a-fA-F]{16,}")


def register_secret(value):
    """From now on this value never reaches the log, however it is written in a URL."""
    value = to_str(value)
    if len(value) >= 3:
        with _secrets_lock:
            _secrets.add(value)


def redact(text) -> str:
    text = "" if text is None else str(text)
    with _secrets_lock:
        known = set(_secrets)
    variants = set()
    for secret in known:
        variants.update({secret, urllib.parse.quote(secret, safe=""), urllib.parse.quote_plus(secret),
                         urllib.parse.quote(secret), secret.encode("utf-8", "replace").hex()})
    for variant in sorted(variants, key=len, reverse=True):
        text = text.replace(variant, "***")
    text = _PATH_CREDENTIALS.sub(r"\1***/***/", text)
    text = _QUERY_CREDENTIALS.sub(r"\1=***", text)
    return _SESSION_TOKEN.sub(r"\1***", text)


# ---------------------------------------------------------------------------
# Log
# ---------------------------------------------------------------------------

class Logger:
    """One text file next to the settings. People attach it to bug reports, so it holds no server, no user, no
    password and no titles: everything goes through redact(), and the code logs item keys instead of names."""

    MAX_BYTES = 1024 * 1024

    def __init__(self):
        self.path = None
        self.lock = threading.Lock()

    def open(self, data_dir):
        self.path = os.path.join(data_dir, "log.txt")

    def __call__(self, text, level="INFO"):
        line = "%s %s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), level, clean_text(redact(text)))
        if not self.path:
            sys.stderr.write(line)
            return
        with self.lock:
            try:
                if os.path.exists(self.path) and os.path.getsize(self.path) > self.MAX_BYTES:
                    os.replace(self.path, os.path.join(os.path.dirname(self.path), "log.1.txt"))
                fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                with os.fdopen(fd, "a", encoding="utf-8", errors="replace") as f:
                    f.write(line)
            except (OSError, ValueError):
                pass


log = Logger()


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

_json_lock = threading.Lock()


def json_bytes(data) -> bytes:
    try:
        return json.dumps(data, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        return json.dumps(data, ensure_ascii=True).encode("ascii")


def write_json(path, data):
    """Writes the whole file or nothing: a power cut never leaves half a queue."""
    payload = json_bytes(data)
    with _json_lock:
        tmp = "%s.%d.tmp" % (path, os.getpid())
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(payload)
            os.replace(tmp, path)
        except BaseException:
            unlink(tmp)
            raise


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def unlink(path):
    try:
        os.remove(path)
    except OSError:
        pass


def file_size(path):
    try:
        return os.stat(path).st_size
    except OSError:
        return None


def fmt_size(n) -> str:
    """For the log. On screen, the page writes sizes in the user's language."""
    n = max(0.0, to_float(n, 0.0) or 0.0)
    return "%.1f GB" % (n / 1e9) if n >= 1e9 else "%d MB" % max(1, round(n / 1e6))
