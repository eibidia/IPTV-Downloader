"""Sizes, qualities and estimates. None of this runs ffmpeg."""
from types import SimpleNamespace

from iptv_downloader import optimize
from iptv_downloader.devices import Devices

from .helpers import Case
from .test_media import maps, option, stream
from .test_media import video as any_video

PHONE = Devices().from_list("iphone-17-pro")            # 2622 x 1206, HDR, Dolby audio
PLAIN = Devices.by_hand("own-1", "Old tablet", 1280, 800, "h264")
SDR = Devices.by_hand("own-2", "Monitor", 1920, 1080)
ALL = {"libx265", "libx264", "hevc_videotoolbox", "h264_videotoolbox", "aac", "aac_at"}
SPA = {"lang": "spa", "channels": 6}
ENG = {"lang": "eng", "channels": 6}


def tools(*encoders, hdr="scale"):
    """An ffmpeg with these encoders for «hevc» and «h264»."""
    have = {"hevc": next((e for e in encoders if e in ("hevc_videotoolbox", "libx265")), None),
            "h264": next((e for e in encoders if e in ("h264_videotoolbox", "libx264")), None)}
    return SimpleNamespace(encoder=have.get, encoders=set(encoders) | {"aac"}, hdr_filter=hdr)


CHIP, SOFT = tools("hevc_videotoolbox", "h264_videotoolbox"), tools("libx265", "libx264")


def video(**more):
    return any_video("h264", **dict({"width": 1920, "height": 800, "avg_frame_rate": "24000/1001"}, **more))


def probe(*streams, duration=600.0):
    return {"streams": list(streams) or [video()], "format": {"duration": str(duration)}}


def dolby_vision(profile, compatible):
    return video(side_data_list=[{"side_data_type": "DOVI configuration record", "dv_profile": profile,
                                  "dv_bl_signal_compatibility_id": compatible}])


HDR = {"color_transfer": "smpte2084", "pix_fmt": "yuv420p10le", "codec": "hevc"}


class Sizes(Case):
    def fit(self, box=(2670, 1878), **more):
        return optimize.fitted_size(video(**more), box)

    def test_never_enlarges(self):
        self.assertEqual(self.fit(), (1920, 800, False))
        self.assertEqual(self.fit(width=640, height=360), (640, 360, False))

    def test_fits_the_screen_whatever_its_shape(self):
        self.assertEqual(self.fit(width=3840, height=2160), (2670, 1502, True))
        self.assertEqual(self.fit(width=2880, height=2160), (2504, 1878, True))         # 4:3: the height decides
        self.assertEqual(self.fit(width=2160, height=3840), (1502, 2670, True))         # filmed upright
        self.assertEqual(self.fit((2622, 1206), width=1920, height=1080), (1920, 1080, False))
        self.assertEqual(self.fit((2622, 1206), width=3840, height=2160), (2144, 1206, True))

    def test_the_lightest_level_uses_a_smaller_box(self):
        self.assertEqual(optimize.box_for(PHONE, "balanced"), (2622, 1206))
        self.assertEqual(optimize.box_for(PHONE, "small"), (1887, 868))

    def test_pixels_that_are_not_square(self):
        self.assertEqual(self.fit(width=720, height=576, sample_aspect_ratio="64:45"), (1024, 576, True))
        self.assertEqual(self.fit(sample_aspect_ratio="0:1"), (1920, 800, False))       # it does not say

    def test_turned_or_odd(self):
        turned = [{"side_data_type": "Display Matrix", "rotation": -90}]
        self.assertEqual(self.fit(width=1920, height=1080, side_data_list=turned), (1080, 1920, False))
        self.assertEqual(self.fit(width=1279, height=719), (1280, 720, True))
        with self.assertRaises(ValueError):
            self.fit(width=0, height=0)


class Refusals(Case):
    def why(self, info, device=PHONE, with_=SOFT):
        found = optimize.refusal(info, device, with_)
        return found and found["id"]

    def test_reasons(self):
        self.assertIsNone(self.why(probe()))
        self.assertEqual(self.why(probe(stream(0, "audio", "aac"))), "opt.no_video")
        self.assertEqual(self.why(probe(), PHONE, tools("libx264")), "opt.no_encoder")
        self.assertIsNone(self.why(probe(), PLAIN, tools("libx264")))

    def test_dolby_vision_without_a_normal_layer(self):
        self.assertEqual(self.why(probe(dolby_vision(5, 0))), "opt.dolby_vision")
        self.assertIsNone(self.why(probe(dolby_vision(8, 1))))

    def test_hdr_for_h264_needs_a_filter(self):
        hdr = probe(video(**{k: v for k, v in HDR.items() if k != "codec"}))
        self.assertIsNone(self.why(hdr, PLAIN))
        self.assertEqual(self.why(hdr, PLAIN, tools("libx264", hdr=None)), "opt.no_tone_mapping")


