import os
from unittest import mock

from iptv_downloader import names
from iptv_downloader.app import folder_language

from .helpers import Case


class Titles(Case):
    def test_file_names(self):
        f = names.file_name
        self.assertEqual(f("Nosferatu: A Symphony of Horror"), "Nosferatu - A Symphony of Horror")
        self.assertEqual(f('A/B\\C*?"<>|D'), "A-B-CD")
        self.assertEqual(f("  ..Hello \t  world..  "), "Hello world")
        self.assertEqual(f("Line\x00\x07with\ncontrols"), "Line with controls")
        self.assertEqual(f("../../etc/passwd"), "-..-etc-passwd")
        self.assertEqual((f(""), f(None), f("..")), ("Untitled",) * 3)
        self.assertEqual(len(f("x" * 300)), 120)
        self.assertEqual(f("a" * 119 + " ." + "b"), "a" * 119)

    def test_names_windows_reserves(self):
        self.assertEqual([names.file_name(n) for n in ("CON", "nul", "Aux.1", "Conan")], ["CON_", "nul_", "Aux.1_", "Conan"])

    def test_marks_in_front_of_the_title(self):
        d = names.display_name
        for raw, clean in (("ES | Premieres", "Premieres"), ("[4K] Detour", "Detour"), ("ES | [4K] Detour", "Detour"),
                           ("4K | Cinema", "Cinema"), ("FHD: Charade", "Charade"), ("LAT - Sintel", "Sintel"),
                           ("Häxan", "Häxan"), ("es | lower case", "es | lower case"), ("ES | ", "ES |")):
            self.assertEqual(d(raw), clean)

    def test_years_and_extensions(self):
        self.assertEqual(names.year_from_name("Broadway Melody of 1936 (1935)"), 1935)
        self.assertIsNone(names.year_from_name("Room 1408b, 12000 miles"))
        self.assertEqual([names.to_year(v) for v in ("2023-05-01", "1450", "", None)], [2023, None, None, None])
        self.assertEqual([names.clean_ext(v) for v in ("MKV", ".avi", "../mkv", None)], ["mkv", "avi", "mp4", "mp4"])


class Paths(Case):
    def test_movies(self):
        d = self.tmp
        self.assertEqual(names.movie_path(d, "EN | Nosferatu: A Symphony of Horror", 1922), self.path("Movies", "Nosferatu - A Symphony of Horror (1922).mp4"))
        self.assertEqual(names.movie_path(d, "Detour (1945)", 1945), self.path("Movies", "Detour (1945).mp4"))
        self.assertEqual(names.movie_path(d, "[4K] No year"), self.path("Movies", "No year.mp4"))
        self.assertEqual(names.movie_path(d, "Detour", 1945, "es"), self.path("Películas", "Detour (1945).mp4"))
        self.assertEqual(names.movie_path(d, "", None, "es"), self.path("Películas", "Sin título.mp4"))

    def test_episodes(self):
        def path(title, season=1, episode=3, series="EN | Les Vampires", lang="en"):
            return os.path.relpath(names.episode_path(self.tmp, series, season, episode, title, lang), self.tmp).split(os.sep)
        folder = ["Series", "Les Vampires", "Season 01"]
        self.assertEqual(path("Les Vampires - S01E03 - ...And the Vampire's Codebook"),
                         folder + ["Les Vampires - S01E03 - And the Vampire's Codebook.mp4"])
        for nothing in ("EN | Les Vampires S01E03", "Les Vampires - S01.E03 -", "3", None):
            self.assertEqual(path(nothing), folder + ["Les Vampires - S01E03.mp4"])
        self.assertEqual(path("Pilot: the start", 12, 105, lang="es"),
                         ["Series", "Les Vampires", "Temporada 12", "Les Vampires - S12E105 - Pilot - the start.mp4"])

    def test_what_is_left_of_an_episode_title(self):
        for title, left in (("Show S01E02", ""), ("s1e2 Something", "Something"), ("Show - S01 E02 - ", ""),
                            ("Episode 2", "Episode 2")):
            self.assertEqual(names.episode_title("Show", title), left)

    def test_a_name_that_is_taken(self):
        first = names.movie_path(self.tmp, "Detour", 1945)
        self.assertEqual(names.unique_path(first), first)
        self.file("Movies/Detour (1945).mp4")
        self.assertTrue(names.unique_path(first).endswith("Detour (1945) (2).mp4"))
        self.file("Movies/Detour (1945) (2).mp4")
        self.assertTrue(names.unique_path(first).endswith("Detour (1945) (3).mp4"))
        self.assertEqual(names.unique_path(first, mine=first), first)       # its own file is not in the way
        self.assertTrue(names.with_suffix(first, "iPhone 17 Pro").endswith("Detour (1945) - iPhone 17 Pro.mp4"))

    def test_names_that_do_not_fit(self):
        long = names.movie_path(self.tmp, "ñ" * 200, 2020)
        self.assertLessEqual(len(os.path.basename(long).encode("utf-8")), 244)
        with mock.patch.object(names.os, "name", "nt"):
            self.assertEqual(len("C:\\TV") + 1 + len(names.fit("x" * 400, ".mp4", "C:\\TV")) + 4, 240 + len("C:\\TV") + 1)
            folder = "C:\\" + "d" * 100
            self.assertEqual(len(folder) + 1 + len(names.fit("x" * 200, ".mp4", folder)) + 4, names.WINDOWS_PATH)

    def test_nothing_gets_out_of_the_folder(self):
        self.assertTrue(names.path_inside(self.tmp, self.path("Movies", "a.mp4")))
        self.assertFalse(names.path_inside(self.tmp, self.path("..", "a.mp4")))
        self.assertFalse(names.path_inside(self.tmp, self.tmp))

    def test_the_language_already_used_in_the_folder_wins(self):
        self.assertEqual(folder_language(self.tmp, "en"), "en")
        self.file("Películas/a.mp4")
        self.assertEqual(folder_language(self.tmp, "en"), "es")
        self.file("Movies/a.mp4")
        self.assertEqual(folder_language(self.tmp, "en"), "en")
