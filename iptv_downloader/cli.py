"""Starting and stopping: the command line, a single copy at a time, and the browser."""
from __future__ import annotations

import argparse
import http.client
import json
import os
import shutil
import signal
import sys
import tempfile
import threading
import time

from . import APP_NAME, __version__, names, platforms
from .app import App
from .common import log, read_json, to_str, unlink, write_json
from .server import COOKIE, HEADER, serve


def running_copy(info):
    """The address to open the copy that is already running, or None if nobody answers."""
    try:
        port = int(info["port"])
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        connection.request("GET", "/api/ping", headers={HEADER: "1", "Cookie": "%s=%s" % (COOKIE, info["token"])})
        response = connection.getresponse()
        data = json.loads(response.read().decode("utf-8"))
        connection.close()
        return data["url"] if response.status == 200 else None
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
        return None


def show(url, browser, note):
    print("%s\n%s" % (note, url), flush=True)
    if browser:
        try:
            platforms.open_url(url)
        except OSError:
            pass


def data_folder(given=None) -> str:
    return os.path.abspath(os.path.expanduser(given or os.environ.get("IPTVD_DATA_DIR") or platforms.data_folder()))


def texts(data_dir) -> dict:
    """What the terminal says, in the language chosen in the app. Until someone chooses, in the computer's."""
    stored = read_json(os.path.join(data_dir, "config.json"))
    chosen = stored.get("lang") if isinstance(stored, dict) else None
    return names.texts(to_str(chosen) or platforms.language())


def arguments(argv):
    words = texts(data_folder())
    parser = argparse.ArgumentParser(prog="iptv-downloader", description=words["cli.about"], add_help=False)
    options = parser.add_argument_group(words["cli.options"])
    options.add_argument("-h", "--help", action="help", help=words["cli.help"])
    options.add_argument("--port", type=int, default=0, help=words["cli.port"])
    options.add_argument("--no-browser", action="store_true", help=words["cli.no_browser"])
    options.add_argument("--data-dir", help=words["cli.data_dir"])
    options.add_argument("--demo", action="store_true", help=words["cli.demo"])
    options.add_argument("--version", action="version", version="%s %s" % (APP_NAME, __version__), help=words["cli.version"])
    return parser.parse_args(argv)


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")        # a terminal without accents is no reason to stop
    args = arguments(argv)
    demo_dir = tempfile.mkdtemp(prefix="iptv-downloader-demo-") if args.demo else None
    finished = threading.Event()
    try:
        return run(args, demo_dir, finished)
    finally:
        if demo_dir:
            delete_folder(demo_dir)
        finished.set()


def delete_folder(path):
    """Windows does not delete what is still open, and a program that has just been stopped takes a moment to let go."""
    for _ in range(20):
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.exists(path):
            break
        time.sleep(0.2)


def run(args, demo_dir, finished) -> int:
    data_dir = data_folder(demo_dir or args.data_dir)
    os.makedirs(data_dir, mode=0o700, exist_ok=True)
    log.open(data_dir)
    words = texts(data_dir)
    info_path = os.path.join(data_dir, "server.json")

    deadline = time.time() + 20
    while True:
        lock = platforms.lock_file(os.path.join(data_dir, "server.lock"))
        if lock:
            break
        url = running_copy(read_json(info_path))
        if url:
            show(url, not args.no_browser, words["cli.again"])
            return 0
        if time.time() > deadline:
            print(words["cli.stuck"], file=sys.stderr)
            return 1
        time.sleep(0.2)

    app, provider = App(data_dir, demo=bool(demo_dir)), None
    try:
        httpd = serve(app, args.port)
    except OSError as e:
        print(words["cli.port_taken"].format(port=args.port, why=e.strerror), file=sys.stderr)
        return 1
    if demo_dir:
        from .demo import start_demo
        provider = start_demo(app)
    write_json(info_path, {"pid": os.getpid(), "port": app.port, "token": app.token})
    for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: app.stopping.set())
    platforms.when_window_closes(lambda: (app.stopping.set(), finished.wait(5)))
    app.start_threads()
    log("%s %s on port %d" % (APP_NAME, __version__, app.port))
    show(app.url(), not args.no_browser, words["cli.running"])

    while not app.stopping.wait(1.0):
        app.awake.keep(app.is_working())
        if app.should_exit():
            log("Nobody around and nothing to do")
            break
    app.shutdown()
    httpd.shutdown()
    httpd.server_close()
    if provider:
        provider.close()
    unlink(info_path)
    lock.close()
    log("Closed")
    return 0
