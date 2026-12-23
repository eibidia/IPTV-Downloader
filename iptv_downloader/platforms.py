"""Everything that changes between macOS, Windows and Linux: folders, processes, passwords, the trash and staying awake."""
from __future__ import annotations

import collections
import os
import platform
import re
import shutil
import string
import subprocess
import sys
import threading
import webbrowser

from . import APP_NAME
from .common import clean_text, log, redact

MAC = sys.platform == "darwin"
WINDOWS = os.name == "nt"
HOME = os.path.expanduser("~")

if WINDOWS:
    import ctypes
    import locale
    import msvcrt
    from ctypes import wintypes
else:
    import fcntl


def language() -> str:
    """The language this computer is in: «es» if it says «es_ES.UTF-8». Empty if it does not say."""
    found = next(filter(None, map(os.environ.get, ("LC_ALL", "LC_MESSAGES", "LANG"))), "")
    if WINDOWS and not found:
        found = locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(), "")
    if MAC and not found:
        found = output(["defaults", "read", "-g", "AppleLanguages"]).decode("ascii", "ignore").strip(' (\n"')
    return found[:2].lower()


# ---------------------------------------------------------------------------
# Folders
# ---------------------------------------------------------------------------

def data_folder() -> str:
    """Settings, queue and half-done downloads."""
    if MAC:
        return os.path.join(HOME, "Library", "Application Support", APP_NAME)
    if WINDOWS:
        return os.path.join(os.environ.get("LOCALAPPDATA") or os.path.join(HOME, "AppData", "Local"), APP_NAME)
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local", "share")
    return os.path.join(base, "iptv-downloader")


def tool_folders() -> list:
    """Where installers leave ffmpeg when it is not on the PATH, as happens to apps opened from an icon."""
    if MAC:
        return ["/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin"]
    if WINDOWS:
        env = os.environ
        return [os.path.join(env.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Links"),
                os.path.join(HOME, "scoop", "shims"),
                os.path.join(env.get("ProgramData", r"C:\ProgramData"), "chocolatey", "bin"),
                os.path.join(env.get("ProgramFiles", r"C:\Program Files"), "ffmpeg", "bin"), r"C:\ffmpeg\bin"]
    return ["/usr/local/bin", "/usr/bin", "/snap/bin", "/home/linuxbrew/.linuxbrew/bin"]


def _linux_folder(kind, default) -> str:
    """The person's own videos or downloads folder, which has another name in every language."""
    config = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(HOME, ".config"), "user-dirs.dirs")
    try:
        with open(config, encoding="utf-8") as f:
            m = re.search(r'^XDG_%s_DIR="([^"]+)"' % kind, f.read(), re.M)
        if m:
            return m.group(1).replace("$HOME", HOME)
    except OSError:
        pass
    return os.path.join(HOME, default)


def places() -> list:
    """Starting points for choosing where to save, [(key, path)]. Only the ones that exist."""
    if MAC:
        found = [("movies", os.path.join(HOME, "Movies")), ("downloads", os.path.join(HOME, "Downloads")),
                 ("icloud", os.path.join(HOME, "Library", "Mobile Documents", "com~apple~CloudDocs"))]
        volumes = _subfolders("/Volumes")
    elif WINDOWS:
        found = [("movies", os.path.join(HOME, "Videos")), ("downloads", os.path.join(HOME, "Downloads")),
                 ("onedrive", os.environ.get("OneDrive", ""))]
        volumes = ["%s:\\" % letter for letter in string.ascii_uppercase if os.path.exists("%s:\\" % letter)]
    else:
        found = [("movies", _linux_folder("VIDEOS", "Videos")), ("downloads", _linux_folder("DOWNLOAD", "Downloads"))]
        user = os.path.basename(HOME)
        volumes = [p for base in ("/media/" + user, "/run/media/" + user, "/mnt") for p in _subfolders(base)]
    found += [("home", HOME)] + [("drive", v) for v in volumes if not os.path.islink(v)]
    return [(key, path) for key, path in found if path and os.path.isdir(path)]


def _subfolders(path) -> list:
    """The visible ones: macOS also mounts its own things in /Volumes."""
    try:
        return sorted(e.path for e in os.scandir(path) if e.is_dir() and not e.name.startswith((".", "com.apple.")))
    except OSError:
        return []


def is_hidden(entry) -> bool:
    if entry.name.startswith((".", "$")):
        return True
    try:
        st = entry.stat(follow_symlinks=False)
    except OSError:
        return True
    return bool(getattr(st, "st_file_attributes", 0) & 0x6 or getattr(st, "st_flags", 0) & 0x8000)