class Audio(Case):
    def plan(self, level, audio, *tracks, device=PHONE, lang="es", encoders=ALL):
        return optimize.audio_plan(probe(video(), *tracks), device, level, audio, lang, encoders)

    def test_the_best_level_copies_dolby_where_it_plays(self):
        tracks = stream(1, "audio", "eac3", **SPA), stream(2, "audio", "dts", **ENG)
        plan = self.plan("best", "all", *tracks)
        self.assertEqual([(p["copy"], p["bps"]) for p in plan], [(True, 640000), (False, 384000)])
        self.assertEqual(plan[1]["opts"], [("c", "aac_at"), ("b", "384k"), ("ac", "6")])
        self.assertEqual([p["copy"] for p in self.plan("best", "all", *tracks, device=SDR)], [False, False])

    def test_the_middle_one_keeps_the_surround(self):
        plan = self.plan("balanced", "all", stream(1, "audio", "eac3", **SPA), stream(2, "audio", "ac3", **dict(ENG, channels=2)),
                         encoders={"aac"})
        self.assertEqual(plan[0]["opts"], [("c", "aac"), ("b", "256k"), ("ac", "6")])
        self.assertEqual(plan[1]["opts"], [("c", "aac"), ("b", "160k")])

    def test_the_lightest_mixes_to_stereo_without_losing_volume(self):
        plan = self.plan("small", "all", stream(1, "audio", "eac3", **SPA))
        opts = dict(plan[0]["opts"])
        self.assertEqual(plan[0]["bps"], 128000)
        self.assertNotIn("ac", opts)
        self.assertIn("fltp", opts["filter"])
        self.assertIn("alimiter", opts["filter"])

    def test_aac_that_is_already_light(self):
        light = stream(1, "audio", "aac", **dict(SPA, channels=2, bit_rate="128000"))
        self.assertTrue(self.plan("balanced", "all", light)[0]["copy"])
        self.assertTrue(self.plan("small", "all", light)[0]["copy"])
        self.assertFalse(self.plan("small", "all", stream(1, "audio", "aac", **dict(SPA, bit_rate="120000")))[0]["copy"])
        self.assertFalse(self.plan("balanced", "all", stream(1, "audio", "aac", **dict(SPA, channels=2)))[0]["copy"])

    def test_only_my_language(self):
        eng, lat = stream(1, "audio", "ac3", **ENG), stream(2, "audio", "ac3", **dict(SPA, title="Latino"))
        spa, more = stream(3, "audio", "aac", **SPA), stream(4, "audio", "ac3", **SPA)

        def order(audio, *tracks, lang="es"):
            return [p["stream"]["index"] for p in self.plan("balanced", audio, *tracks, lang=lang)]
        self.assertEqual(order("all", eng, lat, spa, more), [3, 4, 2, 1])
        self.assertEqual(order("one", eng, lat, spa, more), [3])
        self.assertEqual(order("one", eng, lat), [2])
        self.assertEqual(order("one", eng, spa, lang="fr"), [1, 3])         # not there: nothing is taken away
        self.assertEqual(order("one"), [])


