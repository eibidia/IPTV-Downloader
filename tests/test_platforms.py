"""The pieces that are different on each system. The ones that touch the real keyring or the real trash only run on CI."""
import os
import sys
import time
import unittest
from unittest import mock

from iptv_downloader import common, platforms

from .helpers import Case

on_ci = unittest.skipUnless(os.environ.get("CI"), "touches the system's keyring and trash")
posix = unittest.skipIf(platforms.WINDOWS, "a shell script stands in for the tool")


class Processes(Case):
    def follow(self, code, on_line=lambda line: None, timeout=None):
        return platforms.follow(platforms.start([sys.executable, "-c", code], low=True), on_line, timeout)

    def test_line_by_line(self):
        seen = []
        code, complaint = self.follow("import sys; print('one'); print('two'); sys.stderr.write('first\\nlast\\n\\n'); sys.exit(3)",
                                      seen.append)
        self.assertEqual((code, complaint, [line.strip() for line in seen]), (3, "last", [b"one", b"two"]))

    def test_it_stops_when_told(self):
        began = time.time()
        self.assertNotEqual(self.follow("import time\nwhile True: print('x', flush=True); time.sleep(.01)", lambda line: False)[0], 0)
        self.assertNotEqual(self.follow("import time; time.sleep(60)", timeout=0.5)[0], 0)
        self.assertLess(time.time() - began, 10)

    def test_a_lot_of_complaints_do_not_block_it(self):
        self.assertEqual(self.follow("import sys; sys.stderr.write('x' * 200 + '\\n' + 'y\\n' * 100000)")[1], "y")

    @unittest.skipUnless(platforms.WINDOWS, "ffmpeg is only behind a launcher on Windows")
    def test_what_is_behind_a_launcher_stops_too(self):
        late = self.path("late")
        real = "import time; time.sleep(4); open(%r, 'w').close()" % late
        process = platforms.start([sys.executable, "-c", "import subprocess, sys; print('on', flush=True); "
                                   "subprocess.run([sys.executable, '-c', %r])" % real])
        process.stdout.readline()
        time.sleep(1.5)
        platforms.kill(process)
        process.communicate()
        time.sleep(4)
        self.assertFalse(os.path.exists(late))

    @unittest.skipUnless(platforms.WINDOWS, "only Windows ends a program for closing its window")
    def test_closing_the_window(self):
        calls = []
        platforms.when_window_closes(lambda: calls.append("stop"))
        self.addCleanup(platforms.ctypes.windll.kernel32.SetConsoleCtrlHandler, platforms._window_handler, False)
        ctrl_c, ctrl_break, window = (bool(platforms._window_handler(event)) for event in range(3))
        self.assertEqual((ctrl_c, ctrl_break, window, calls), (False, False, True, ["stop"]))

    def test_what_a_command_prints(self):
        self.assertEqual(platforms.output([sys.executable, "-c", "print(5)"]).strip(), b"5")
        self.assertEqual(platforms.output([sys.executable, "-c", "print(5); raise SystemExit(1)"]), b"")
        self.assertEqual(platforms.output([self.path("nothing")]), b"")


class Language(unittest.TestCase):
    def test_the_one_of_the_computer(self):
        for said, lang in (({"LANG": "es_ES.UTF-8"}, "es"), ({"LANG": "es_ES.UTF-8", "LC_ALL": "en_GB.UTF-8"}, "en"),
                           ({"LANG": "es_ES.UTF-8", "LC_ALL": ""}, "es"), ({"LC_MESSAGES": "pt_BR", "LANG": "es_ES"}, "pt")):
            with self.subTest(said), mock.patch.dict(os.environ, said, clear=True):
                self.assertEqual(platforms.language(), lang)
        with mock.patch.dict(os.environ):
            for name in ("LC_ALL", "LC_MESSAGES", "LANG"):
                os.environ.pop(name, None)
            self.assertRegex(platforms.language(), r"^([a-z]{2})?$")        # what macOS and Windows say, if they do