def shown_name(name) -> str:
    """The Finder never shows the ending of the folders it can translate."""
    return name[:-len(".localized")] if MAC and name.endswith(".localized") else name


def in_icloud(path) -> bool:
    cloud = os.path.realpath(os.path.join(HOME, "Library", "Mobile Documents"))
    return MAC and os.path.realpath(path).startswith(cloud + os.sep)


def short_path(path) -> str:
    """The folder as people would say it: «iCloud Drive/TV» or «~/Movies»."""
    if in_icloud(path):
        inside = os.path.relpath(os.path.realpath(path), os.path.realpath(
            os.path.join(HOME, "Library", "Mobile Documents", "com~apple~CloudDocs")))
        if not inside.startswith(".."):
            return "iCloud Drive" + ("" if inside == "." else "/" + inside)
    if not WINDOWS and (path == HOME or path.startswith(HOME + os.sep)):
        return "~" + path[len(HOME):]
    return path


def only_in_cloud(st) -> bool:
    """The file shows in the folder but its content is still in iCloud Drive or OneDrive."""
    return bool(getattr(st, "st_flags", 0) & 0x40000000 or getattr(st, "st_file_attributes", 0) & 0x400000)


# ---------------------------------------------------------------------------
# Processes
# ---------------------------------------------------------------------------

def _quiet(low=False) -> dict:
    """On Windows, no black window flashing by; and work that can wait goes behind everything else."""
    if not WINDOWS:
        return {}
    return {"creationflags": subprocess.CREATE_NO_WINDOW | (subprocess.BELOW_NORMAL_PRIORITY_CLASS if low else 0)}


def start(argv, low=False):
    """A process whose output is read by whoever starts it."""
    if low and not WINDOWS and os.path.exists("/usr/bin/nice"):
        argv = ["/usr/bin/nice", "-n", "10"] + argv
    return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            **_quiet(low))


def follow(process, on_line, timeout=None) -> tuple:
    """Hands over what a process writes, line by line, until it ends. If on_line returns False, it is stopped.
    Returns (exit code, the last thing it complained about)."""
    errors = collections.deque(maxlen=20)

    def read_errors():
        with process.stderr:
            errors.extend(process.stderr)

    reader = threading.Thread(target=read_errors, daemon=True)
    reader.start()
    timer = threading.Timer(timeout, kill, (process,)) if timeout else None
    if timer:
        timer.daemon = True
        timer.start()
    try:
        with process.stdout:
            for line in process.stdout:
                if on_line(line) is False:
                    kill(process)
        code = process.wait()
    finally:
        if timer:
            timer.cancel()
    reader.join(2)
    lines = [clean_text(e.decode("utf-8", "replace")).strip() for e in errors]
    return code, redact(next((line for line in reversed(lines) if line), ""))


def output(argv, timeout=30) -> bytes:
    """What a command prints, or nothing if it fails."""
    try:
        r = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           timeout=timeout, **_quiet())
    except (OSError, subprocess.SubprocessError):
        return b""
    return r.stdout if r.returncode == 0 else b""


def launch(argv):
    """Starts something and forgets about it."""
    subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=not WINDOWS, **_quiet())


def kill(process):
    if WINDOWS and process.poll() is None:
        # What was started may be only a launcher, like Chocolatey's, with the real ffmpeg behind it.
        output(["taskkill", "/F", "/T", "/PID", str(process.pid)])
    try:
        process.kill()
    except OSError:
        pass


_window_handler = None


def when_window_closes(stop):
    """Closing its window ends a program on Windows without Python finding out. This calls `stop`, which has about
    five seconds to leave things tidy. In the other systems closing the terminal arrives as a signal."""
    global _window_handler
    if not WINDOWS:
        return

    def handler(event):
        if event < 2:               # Ctrl+C and Ctrl+Break: signals take care of those
            return False
        stop()
        return True
    _window_handler = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)(handler)
    ctypes.windll.kernel32.SetConsoleCtrlHandler(_window_handler, True)


_silicon = None


def apple_silicon() -> bool:
    global _silicon
    if _silicon is None:
        _silicon = MAC and (platform.machine() == "arm64" or
                            output(["/usr/sbin/sysctl", "-n", "hw.optional.arm64"]).strip() == b"1")
    return _silicon


# ---------------------------------------------------------------------------
# Opening things
# ---------------------------------------------------------------------------

