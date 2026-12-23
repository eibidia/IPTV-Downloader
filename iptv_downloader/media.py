"""ffmpeg and ffprobe: finding them, reading a video, and putting it in an MP4 without touching the picture."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys

from . import platforms
from .common import to_float, to_int, to_str

COPY_AUDIO = {"aac", "ac3", "eac3", "flac", "alac"}
TEXT_SUBTITLES = {"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text"}

# Files write languages in three or two letters, and some of them in two different ways.
LANGUAGES = dict(pair.split(":") for pair in (
    "eng:en spa:es esp:es cas:es fre:fr fra:fr ger:de deu:de ita:it por:pt cat:ca baq:eu eus:eu glg:gl jpn:ja kor:ko "
    "chi:zh zho:zh rus:ru ara:ar hin:hi tur:tr pol:pl dut:nl nld:nl swe:sv dan:da nor:no nob:no fin:fi rum:ro ron:ro "
    "ukr:uk cze:cs ces:cs gre:el ell:el heb:he hun:hu bul:bg hrv:hr srp:sr slo:sk slk:sk slv:sl tha:th vie:vi ind:id "
    "may:ms msa:ms per:fa fas:fa urd:ur ben:bn tam:ta tel:te mal:ml kan:kn mar:mr pan:pa guj:gu alb:sq sqi:sq mac:mk "
    "mkd:mk lit:lt lav:lv est:et ice:is isl:is").split())
_LATIN = re.compile(r"(?i)\b(?:lat|latino|latina|latin|latam|latinoam\w*)\b")
# For the tracks that carry no language and give it away in their title.
_IN_TITLE = [(re.compile(pattern), code) for pattern, code in (
    (r"(?i)castellano|espa[ñn]ol|spanish", "es"), (r"(?i)\benglish\b|ingl[eé]s", "en"),
    (r"(?i)fran[cç]ais|french|\bvf[fq]?\b", "fr"), (r"(?i)deutsch|german", "de"),
    (r"(?i)italian", "it"), (r"(?i)portugu", "pt"), (r"(?i)catal[aà]", "ca"))]


# ---------------------------------------------------------------------------
# The tools
# ---------------------------------------------------------------------------

def find_tool(name, variable):
    """A path in an environment variable wins; then the PATH and the places where installers leave it."""
    chosen = os.environ.get(variable)
    if chosen is not None:
        return chosen if os.path.isfile(chosen) and os.access(chosen, os.X_OK) else None
    return shutil.which(name) or shutil.which(name, path=os.pathsep.join(platforms.tool_folders()))


class Tools:
    """ffmpeg, ffprobe and what this ffmpeg can do. Asked once; look() again after installing it."""

    def __init__(self):
        self.ffmpeg = self.ffprobe = None
        self.encoders = None            # None until somebody asks
        self.hdr_filter = None
        self.look()

    def look(self):
        found = find_tool("ffmpeg", "IPTVD_FFMPEG"), find_tool("ffprobe", "IPTVD_FFPROBE")
        if found != (self.ffmpeg, self.ffprobe):
            self.ffmpeg, self.ffprobe = found
            self.encoders = None
        return self.ready

    @property
    def ready(self):
        return bool(self.ffmpeg and self.ffprobe)

    def learn(self, run=None):
        """Which encoders there are and how to turn HDR into SDR. `run` takes a command and returns its output."""
        if self.encoders is not None or not self.ffmpeg:
            return
        run = run or platforms.output
        encoders = parse_names(run([self.ffmpeg, "-hide_banner", "-encoders"]))
        if not encoders:
            return
        filters = parse_names(run([self.ffmpeg, "-hide_banner", "-filters"]))
        if b"out_transfer" in run([self.ffmpeg, "-hide_banner", "-h", "filter=scale"]):
            self.hdr_filter = "scale"
        elif {"zscale", "tonemap"} <= filters:
            self.hdr_filter = "zscale"
        for chip in ("hevc_videotoolbox", "h264_videotoolbox"):
            # A virtual Mac has them on the list, but they do not open: the only way to know is to try.
            if chip in encoders and platforms.apple_silicon() and not run(
                    [self.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=s=640x360:d=0.2", "-c:v", chip, "-f", "md5", "-"]):
                encoders.discard(chip)
        self.encoders = encoders

    def encoder(self, codec):
        """The encoder for «hevc» or «h264»: the one in an Apple chip when there is one, or x265 and x264."""
        have = self.encoders or set()
        chip = "%s_videotoolbox" % codec
        if chip in have and platforms.apple_silicon():
            return chip
        soft = "libx265" if codec == "hevc" else "libx264"
        return soft if soft in have else None

    def can_encode(self):
        """Something to optimize with. Until it has been checked, having ffmpeg is enough."""
        return self.ready and (self.encoders is None or bool(self.encoder("hevc") or self.encoder("h264")))


def parse_names(raw: bytes) -> set:
    """Names in the tables of `ffmpeg -encoders` and `ffmpeg -filters`."""
    return {m.group(1) for m in (re.match(r"^\s*[A-Z.|]{2,6}\s+([a-z0-9_]+)\s", line)
                                 for line in raw.decode("utf-8", "replace").splitlines()) if m}


# ---------------------------------------------------------------------------
# Reading a file
# ---------------------------------------------------------------------------

def probe_command(ffprobe, path) -> list:
    return [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path]


def parse_probe(raw: bytes):
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None
    return data if isinstance(data, dict) and data.get("streams") else None


def probe(ffprobe, path, timeout=180):
    return parse_probe(platforms.output(probe_command(ffprobe, path), timeout))


def streams(info, kind) -> list:
    return [s for s in (info or {}).get("streams") or [] if isinstance(s, dict) and s.get("codec_type") == kind]


def codec(stream) -> str:
    return to_str((stream or {}).get("codec_name")).lower()


def duration(info) -> float:
    return to_float(((info or {}).get("format") or {}).get("duration"), 0.0) or 0.0


def _flag(stream, name) -> bool:
    return to_int((stream.get("disposition") or {}).get(name), 0) == 1


def pick_video(info):
    """The first video that is not a cover."""
    return next((s for s in streams(info, "video") if not _flag(s, "attached_pic")), None)


def text_subtitles(info) -> list:
    return [s for s in streams(info, "subtitle") if codec(s) in TEXT_SUBTITLES]


def ratio(value, default=0.0) -> float:
    """«24000/1001» or «64:45» as a number."""
    a, sep, b = to_str(value).replace(":", "/").partition("/")
    top, bottom = to_float(a), to_float(b) if sep else 1.0
    return default if top is None or not bottom else top / bottom


def fps(video) -> float:
    for key in ("avg_frame_rate", "r_frame_rate"):
        value = ratio(video.get(key))
        if 1 <= value <= 240:
            return value
    return 25.0


def is_hdr(video) -> bool:
    return to_str(video.get("color_transfer")).lower() in ("smpte2084", "arib-std-b67")


def interlaced(video) -> bool:
    return to_str(video.get("field_order")).lower() in ("tt", "bb", "tb", "bt")


# ---------------------------------------------------------------------------
# Audio languages
# ---------------------------------------------------------------------------

def language(stream) -> str:
    """«en», «fr»… «es» is the Spanish of Spain and «es-419» that of Latin America; dubs usually come in both.
    Empty when the file does not say."""
    tags = stream.get("tags")
    tags = {str(k).lower(): v for k, v in tags.items()} if isinstance(tags, dict) else {}
    title = to_str(tags.get("title"))
    first, _, region = to_str(tags.get("language")).lower().replace("_", "-").partition("-")
    code = LANGUAGES.get(first, first)
    if len(code) != 2:
        code = "es" if _LATIN.search(title) else next((c for p, c in _IN_TITLE if p.search(title)), "")
    if code == "es" and (_LATIN.search(title) or region not in ("", "es")):
        return "es-419"
    return "pt-BR" if code == "pt" and region == "br" else code


def match(have, wanted) -> int:
    """2 = the language wanted; 1 = the same one from somewhere else; 0 = another."""
    if not have or not wanted:
        return 0
    return 2 if have == wanted else 1 if have.split("-")[0] == wanted.split("-")[0] else 0


def by_language(tracks, wanted) -> list:
    """The tracks in their order, with the wanted language first."""
    return [s for _, s in sorted(enumerate(tracks), key=lambda t: (-match(language(t[1]), wanted), t[0]))]


# ---------------------------------------------------------------------------
# To MP4
# ---------------------------------------------------------------------------

QUIET = ["-hide_banner", "-nostdin", "-y", "-loglevel", "error"]
PROGRESS = ["-progress", "pipe:1", "-nostats"]
FINISH = ["-map_metadata", "0", "-map_chapters", "0", "-movflags", "+faststart", "-max_muxing_queue_size", "4096",
          "-avoid_negative_ts", "make_zero", "-f", "mp4"]


def stream_map(tracks) -> list:
    return [arg for s in tracks for arg in ("-map", "0:%d" % (to_int(s.get("index"), 0) or 0))]


def subtitle_args(subtitles) -> list:
    args = []
    for n, s in enumerate(subtitles):
        args += ["-c:s:%d" % n, "copy" if codec(s) == "mov_text" else "mov_text",
                 "-disposition:s:%d" % n, "default+forced" if _flag(s, "forced") else "0"]
    return args


def to_mp4_args(info, src, dst, encoders, audio_lang="") -> tuple:
    """(ffmpeg arguments, whether the picture has to be encoded again). H.264 and H.265 go in as they are."""
    video = pick_video(info)
    if video is None:
        raise ValueError("no video track")
    audios = by_language(streams(info, "audio"), audio_lang)
    subtitles = text_subtitles(info)
    args = QUIET + PROGRESS + ["-i", str(src)] + stream_map([video] + audios + subtitles)
    pixels = to_str(video.get("pix_fmt")).lower()
    encoded = False
    if codec(video) == "h264" and pixels in ("yuv420p", "yuvj420p"):
        args += ["-c:v", "copy"]
    elif codec(video) == "hevc" and pixels in ("yuv420p", "yuv420p10le"):
        args += ["-c:v", "copy", "-tag:v", "hvc1"]
    else:
        encoded = True
        if "h264_videotoolbox" in (encoders or ()) and "libx264" not in encoders:
            height = to_int(video.get("height"), 0) or 0
            args += ["-c:v", "h264_videotoolbox", "-allow_sw", "1", "-pix_fmt", "yuv420p",
                     "-b:v", "10M" if height >= 1000 else "6M" if height >= 700 else "4M"]
        else:
            args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]
    for n, s in enumerate(audios):
        if codec(s) in COPY_AUDIO:
            args += ["-c:a:%d" % n, "copy"]
        else:
            surround = (to_int(s.get("channels"), 0) or 0) > 2
            args += ["-c:a:%d" % n, "aac", "-b:a:%d" % n, "384k" if surround else "192k",
                     "-ac:a:%d" % n, "6" if surround else "2"]
        args += ["-disposition:a:%d" % n, "default" if n == 0 else "0"]
    return args + subtitle_args(subtitles) + FINISH + [str(dst)], encoded


if sys.platform == "darwin":
    HARDWARE_DECODING = ["-hwaccel", "videotoolbox"]
else:
    HARDWARE_DECODING = []
