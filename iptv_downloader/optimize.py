"""Fitting a video to a screen: sizes, qualities, ffmpeg arguments and the estimate of what it will weigh.

Nothing here runs or writes anything, so it can be tested without videos. The thread that does the work is in
optimizing.py.
"""
from __future__ import annotations

import bisect
import itertools
import math

from .common import msg, to_int, to_str
from .media import (FINISH, HARDWARE_DECODING, PROGRESS, QUIET, by_language, codec, duration, fps, interlaced, is_hdr,
                    language, match, pick_video, ratio, stream_map, streams, subtitle_args, text_subtitles)

LEVELS = ("best", "balanced", "small")
AUDIOS = ("all", "one")
ORIGINALS = ("trash", "keep")
# Quality for the encoder in Apple chips (-q:v, higher is better) and for x265 and x264 (-crf, lower is better).
# The values of a row score about the same in VMAF, so a level looks alike with any of them. `box` shrinks the screen:
# at arm's length, three quarters of a phone's pixels look like all of them.
QUALITY = {
    "best": {"hevc_videotoolbox": 67, "libx265": 20, "h264_videotoolbox": 72, "libx264": 21, "box": 1.0},
    "balanced": {"hevc_videotoolbox": 60, "libx265": 23, "h264_videotoolbox": 64, "libx264": 24, "box": 1.0},
    "small": {"hevc_videotoolbox": 52, "libx265": 27, "h264_videotoolbox": 54, "libx264": 27, "box": 0.72},
}
GOP_S = 5                   # seconds between key frames; ffmpeg's default doubles the weight at the same quality
EDGE_S = 5                  # start and end are measured apart: some openings weigh as much as whole minutes
SAMPLES = 48                # one-second pieces spread over the rest
EVEN = 0.3                  # share of the pieces placed without looking at what each second weighs
MIN_SAVING = 0.15           # below this it is not offered
GIVE_UP = 0.97              # a result heavier than this share of the original is thrown away


def fitted_size(video, box) -> tuple:
    """(width, height, whether it has to be scaled): fits in the box, square pixels, never enlarged."""
    w, h = to_int(video.get("width"), 0) or 0, to_int(video.get("height"), 0) or 0
    if w <= 0 or h <= 0:
        raise ValueError("unknown picture size")
    pixel = ratio(video.get("sample_aspect_ratio"), 1.0)
    if not 0.2 < pixel < 5:
        pixel = 1.0
    shown_w, shown_h = w * pixel, float(h)
    if any(abs(to_int(d.get("rotation"), 0) or 0) in (90, 270)
           for d in video.get("side_data_list") or [] if isinstance(d, dict)):
        shown_w, shown_h = shown_h, shown_w         # ffmpeg hands over the frame already turned
    long, short = box
    box_w, box_h = (long, short) if shown_w >= shown_h else (short, long)
    k = min(1.0, box_w / shown_w, box_h / shown_h)
    out_w, out_h = max(2, int(round(shown_w * k / 2)) * 2), max(2, int(round(shown_h * k / 2)) * 2)
    return out_w, out_h, k < 1.0 or abs(pixel - 1.0) > 0.001 or bool(w % 2 or h % 2)


def box_for(device, level) -> tuple:
    k = QUALITY[level]["box"]
    return int(device["long"] * k), int(device["short"] * k)


def _needs_sdr(video, device) -> bool:
    return is_hdr(video) and not (device["codec"] == "hevc" and device["hdr"])


def refusal(info, device, tools):
    """Why this file cannot be optimized for this device, as a message, or None."""
    video = pick_video(info)
    if video is None:
        return msg("opt.no_video")
    if tools.encoder(device["codec"]) is None:
        return msg("opt.no_encoder", codec=device["codec"])
    for side in video.get("side_data_list") or []:
        if isinstance(side, dict) and "dovi" in to_str(side.get("side_data_type")).lower():
            if to_int(side.get("dv_profile")) == 5 or to_int(side.get("dv_bl_signal_compatibility_id"), 1) == 0:
                return msg("opt.dolby_vision")
    if _needs_sdr(video, device) and device["codec"] == "h264" and not tools.hdr_filter:
        return msg("opt.no_tone_mapping")
    return None


