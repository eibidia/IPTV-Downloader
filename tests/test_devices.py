"""The list of phones, tablets and screens, and the ones people type by hand."""
import json
import os

from iptv_downloader import devices
from iptv_downloader.app import MAX_DEVICES

from .helpers import AppCase, Case

LOCALES = os.path.join(os.path.dirname(devices.__file__), "web", "locales")


class List(Case):
    def test_every_entry_makes_sense(self):
        with open(os.path.join(LOCALES, "en.json"), encoding="utf-8") as f:
            texts = json.load(f)
        found = devices.load_groups()
        everything = [d for g in found for d in g["devices"]]
        self.assertEqual(len({g["id"] for g in found}), len(found))
        self.assertEqual(len({d["id"] for d in everything}), len(everything), "two devices with the same id")
        for group in found:
            self.assertIn(group["type"], ("phone", "tablet", "screen"))
            self.assertTrue(group.get("name") or group["key"] in texts, group["id"])
            self.assertTrue(group["devices"])
        for d in everything:
            self.assertRegex(d["id"], r"^[a-z0-9]+(-[a-z0-9]+)*$")
            self.assertTrue(devices.SMALLEST <= d["short"] <= d["long"] <= devices.LARGEST, d)
            self.assertLess(d["long"] / d["short"], 3, d)

    def test_the_usual_ones_are_there(self):
        known = devices.Devices().known
        for ident in ("iphone-17-pro", "iphone-15", "iphone-se-3rd-generation", "galaxy-s25-ultra", "galaxy-a55-5g", "pixel-9",
                      "xiaomi-15", "ipad-air-11-inch-m4", "galaxy-tab-s11"):
            self.assertTrue(ident in known, ident)

    def test_plus_does_not_get_lost(self):
        self.assertNotEqual(devices.slug("Galaxy S25+"), devices.slug("Galaxy S25"))


class ByHand(Case):
    def make(self, name="Living room", width=1920, height=1080, **more):
        return devices.Devices.by_hand("own-1", name, width, height, **more)

    def test_the_order_of_the_measures_does_not_matter(self):
        a, b = self.make(), self.make(width="1080", height="1920")
        self.assertEqual((a["long"], a["short"]), (1920, 1080))
        self.assertEqual(a, b)

    def test_what_is_not_accepted(self):
        self.refused(400, "device.no_name", self.make, name="  ")
        for size in ({"width": 0}, {"width": None}, {"height": "tall"}, {"width": 99999}, {"height": -1080}):
            self.assertEqual(self.refused(400, "device.bad_size", self.make, **size), {"least": 160, "most": 8192})
        self.refused(400, "err.request", self.make, codec="av1")

    def test_hdr_needs_h265(self):
        self.assertTrue(self.make(codec="hevc", hdr=True)["hdr"])
        self.assertFalse(self.make(codec="h264", hdr=True)["hdr"])

    def test_the_signature_is_what_changes_the_result(self):
        same = devices.signature
        self.assertEqual(same(self.make("One")), same(self.make("Other")))
        self.assertNotEqual(same(self.make()), same(self.make(codec="h264")))
        self.assertNotEqual(same(self.make()), same(self.make(hdr=True)))
        self.assertNotEqual(same(self.make()), same(self.make(width=1280, height=720)))


class Mine(AppCase):
    def saved(self):
        return [(d["name"], d["codec"]) for d in self.open_app().config["devices"]]

    def test_the_first_one_becomes_the_usual_one(self):
        self.assertIsNone(self.app.device())
        phone = self.app.save_device({"model": "iphone-17-pro"})
        tv = self.app.save_device({"name": "TV", "width": 3840, "height": 2160, "hdr": True})
        self.assertEqual(self.app.device()["id"], phone)
        self.app.save_device({"id": tv, "name": "Big TV", "width": 3840, "height": 2160, "codec": "h264", "use": True}, tv)
        self.assertEqual((self.app.device()["name"], self.app.device()["hdr"]), ("Big TV", False))
        self.assertEqual(self.saved(), [("iPhone 17 Pro", "hevc"), ("Big TV", "h264")])

    def test_the_same_model_twice_is_one(self):
        self.app.save_device({"model": "iphone-17-pro"})
        self.app.save_device({"model": "iphone-17-pro", "codec": "h264"})
        self.assertEqual(self.saved(), [("iPhone 17 Pro", "h264")])

    def test_removing_the_usual_one(self):
        a, b = self.app.save_device({"model": "iphone-17-pro"}), self.app.save_device({"model": "pixel-9"})
        self.app.remove_device(a)
        self.assertEqual(self.app.config["device"], b)
        self.app.remove_device(b)
        self.assertIsNone(self.app.config["device"])
        self.refused(404, "device.unknown", self.app.remove_device, b)

    def test_limits(self):
        self.refused(400, "err.request", self.app.save_device, {"model": "nokia-3310"})
        self.refused(404, "device.unknown", self.app.save_device, {"name": "X", "width": 800, "height": 600}, "own-0")
        for n in range(MAX_DEVICES):
            self.app.save_device({"name": "Screen %d" % n, "width": 1280, "height": 720})
        self.refused(409, "device.too_many", self.app.save_device, {"model": "pixel-9"})
