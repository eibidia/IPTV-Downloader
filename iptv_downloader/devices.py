"""The screens a video can be fitted to: the ones in devices.json and the ones each person saves."""
from __future__ import annotations

import json
import os
import re

from .common import AppError, to_int, to_str

CODECS = ("hevc", "h264")
SMALLEST, LARGEST = 160, 8192


def slug(name) -> str:
    return re.sub(r"[^a-z0-9]+", "-", to_str(name).lower().replace("+", " plus")).strip("-")


def load_groups(path=None) -> list:
    """[{id, name or key, type, devices: [{id, name, long, short, hdr, dolby, year}]}]"""
    with open(path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "devices.json"), encoding="utf-8") as f:
        groups = json.load(f)["groups"]
    for group in groups:
        group["devices"] = [{"id": slug(d["name"]), "name": d["name"], "long": max(d["size"]), "short": min(d["size"]),
                             "hdr": bool(d.get("hdr")), "dolby": bool(group.get("dolby")), "year": d.get("year")}
                            for d in group["devices"]]
        group.pop("dolby", None)
    return groups


class Devices:
    def __init__(self, path=None):
        self.groups = load_groups(path)
        self.known = {d["id"]: d for g in self.groups for d in g["devices"]}

    def from_list(self, ident, codec="hevc") -> dict:
        """One from the list, ready to be saved among the person's own."""
        device = self.known.get(to_str(ident))
        if device is None or codec not in CODECS:
            raise AppError(400, "err.request")
        return {"id": device["id"], "model": device["id"], "name": device["name"], "long": device["long"],
                "short": device["short"], "codec": codec, "hdr": device["hdr"] and codec == "hevc",
                "dolby": device["dolby"]}

    @staticmethod
    def by_hand(ident, name, width, height, codec="hevc", hdr=False) -> dict:
        """A screen that is not on the list, with the measures typed by hand."""
        name = " ".join(to_str(name).split())[:40]
        width, height = to_int(width), to_int(height)
        if not name:
            raise AppError(400, "device.no_name")
        if width is None or height is None or not all(SMALLEST <= n <= LARGEST for n in (width, height)):
            raise AppError(400, "device.bad_size", least=SMALLEST, most=LARGEST)
        if codec not in CODECS:
            raise AppError(400, "err.request")
        return {"id": ident, "model": None, "name": name, "long": max(width, height), "short": min(width, height),
                "codec": codec, "hdr": bool(hdr) and codec == "hevc", "dolby": False}


def signature(device) -> str:
    """What makes two results identical. Renaming a preset does not change what has already been measured."""
    return "%dx%d %s%s%s" % (device["long"], device["short"], device["codec"], " hdr" if device["hdr"] else "",
                             " dolby" if device["dolby"] else "")
