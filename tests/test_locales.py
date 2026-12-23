"""The texts: both languages say the same things, and nothing asks for a text that does not exist."""
import glob
import json
import os
import re
import unittest

from iptv_downloader import names

PACKAGE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "iptv_downloader")
WEB = os.path.join(PACKAGE, "web")

# Texts whose id is put together on the page, and what can go in the gap.
KINDS, VIEWS = ("movies", "series"), ("movies", "series", "downloads", "settings")
SYSTEMS = ("mac", "windows", "linux")
BUILT = {
    "nav.*": VIEWS, "search.*": KINDS, "setup.*": ("provider", "folder", "device"),
    "cat.updated_*": KINDS, "cat.count_*": KINDS, "cat.no_*": KINDS, "cat.*": ("new", "following"),
    "card.*": ("queued", "active", "done", "error"),
    "added.*": ("movie", "episode"), "added.*_there": ("movie", "episode"),
    "act.reveal_*": SYSTEMS, "sheet.trash_*": SYSTEMS, "login.kept_*": SYSTEMS, "needs.text_*": SYSTEMS,
    "level.*": ("best", "balanced", "small"), "level.*_hint": ("best", "balanced", "small"),
    "device.*_hint": ("hevc", "h264"), "folder.place_*": ("movies", "downloads", "icloud", "onedrive", "home"),
    "status.*": ("active", "expired", "banned", "disabled", "trial"),
}
SERVER = r'"((?:err|login|download|convert|opt|folder|device|notice|closed|cli)\.[a-z0-9_]+)"'


def read(*path):
    with open(os.path.join(*path), encoding="utf-8") as f:
        return f.read()


def forms(value):
    return [value] if isinstance(value, str) else list(value.values())


def gaps(text):
    return set(re.findall(r"\{(\w+)\}", text))


class Locales(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.words = {os.path.basename(p)[:-5]: json.loads(read(p)) for p in glob.glob(os.path.join(WEB, "locales", "*.json"))}
        cls.used = set()
        for path in glob.glob(os.path.join(WEB, "js", "*.js")):
            code = re.sub(r"/\*.*?\*/|(?<!:)//[^\n]*", "", read(path), flags=re.S)
            for text in re.findall(r"""['`]([a-z]+\.(?:[a-z0-9_]|\$\{[^}]*\})+)['`]""", code):
                name = re.sub(r"\$\{[^}]*\}", "*", text)
                if "*" in name:
                    assert name in BUILT, "%s: add %s to BUILT" % (path, name)
                    cls.used |= {name.replace("*", x) for x in BUILT[name]}
                elif name.split(".")[0] in {k.split(".")[0] for k in cls.words["en"]}:
                    cls.used.add(name)
        cls.used |= set(re.findall(r'data-t(?:-label|-hint)?="([a-z_.]+)"', read(WEB, "index.html")))
        cls.used |= set(re.findall(r'"key": "([a-z_.]+)"', read(PACKAGE, "devices.json")))
        for path in glob.glob(os.path.join(PACKAGE, "*.py")):
            cls.used |= set(re.findall(SERVER, read(path)))

    def test_every_language_has_every_text(self):
        for lang, words in self.words.items():
            with self.subTest(lang):
                self.assertEqual(set(words), set(self.words["en"]))

    def test_a_language_is_everywhere_it_has_to_be(self):
        menu = re.search(r"LANGS = \{(.*?)\}", read(WEB, "js", "i18n.js")).group(1)
        self.assertEqual(set(re.findall(r"(\w+):", menu)), set(self.words), "LANGS, in i18n.js")
        self.assertEqual(set(names.FOLDERS), set(self.words), "FOLDERS, in names.py")

    def test_what_is_said_outside_the_page(self):
        for lang, words in self.words.items():
            self.assertEqual(names.texts(lang), words)
        self.assertEqual(names.texts("tlh"), self.words["en"])
        self.assertEqual(names.texts("../en"), self.words["en"])

    def test_the_gaps_are_the_same(self):
        for lang, words in self.words.items():
            for name, value in words.items():
                wanted = set().union(*(gaps(x) for x in forms(self.words["en"][name])))
                with self.subTest("%s %s" % (lang, name)):
                    self.assertEqual(set().union(*(gaps(x) for x in forms(value))) - {"n"}, wanted - {"n"})

    def test_everything_used_exists_and_the_other_way_round(self):
        self.assertEqual(self.used - set(self.words["en"]), set(), "used, but not written")
        self.assertEqual(set(self.words["en"]) - self.used, set(), "written, but not used")

    def test_plurals_have_the_general_form(self):
        for lang, words in self.words.items():
            for name, value in words.items():
                with self.subTest("%s %s" % (lang, name)):
                    self.assertTrue(isinstance(value, str) or ("other" in value and set(value) <= {"one", "two", "few", "many", "other", "zero"}))


if __name__ == "__main__":
    unittest.main()