def open_url(url):
    if MAC:
        launch(["/usr/bin/open", url])
    elif WINDOWS:
        os.startfile(url)           # noqa: only exists on Windows
    else:
        webbrowser.open(url)


def open_folder(path):
    if WINDOWS:
        os.startfile(path)          # noqa: only exists on Windows
    else:
        launch(["/usr/bin/open" if MAC else "xdg-open", path])


def reveal(path):
    """The file, selected in its folder. Linux has no common way to select it, so there it opens the folder."""
    if MAC:
        launch(["/usr/bin/open", "-R", path])
    elif WINDOWS:
        subprocess.Popen('explorer /select,"%s"' % path)
    else:
        launch(["xdg-open", os.path.dirname(path)])


def airdrop_helper():
    """A small program that opens the AirDrop picker. macos/build_app.sh compiles it; without it, no button."""
    path = os.environ.get("IPTVD_AIRDROP_BIN")
    if path is None:
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "airdrop")
    return path if MAC and os.path.isfile(path) and os.access(path, os.X_OK) else None


# ---------------------------------------------------------------------------
# Trash
# ---------------------------------------------------------------------------

def trash_command():
    """How to send a file to the trash here, or None. Without a trash, originals are never deleted."""
    chosen = os.environ.get("IPTVD_TRASH_BIN")
    if chosen is not None:
        return [chosen] if os.path.isfile(chosen) and os.access(chosen, os.X_OK) else None
    if MAC:
        return ["/usr/bin/trash"] if os.path.exists("/usr/bin/trash") else None
    if WINDOWS:
        return ["recycle bin"]
    if shutil.which("gio"):
        return ["gio", "trash"]
    return ["trash-put"] if shutil.which("trash-put") else None


def to_trash(path) -> bool:
    command = trash_command()
    if not command:
        return False
    if WINDOWS and command == ["recycle bin"]:
        return _recycle(path)
    try:
        r = subprocess.run(command + [path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.PIPE, timeout=120, **_quiet())
    except (OSError, subprocess.SubprocessError) as e:
        log("Trash: %s" % type(e).__name__, "WARN")
        return False
    if r.returncode != 0 or os.path.exists(path):
        log("Trash: exit code %d" % r.returncode, "WARN")
        return False
    return True


def _recycle(path) -> bool:
    class Operation(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_uint16), ("aborted", wintypes.BOOL),
                    ("mappings", ctypes.c_void_p), ("title", wintypes.LPCWSTR)]
        if ctypes.sizeof(ctypes.c_void_p) == 4:
            _pack_ = 1

    delete, silent, no_confirm, allow_undo, no_errors = 3, 0x4, 0x10, 0x40, 0x400
    names = ctypes.create_unicode_buffer(os.path.abspath(path) + "\0")
    operation = Operation(None, delete, ctypes.cast(names, wintypes.LPCWSTR), None,
                          silent | no_confirm | allow_undo | no_errors, False, None, None)
    code = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
    if code or operation.aborted or os.path.exists(path):
        log("Recycle bin: code %d" % code, "WARN")
        return False
    return True


# ---------------------------------------------------------------------------
# Passwords
# ---------------------------------------------------------------------------