class Commands(Case):
    def build(self, info, device=PHONE, level="balanced", audio="all", with_=CHIP, hardware=False, lang="es"):
        return optimize.optimize_args(info, "in.mp4", "out.mp4", device, level, audio, lang, with_, hardware)

    def test_the_whole_command(self):
        info = probe(video(), stream(1, "audio", "ac3", **ENG), stream(2, "audio", "eac3", **SPA),
                     stream(3, "subtitle", "mov_text", "spa", flags=["forced"]), stream(4, "subtitle", "hdmv_pgs_subtitle"),
                     stream(5, "data", "bin_data"))
        args, plan = self.build(info)
        self.assertEqual(maps(args), ["0:0", "0:2", "0:1", "0:3"])
        self.assertEqual(len(plan), 2)
        self.assertEqual([option(args, o) for o in ("-c:v", "-tag:v", "-pix_fmt", "-q:v", "-g")],
                         ["hevc_videotoolbox", "hvc1", "p010le", str(optimize.QUALITY["balanced"]["hevc_videotoolbox"]), "120"])
        self.assertEqual([option(args, "-disposition:a:%d" % n) for n in (0, 1)], ["default", "0"])
        self.assertEqual((option(args, "-c:s:0"), option(args, "-disposition:s:0")), ("copy", "default+forced"))
        self.assertEqual((option(args, "-movflags"), args[-1]), ("+faststart", "out.mp4"))
        self.assertNotIn("-vf", args)

    def test_quality_goes_down_with_the_level(self):
        for device, with_, name, up in ((PHONE, CHIP, "-q:v", True), (PLAIN, CHIP, "-q:v", True), (PHONE, SOFT, "-crf", False),
                                        (PLAIN, SOFT, "-crf", False)):
            values = [int(option(self.build(probe(), device, level, with_=with_)[0], name)) for level in optimize.LEVELS]
            self.assertEqual(values, sorted(values, reverse=up))

    def test_every_encoder(self):
        for device, with_, codec, pixels in ((PHONE, SOFT, "libx265", "yuv420p10le"), (SDR, SOFT, "libx265", "yuv420p"),
                                             (PLAIN, SOFT, "libx264", "yuv420p"), (PLAIN, CHIP, "h264_videotoolbox", "nv12"),
                                             (SDR, CHIP, "hevc_videotoolbox", "nv12")):
            args, _ = self.build(probe(), device, with_=with_)
            self.assertEqual((option(args, "-c:v"), option(args, "-pix_fmt")), (codec, pixels))
            self.assertEqual("-tag:v" in args, device["codec"] == "hevc")

    def test_filters(self):
        args, _ = self.build(probe(video(width=1920, height=1080, field_order="tt", avg_frame_rate="25/1")))
        self.assertIn("bwdif", option(args, "-vf"))
        self.assertEqual(option(args, "-g"), "125")
        args, _ = self.build(probe(video(width=3840, height=2160)))
        self.assertEqual(option(args, "-vf"), "scale=2144:1206:flags=lanczos,setsar=1")

    def test_hdr_stays_only_where_it_shows(self):
        hdr = probe(any_video(**dict(HDR, width=1920, height=1080)))
        self.assertNotIn("-vf", self.build(hdr, PHONE)[0])
        args, _ = self.build(hdr, SDR)
        self.assertIn("out_transfer=bt709", option(args, "-vf"))
        self.assertEqual(option(args, "-pix_fmt"), "nv12")
        args, _ = self.build(hdr, PLAIN, with_=tools("libx264", hdr="zscale"))
        self.assertIn("tonemap=tonemap=hable", option(args, "-vf"))
        args, _ = self.build(hdr, SDR, with_=tools("libx265", hdr=None))        # with no filter, ten bits keep it whole
        self.assertEqual(option(args, "-pix_fmt"), "yuv420p10le")

    def test_samples(self):
        args = optimize.sample_args(probe(), "in.mp4", 12.5, 1.0, {"best": "a", "balanced": "b", "small": "c"}, PHONE, SOFT, False)
        self.assertEqual((option(args, "-ss"), option(args, "-t")), ("12.500", "1.000"))
        self.assertEqual(maps(args), ["0:0"] * 3)
        self.assertEqual([args[i + 1] for i, a in enumerate(args) if a == "framecrc"], ["a", "b", "c"])