def audio_plan(info, device, level, audio, audio_lang="", encoders=()) -> list:
    """Tracks that stay, the preferred language first: [{stream, bps, copy, opts}]."""
    tracks = by_language(streams(info, "audio"), audio_lang)
    if audio == "one" and tracks and match(language(tracks[0]), audio_lang):
        tracks = tracks[:1]
    encoder = "aac_at" if "aac_at" in (encoders or ()) else "aac"
    plan = []
    for s in tracks:
        name = codec(s)
        channels = to_int(s.get("channels"), 0) or 2
        bps = to_int(s.get("bit_rate"), 0) or 0
        surround = channels > 2
        if level == "best":
            target = 384000 if surround else 256000
            copy = name == "aac" or (device["dolby"] and name in ("ac3", "eac3"))
        else:
            if level == "balanced":
                target = 256000 if surround else 160000 if channels == 2 else 96000
            else:
                target = 64000 if channels == 1 else 128000
            copy = name == "aac" and (level == "balanced" or not surround) and 0 < bps <= target * 1.1
        if copy:
            plan.append({"stream": s, "copy": True, "opts": [("c", "copy")],
                         "bps": bps or {"ac3": 448000, "eac3": 640000}.get(name, 192000)})
            continue
        opts = [("c", encoder), ("b", "%dk" % (target // 1000))]
        if surround and level == "small":
            # In floating point and with a limiter: plain «-ac 2» lowers the volume by some 6 dB.
            opts.append(("filter", "aformat=sample_fmts=fltp:channel_layouts=stereo,alimiter=limit=0.97:level=0"))
        elif surround:
            opts.append(("ac", "6"))
        if (to_int(s.get("sample_rate"), 0) or 0) > 48000:
            opts.append(("ar", "48000"))
        plan.append({"stream": s, "copy": False, "opts": opts, "bps": target})
    return plan


def video_args(video, device, level, tools) -> list:
    w, h, scale = fitted_size(video, box_for(device, level))
    encoder = tools.encoder(device["codec"])
    to_sdr = _needs_sdr(video, device) and tools.hdr_filter
    deep = device["codec"] == "hevc" and (device["hdr"] or (is_hdr(video) and not to_sdr))
    chain = ["bwdif=mode=send_frame:deint=interlaced"] if interlaced(video) else []
    if scale or to_sdr == "scale":
        chain.append("scale=%d:%d:flags=lanczos%s" % (
            w, h, ":out_color_matrix=bt709:out_primaries=bt709:out_transfer=bt709:intent=perceptual"
            if to_sdr == "scale" else ""))
        chain.append("setsar=1")
    if to_sdr == "zscale":
        chain.append("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=0,"
                     "zscale=t=bt709:m=bt709:r=tv,format=yuv420p")
    args = ["-vf", ",".join(chain)] if chain else []
    quality = str(QUALITY[level][encoder])
    gop = str(max(1, int(round(fps(video) * GOP_S))))
    if encoder == "hevc_videotoolbox":
        args += ["-c:v", encoder, "-allow_sw", "1", "-profile:v", "main10" if deep else "main", "-q:v", quality,
                 "-g", gop, "-pix_fmt", "p010le" if deep else "nv12"]
    elif encoder == "h264_videotoolbox":
        args += ["-c:v", encoder, "-allow_sw", "1", "-profile:v", "high", "-q:v", quality, "-g", gop,
                 "-pix_fmt", "nv12"]
    elif encoder == "libx265":
        args += ["-c:v", encoder, "-preset", "fast", "-crf", quality, "-pix_fmt",
                 "yuv420p10le" if deep else "yuv420p", "-x265-params", "log-level=error:keyint=%s" % gop]
    else:
        args += ["-c:v", encoder, "-preset", "fast", "-crf", quality, "-g", gop, "-pix_fmt", "yuv420p"]
    return args + (["-tag:v", "hvc1"] if device["codec"] == "hevc" else [])


def optimize_args(info, src, dst, device, level, audio, audio_lang, tools, hardware=True) -> tuple:
    """(ffmpeg arguments, audio plan) of the whole video."""
    video = pick_video(info)
    if video is None:
        raise ValueError("no video track")
    plan = audio_plan(info, device, level, audio, audio_lang, tools.encoders)
    subtitles = text_subtitles(info)
    args = QUIET + PROGRESS + (HARDWARE_DECODING if hardware else []) + ["-i", str(src)]
    args += stream_map([video] + [p["stream"] for p in plan] + subtitles) + video_args(video, device, level, tools)
    for n, p in enumerate(plan):
        for opt, value in p["opts"]:
            args += ["-%s:a:%d" % (opt, n), value]
        args += ["-disposition:a:%d" % n, "default" if n == 0 else "0"]
    return args + subtitle_args(subtitles) + FINISH + [str(dst)], plan


# ---------------------------------------------------------------------------
# What it will weigh, without doing it
# ---------------------------------------------------------------------------

def packet_load(text) -> list:
    """Bytes of video per second, from a «second,size» list by ffprobe."""
    load = []
    for line in text.splitlines():
        at, _, size = line.partition(b",")
        try:
            t, n = int(float(at)), int(size.split(b",")[0])
        except ValueError:
            continue
        if 0 <= t < 100000:
            load.extend([0] * (t + 1 - len(load)))
            load[t] += n
    return load


def sample_windows(length, load=()) -> list:
    """Pieces to encode for the estimate, [(start, seconds, seconds it stands for)]: both ends and many of one
    second. Some scenes weigh ten times more than others, and those that weigh in the original weigh in the result
    too, so they come up more often and each one stands for less."""
    if length <= 2 * EDGE_S + SAMPLES:
        return [(0.0, length, length)]
    middle = length - 2 * EDGE_S
    n = int(middle)
    load = list(load[EDGE_S:EDGE_S + n])
    total = sum(load)
    if len(load) == n and total > 0:
        chance = [EVEN / n + (1 - EVEN) * x / total for x in load]
    else:
        chance = [1.0 / n] * n
    reach = list(itertools.accumulate(chance))
    out = [(at, float(EDGE_S), float(EDGE_S)) for at in (0.0, length - EDGE_S)]
    for k in range(SAMPLES):
        # In leaps: if it has to stop early, what is measured already covers the whole video.
        i = min(n - 1, bisect.bisect_right(reach, ((k * 29) % SAMPLES + 0.5) / SAMPLES))
        out.append((float(EDGE_S + i), 1.0, middle / n / chance[i] / SAMPLES))
    return out


def sample_args(info, src, start, seconds, outs, device, tools, hardware=True) -> list:
    """Encodes a piece at every level at once and writes down what each frame weighs. outs: {level: path}."""
    video = pick_video(info)
    args = QUIET + (HARDWARE_DECODING if hardware else [])
    args += ["-ss", "%.3f" % start, "-t", "%.3f" % seconds, "-i", str(src)]
    for level, dst in outs.items():
        args += stream_map([video]) + video_args(video, device, level, tools)
        args += ["-an", "-sn", "-dn", "-f", "framecrc", str(dst)]
    return args


def frame_sizes(path) -> list:
    """Frame sizes from an output in ffmpeg's «framecrc» format."""
    with open(path, encoding="ascii", errors="replace") as f:
        rows = [line.split(",") for line in f if not line.startswith("#")]
    return [to_int(r[4], 0) or 0 for r in rows if len(r) > 5]


def video_bytes(sizes, windows, rate) -> float:
    """Bytes of video for the whole title. sizes: frame sizes of the first windows."""
    if len(windows) == 1:
        return float(sum(sizes[0]))
    # Every piece starts with a key frame, which in the whole video only comes every GOP_S seconds.
    gop = max(1.0, rate * GOP_S)
    parts = [(x[0] + (gop - 1) * sum(x[1:]) / (len(x) - 1)) / gop * w[2]
             for x, w in zip(sizes[2:], windows[2:]) if len(x) > 1]
    if not parts:
        raise ValueError("nothing to measure")
    return sum(sizes[0]) + sum(sizes[1]) + sum(parts) * rate * SAMPLES / len(parts)


def estimates(info, device, bytes_by_level, pixels_per_s, audio_lang="", encoders=()) -> dict:
    """{level: {all, one, secs}}: bytes with every audio track or just one, and seconds of work."""
    video, length = pick_video(info), duration(info)
    out = {}
    for level in LEVELS:
        w, h, _ = fitted_size(video, box_for(device, level))
        row = {}
        for audio in AUDIOS:
            bps = sum(p["bps"] for p in audio_plan(info, device, level, audio, audio_lang, encoders))
            row[audio] = int((bytes_by_level[level] + bps * length / 8) * 1.005)
        row["secs"] = int(math.ceil(length * fps(video) * w * h / pixels_per_s)) if pixels_per_s else None
        out[level] = row
    return out


def saves(estimate, size, level, audio) -> bool:
    """Whether that choice would weigh less. Without an estimate nobody knows, so it is worth trying."""
    weight = ((estimate or {}).get(level) or {}).get(audio)
    return not weight or not size or weight < size * GIVE_UP


def worth_it(estimate, size) -> bool:
    weight = ((estimate or {}).get("balanced") or {}).get("all")
    return not weight or not size or weight <= size * (1 - MIN_SAVING)


def problem_with(before, after, tracks, wanted_codec):
    """What is wrong with a result, as a message, or None. It is checked before touching the original."""
    if not after:
        return msg("opt.bad_unreadable")
    video_in, video_out = pick_video(before), pick_video(after)
    if video_out is None or codec(video_out) != wanted_codec:
        return msg("opt.bad_no_video")
    if len(streams(after, "audio")) != tracks:
        return msg("opt.bad_audio")
    long_in, long_out = duration(before), duration(after)
    if long_out <= 0 or abs(long_in - long_out) > max(2.0, long_in * 0.01):
        return msg("opt.bad_length")
    frames_in, frames_out = to_int(video_in.get("nb_frames"), 0) or 0, to_int(video_out.get("nb_frames"), 0) or 0
    if frames_in and frames_out and not interlaced(video_in) and frames_out < frames_in * 0.98:
        return msg("opt.bad_frames")
    return None


def describe(info) -> dict:
    """What the page tells about a file: minutes, picture and audio tracks."""
    video = pick_video(info) or {}
    return {"minutes": max(1, int(round(duration(info) / 60))),
            "video": {"width": to_int(video.get("width"), 0) or 0, "height": to_int(video.get("height"), 0) or 0,
                      "codec": codec(video), "hdr": is_hdr(video)},
            "audios": [{"lang": language(s), "channels": to_int(s.get("channels"), 0) or 0,
                        "atmos": "atmos" in to_str(s.get("profile")).lower()} for s in streams(info, "audio")]}