class SecretStore:
    """The system's own password store: Keychain on macOS, Credential Manager on Windows and the desktop keyring on
    Linux (through secret-tool). When there is none, the password stays in memory and is asked for next time: it is
    never written to a file."""

    def __init__(self, service=None):
        self.service = service or os.environ.get("IPTVD_SECRET_SERVICE") or APP_NAME
        self.memory = {}
        self.backend = os.environ.get("IPTVD_SECRET_BACKEND") or (
            "keychain" if MAC else "windows" if WINDOWS else "keyring" if shutil.which("secret-tool") else "memory")

    @property
    def lasts(self):
        return self.backend != "memory"

    def set(self, account, secret) -> bool:
        """True if it will still be there next time."""
        self.memory[account] = secret
        try:
            if self.backend == "keychain":
                self._keychain_set(account, secret)
            elif self.backend == "windows":
                _windows_write("%s/%s" % (self.service, account), account, secret)
            elif self.backend == "keyring":
                r = subprocess.run(["secret-tool", "store", "--label", self.service, "service", self.service,
                                    "account", account], input=secret.encode("utf-8"), stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=60)
                if r.returncode != 0:
                    raise OSError("secret-tool: exit code %d" % r.returncode)
            else:
                return False
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            log("The password could not be stored: %s" % redact(e), "WARN")
            return False
        return True

    def get(self, account):
        if account in self.memory:
            return self.memory[account]
        if self.backend == "keychain":
            raw = output(["/usr/bin/security", "find-generic-password", "-a", account, "-s", self.service, "-w"])
            try:
                return bytes.fromhex(raw.decode("ascii").strip()).decode("utf-8") or None
            except ValueError:
                return None
        if self.backend == "windows":
            return _windows_read("%s/%s" % (self.service, account))
        if self.backend == "keyring":
            raw = output(["secret-tool", "lookup", "service", self.service, "account", account], 60)
            return raw.decode("utf-8", "replace") or None
        return None

    def delete(self, account):
        self.memory.pop(account, None)
        if self.backend == "keychain":
            output(["/usr/bin/security", "delete-generic-password", "-a", account, "-s", self.service])
        elif self.backend == "windows":
            ctypes.windll.advapi32.CredDeleteW("%s/%s" % (self.service, account), 1, 0)
        elif self.backend == "keyring":
            output(["secret-tool", "clear", "service", self.service, "account", account])

    def _keychain_set(self, account, secret):
        """Goes through standard input, in hexadecimal: arguments can be seen by any other program."""
        for text in (account, self.service):
            if not text or re.search(r'["\\\r\n]', text):
                raise ValueError("name not allowed in the Keychain")
        command = 'add-generic-password -U -a "%s" -s "%s" -w %s\n' % (
            account, self.service, secret.encode("utf-8").hex())
        r = subprocess.run(["/usr/bin/security", "-i"], input=command.encode("utf-8"), stdout=subprocess.DEVNULL,
                           stderr=subprocess.PIPE, timeout=30)
        if r.returncode != 0 or r.stderr.strip():
            raise OSError("security: exit code %d" % r.returncode)


if WINDOWS:
    class _Credential(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                    ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                    ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_char)),
                    ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                    ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]

    def _windows_write(target, user, secret):
        blob = secret.encode("utf-16-le")
        credential = _Credential()
        credential.Type = 1                     # generic
        credential.TargetName = target
        credential.UserName = user
        credential.CredentialBlobSize = len(blob)
        credential.CredentialBlob = ctypes.cast(ctypes.create_string_buffer(blob, len(blob)),
                                                ctypes.POINTER(ctypes.c_char))
        credential.Persist = 2                  # this computer, this person
        if not ctypes.windll.advapi32.CredWriteW(ctypes.byref(credential), 0):
            raise OSError("CredWrite failed")

    def _windows_read(target):
        pointer = ctypes.POINTER(_Credential)()
        if not ctypes.windll.advapi32.CredReadW(target, 1, 0, ctypes.byref(pointer)):
            return None
        try:
            found = pointer.contents
            return ctypes.string_at(found.CredentialBlob, found.CredentialBlobSize).decode("utf-16-le") or None
        finally:
            ctypes.windll.advapi32.CredFree(pointer)


# ---------------------------------------------------------------------------
# Staying awake
# ---------------------------------------------------------------------------

class Awake:
    """Keeps the computer from falling asleep while there is work. Always called from the same thread."""

    def __init__(self):
        self.process = None
        self.on = False
        pid = str(os.getpid())
        chosen = os.environ.get("IPTVD_AWAKE_BIN")
        if chosen is not None:
            self.command = [chosen, "-i", "-w", pid] if chosen else None
        elif MAC:
            self.command = ["/usr/bin/caffeinate", "-i", "-w", pid]
        elif shutil.which("systemd-inhibit") and shutil.which("tail"):
            self.command = ["systemd-inhibit", "--what=sleep:idle", "--who=" + APP_NAME, "--why=Downloading",
                            "tail", "--pid=" + pid, "-f", "/dev/null"]
        else:
            self.command = None

    def keep(self, working):
        if WINDOWS:
            if working != self.on:
                continuous, system = 0x80000000, 0x1
                ctypes.windll.kernel32.SetThreadExecutionState(continuous | (system if working else 0))
                self.on = working
            return
        running = self.process is not None and self.process.poll() is None
        if working and not running and self.command:
            try:
                self.process = subprocess.Popen(self.command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                                stderr=subprocess.DEVNULL)
            except OSError:
                self.command = None
        elif not working and self.process is not None:
            kill(self.process)
            self.process.wait()
            self.process = None


# ---------------------------------------------------------------------------
# One copy at a time
# ---------------------------------------------------------------------------

def lock_file(path):
    """The open file while nobody else holds it, or None when another copy of the app is running."""
    f = open(path, "a+")
    try:
        if WINDOWS:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f
