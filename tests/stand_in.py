"""Takes the place of ffmpeg and ffprobe, so the tests can choose how long they take and how they fail.

Its «videos» are files whose first line says what ffprobe would say of them. How big the result is, how long it takes
and what goes wrong is read from the file named in IPTVD_TEST_PLAN, which also collects every call.
"""
import json
import os
import sys
import time

FRAMES = 14385


def write(path, size, info):
    first = (json.dumps(info) + "\n").encode()
    with open(path, "wb") as f:
        f.write(first + b"0" * max(0, size - len(first)))


def ffprobe(args):
    with open(args[-1], "rb") as f:
        print(f.readline().decode("utf-8", "replace"))


def ffmpeg(args, plan):
    if plan.get("no_chip") and "-hwaccel" in args:
        return "this chip cannot decode it"
    if args[-1] == "-":                                     # playing a second of the result
        return "Invalid NAL unit" if plan.get("damaged") else None
    if "framecrc" in args:                                  # a sample at the three levels
        time.sleep(plan.get("sample_takes", 0))
        if plan.get("no_samples"):
            return "no samples"
        for path, size in zip([args[n + 1] for n, a in enumerate(args) if a == "framecrc"], plan["samples"]):
            with open(path, "w") as f:
                f.write("#tb 0: 1/24\n" + "0, 0, 0, 1, %d, 0x0\n" % size * 24)
        return None
    if plan.get("fails"):
        return plan["fails"]
    for step in range(1, 5):
        time.sleep(plan.get("takes", 0) / 4)
        # out_time runs ahead from the start, as it does when there are subtitles
        print("frame=%d\nout_time_us=590000000\ntotal_size=%d\nprogress=continue" % (
            FRAMES * step // 5, plan["size"] * step // 4), flush=True)
    with open(args[args.index("-i") + 1], "rb") as f:
        info = json.loads(f.readline())
    tracks = sum(a.startswith("-disposition:a") for a in args)
    video = [s for s in info["streams"] if s["codec_type"] == "video"]
    video[0]["codec_name"] = "hevc"
    info["streams"] = video + [s for s in info["streams"] if s["codec_type"] == "audio"][:tracks]
    if plan.get("short"):
        info["format"]["duration"] = "10"
    write(args[-1], plan["size"], info)


if __name__ == "__main__":
    arguments = sys.argv[1:]
    if "ffprobe" in os.path.basename(sys.argv[0]):
        ffprobe(arguments)
    else:
        where = os.environ["IPTVD_TEST_PLAN"]
        with open(where + ".calls", "a") as calls:
            calls.write(json.dumps(arguments) + "\n")
        with open(where) as f:
            wrong = ffmpeg(arguments, json.load(f))
        if wrong:
            sys.exit(wrong)