class Estimates(Case):
    def test_where_the_pieces_come_from(self):
        pieces = optimize.sample_windows(7200)
        self.assertEqual(pieces[:2], [(0.0, 5.0, 5.0), (7195.0, 5.0, 5.0)])
        self.assertEqual(len(pieces), 2 + optimize.SAMPLES)
        self.assertTrue(all(5 <= at and at + n <= 7195 for at, n, _ in pieces[2:]))
        self.assertAlmostEqual(sum(stands for *_, stands in pieces), 7200)
        early = sorted(at for at, *_ in pieces[2:14])               # a dozen already covers the whole video
        self.assertLess(max(b - a for a, b in zip([0] + early, early + [7200])), 7200 / 4)
        self.assertEqual(optimize.sample_windows(30), [(0.0, 30, 30)])

    def test_heavy_scenes_are_looked_at_more(self):
        load = [1000] * 3600 + [9000] * 3600
        pieces = optimize.sample_windows(7200, load)
        light, heavy = [p for p in pieces[2:] if p[0] < 3600], [p for p in pieces[2:] if p[0] >= 3600]
        self.assertGreater(len(heavy), 2.5 * len(light))
        self.assertGreater(light[0][2], 3 * heavy[0][2])
        sizes = [[1000 * 5], [9000 * 5]] + [[load[int(at)] / 24] * 24 for at, *_ in pieces[2:]]
        self.assertAlmostEqual(optimize.video_bytes(sizes, pieces, 24) / sum(load), 1, delta=0.02)
        for useless in ([], [5] * 100, [0] * 7200):
            self.assertEqual(optimize.sample_windows(7200, useless), optimize.sample_windows(7200))

    def test_key_frames_only_count_when_they_come(self):
        pieces = optimize.sample_windows(1000)
        flat = [[10] * 120] * 2 + [[10] * 24] * 48
        self.assertAlmostEqual(optimize.video_bytes(flat, pieces, 24), 240000)
        self.assertAlmostEqual(optimize.video_bytes(flat[:14], pieces, 24), 240000)         # it had to stop early
        keys = [[610] + [10] * 119] * 2 + [[610] + [10] * 23] * 48
        self.assertAlmostEqual(optimize.video_bytes(keys, pieces, 24), 24000 * (610 + 119 * 10) / 120)
        opening = [[90000] * 120, [10] * 120] + [[10] * 24] * 48
        self.assertAlmostEqual(optimize.video_bytes(opening, pieces, 24), 120 * 90000 + (24000 - 120) * 10)
        self.assertEqual(optimize.video_bytes([[5, 6, 7]], optimize.sample_windows(0.1), 24), 18)
        with self.assertRaises(ValueError):
            optimize.video_bytes([[1], [1], [], []], pieces, 24)

    def test_reading_what_ffmpeg_writes(self):
        self.assertEqual(optimize.packet_load(b"0.000000,10\n1.500000,7\n0.040000,5\nN/A,9\n{\"a\": 1}\n3.0,1,K\n"), [15, 7, 0, 1])
        path = self.file("x.txt", b"#software: Lavf\n0,   0,   0,   1,   32173, 0x8df4\n0,  1,  1,  1,  1020, 0x11aa, F=0x0\n")
        self.assertEqual(optimize.frame_sizes(path), [32173, 1020])

    def test_sizes_and_time(self):
        info = probe(video(), stream(1, "audio", "eac3", **SPA), stream(2, "audio", "eac3", **ENG), duration=1000)
        weigh = optimize.estimates(info, PHONE, {"best": 250e6, "balanced": 125e6, "small": 62.5e6}, 1920 * 800 * 200, "es", {"aac"})
        self.assertEqual(weigh["balanced"]["all"], int((1e6 + 2 * 256000) * 125 * 1.005))
        self.assertEqual(weigh["balanced"]["one"], int((1e6 + 256000) * 125 * 1.005))
        self.assertEqual(weigh["best"]["all"], int((2e6 + 2 * 640000) * 125 * 1.005))
        self.assertEqual(weigh["balanced"]["secs"], 120)            # 23.976 frames a second for 1000 s, at 200
        self.assertTrue(weigh["best"]["all"] > weigh["balanced"]["all"] > weigh["small"]["all"])

    def test_when_it_is_worth_it(self):
        def worth(share):
            return optimize.worth_it({"balanced": {"all": share}}, 1000)
        self.assertEqual([worth(n) for n in (300, 850, 851, 1200)], [True, True, False, False])
        self.assertTrue(optimize.worth_it(None, 1000))              # nobody knows
        self.assertFalse(optimize.saves({"best": {"all": 980}}, 1000, "best", "all"))
        self.assertTrue(optimize.saves({"best": {"all": 900}}, 1000, "best", "all"))


class Checking(Case):
    def problem(self, tracks=1, codec="hevc", frames="1000", duration="600.1", wanted="hevc"):
        before = probe(video(nb_frames="1000"), stream(1, "audio", "ac3", **SPA))
        after = {"streams": [any_video(codec, nb_frames=frames), stream(1, "audio", "aac", **SPA)], "format": {"duration": duration}}
        found = optimize.problem_with(before, after, tracks, wanted)
        return found and found["id"]

    def test_before_touching_the_original(self):
        self.assertIsNone(self.problem())
        self.assertIsNone(self.problem(codec="h264", wanted="h264"))
        self.assertEqual(self.problem(tracks=2), "opt.bad_audio")
        self.assertEqual(self.problem(duration="500"), "opt.bad_length")
        self.assertEqual(self.problem(frames="900"), "opt.bad_frames")
        self.assertEqual(self.problem(codec="h264"), "opt.bad_no_video")
        self.assertEqual(optimize.problem_with(probe(), None, 0, "hevc")["id"], "opt.bad_unreadable")