class Folders(Case):
    def test_places_exist(self):
        found = platforms.places()
        self.assertIn("home", [key for key, _ in found])
        self.assertTrue(all(os.path.isdir(path) for _, path in found))

    def test_as_people_would_say_it(self):
        with mock.patch.object(platforms, "HOME", self.tmp):
            here = self.path("Movies")
            self.assertEqual(platforms.short_path(here), here if platforms.WINDOWS else "~/Movies")
            self.assertEqual(platforms.short_path(self.tmp + "x"), self.tmp + "x")
            if platforms.MAC:
                cloud = self.path("Library", "Mobile Documents", "com~apple~CloudDocs")
                self.assertEqual(platforms.short_path(os.path.join(cloud, "TV")), "iCloud Drive/TV")
                self.assertTrue(platforms.in_icloud(cloud))

    def test_hidden_ones(self):
        for name in (".git", "$Recycle", "Films"):
            os.makedirs(self.path(name))
        seen = [e.name for e in os.scandir(self.tmp) if not platforms.is_hidden(e)]
        self.assertEqual(seen, ["Films"])
        self.assertEqual(platforms.shown_name("Films.localized"), "Films" if platforms.MAC else "Films.localized")

    def test_the_folder_of_videos_on_linux(self):
        self.file("user-dirs.dirs", b'XDG_VIDEOS_DIR="$HOME/V\xc3\xaddeos"\n')
        with mock.patch.dict(os.environ, XDG_CONFIG_HOME=self.tmp), mock.patch.object(platforms, "HOME", "/home/me"):
            self.assertEqual(platforms._linux_folder("VIDEOS", "Videos"), "/home/me/Vídeos")
            self.assertEqual(platforms._linux_folder("DOWNLOAD", "Downloads"), os.path.join("/home/me", "Downloads"))


class OneCopy(Case):
    def test_only_one_holds_the_lock(self):
        path = self.path("server.lock")
        first = platforms.lock_file(path)
        self.assertIsNone(platforms.lock_file(path))
        first.close()
        second = platforms.lock_file(path)
        self.assertIsNotNone(second)
        second.close()


class Trash(Case):
    @posix
    def test_with_a_command(self):
        for name, script in (("works", '#!/bin/sh\nmv "$1" "$1.gone"\n'), ("fails", "#!/bin/sh\nexit 1\n"), ("lies", "#!/bin/sh\n")):
            os.chmod(self.file(name, script.encode()), 0o755)
            video = self.file("Film.mp4")
            with mock.patch.dict(os.environ, IPTVD_TRASH_BIN=self.path(name)):
                self.assertEqual((platforms.to_trash(video), os.path.exists(video)), (True, False) if name == "works" else (False, True))

    def test_without_one_nothing_is_deleted(self):
        video = self.file("Film.mp4")
        self.assertIsNone(platforms.trash_command())
        self.assertFalse(platforms.to_trash(video))
        self.assertTrue(os.path.exists(video))

    @on_ci
    def test_the_one_of_the_system(self):
        video = self.file("iptv-downloader-test.mp4")
        with mock.patch.dict(os.environ):
            del os.environ["IPTVD_TRASH_BIN"]
            if not platforms.trash_command():
                self.skipTest("no trash here")
            self.assertTrue(platforms.to_trash(video))
        self.assertFalse(os.path.exists(video))


class Passwords(Case):
    def test_in_memory(self):
        store = platforms.SecretStore()
        self.assertEqual((store.lasts, store.set("me", "pässword"), store.get("me")), (False, False, "pässword"))
        store.delete("me")
        self.assertIsNone(store.get("me"))

    @on_ci
    def test_in_the_system(self):
        """Whoever opens the app the next day gets back what was stored, and nothing is left after signing out."""
        with mock.patch.dict(os.environ, IPTVD_SECRET_SERVICE="IPTV Downloader tests"):
            del os.environ["IPTVD_SECRET_BACKEND"]
            store = platforms.SecretStore()
            if not store.lasts:
                self.skipTest("no keyring here")
            secret = "a b\"c'd\\e $f ñ €"
            self.assertTrue(store.set("someone", "older"))
            self.assertTrue(store.set("someone", secret))
            self.assertEqual(platforms.SecretStore().get("someone"), secret)
            store.delete("someone")
            self.assertIsNone(platforms.SecretStore().get("someone"))

    def test_a_keyring_that_refuses(self):
        store = platforms.SecretStore()
        store.backend = "keychain"
        with mock.patch.object(platforms.subprocess, "run", side_effect=OSError("no such program")):
            self.assertFalse(store.set("me", "secret"))
            self.assertEqual(store.get("me"), "secret")                 # it still works until the app is closed
        self.assertFalse(store.set('odd"name', "secret"))


class Files(Case):
    def test_all_or_nothing(self):
        path = self.path("data.json")
        common.write_json(path, {"a": 1})
        for broken in ({"a": object()}, {1, 2}):
            with self.assertRaises(TypeError):
                common.write_json(path, broken)
        self.assertEqual((common.read_json(path), os.listdir(self.tmp)), ({"a": 1}, ["data.json"]))
        self.assertEqual(common.read_json(self.path("nothing"), 5), 5)

    def test_the_log_does_not_grow_for_ever(self):
        log = common.Logger()
        log.open(self.tmp)
        with mock.patch.object(log, "MAX_BYTES", 300):
            for n in range(20):
                log("line %d" % n)
        self.assertEqual(sorted(os.listdir(self.tmp)), ["log.1.txt", "log.txt"])
        self.assertLess(os.path.getsize(log.path), 400)
        with open(log.path, encoding="utf-8") as f:
            self.assertIn("INFO line 19", f.read())
