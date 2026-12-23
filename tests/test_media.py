"""The ffmpeg commands that turn a download into an MP4."""
from unittest import mock

from iptv_downloader import media

from .helpers import Case

ENCODERS = {"libx264", "libx265", "aac"}


def stream(index, kind, codec, lang=None, title=None, flags=(), **more):
    tags = {k: v for k, v in (("language", lang), ("title", title)) if v}
    return dict({"index": index, "codec_type": kind, "codec_name": codec, "tags": tags,
                 "disposition": {flag: 1 for flag in flags}}, **more)


def video(codec="h264", pixels="yuv420p", **more):
    return stream(0, "video", codec, **dict({"pix_fmt": pixels, "width": 1280, "height": 720}, **more))


def option(args, name):
    return args[args.index(name) + 1]


def maps(args):
    return [args[i + 1] for i, a in enumerate(args) if a == "-map"]


class ToMp4(Case):
    def convert(self, *streams, encoders=ENCODERS, lang=""):
        return media.to_mp4_args({"streams": list(streams), "format": {"duration": "20.0"}}, "in.mkv", "out.mp4", encoders, lang)

    def test_the_picture_goes_in_as_it_is(self):
        cover = stream(0, "video", "mjpeg", flags=["attached_pic"])
        args, encoded = self.convert(cover, dict(video(), index=1), stream(2, "audio", "ac3", "eng", channels=6),
                                     stream(3, "audio", "ac3", "spa", channels=2), stream(4, "subtitle", "subrip", "spa"), lang="es")
        self.assertFalse(encoded)
        self.assertEqual(maps(args), ["0:1", "0:3", "0:2", "0:4"])          # no cover; the preferred language, first
        self.assertEqual([option(args, o) for o in ("-c:v", "-c:a:0", "-c:a:1", "-c:s:0")], ["copy"] * 3 + ["mov_text"])
        self.assertEqual([option(args, "-disposition:a:%d" % n) for n in (0, 1)], ["default", "0"])
        self.assertNotIn("-tag:v", args)
        self.assertEqual(option(args, "-movflags"), "+faststart")
        self.assertEqual(args[-1], "out.mp4")

    def test_h265_gets_the_tag_apple_asks_for(self):
        args, encoded = self.convert(video("hevc", "yuv420p10le", codec_tag_string="hev1"), stream(1, "audio", "eac3", channels=6))
        self.assertFalse(encoded)
        self.assertEqual((option(args, "-c:v"), option(args, "-tag:v"), option(args, "-c:a:0")), ("copy", "hvc1", "copy"))

    def test_what_has_to_be_encoded_again(self):
        for picture in (video("mpeg4"), video("vc1"), video("h264", "yuv420p10le"), video("hevc", "yuv422p10le")):
            args, encoded = self.convert(picture, stream(1, "audio", "mp3", channels=2))
            self.assertTrue(encoded)
            self.assertEqual((option(args, "-c:v"), option(args, "-pix_fmt")), ("libx264", "yuv420p"))
            self.assertEqual((option(args, "-c:a:0"), option(args, "-b:a:0"), option(args, "-ac:a:0")), ("aac", "192k", "2"))

    def test_without_x264(self):
        for height, rate in ((1080, "10M"), (720, "6M"), (576, "4M")):
            args, _ = self.convert(video("mpeg4", height=height), encoders={"h264_videotoolbox"})
            self.assertEqual((option(args, "-c:v"), option(args, "-b:v")), ("h264_videotoolbox", rate))

    def test_surround_that_mp4_does_not_take(self):
        args, encoded = self.convert(video(), stream(1, "audio", "dts", channels=6))
        self.assertFalse(encoded)
        self.assertEqual((option(args, "-c:a:0"), option(args, "-b:a:0"), option(args, "-ac:a:0")), ("aac", "384k", "6"))

    def test_subtitles_made_of_pictures_stay_out(self):
        args, _ = self.convert(video(), stream(1, "subtitle", "hdmv_pgs_subtitle"), stream(2, "subtitle", "ass", flags=["forced"]),
                               stream(3, "subtitle", "dvd_subtitle"), stream(4, "subtitle", "whatever"))
        self.assertEqual(maps(args), ["0:0", "0:2"])
        self.assertEqual(option(args, "-disposition:s:0"), "default+forced")

    def test_nothing_to_see(self):
        for streams in ([], [stream(0, "audio", "aac")], [stream(0, "video", "png", flags=["attached_pic"])]):
            with self.assertRaises(ValueError):
                self.convert(*streams)


class Languages(Case):
    def test_codes_and_titles(self):
        for lang, title, code in (
                ("spa", None, "es"), ("cas", None, "es"), ("es", "Lat", "es-419"), ("es-419", None, "es-419"),
                ("es-MX", None, "es-419"), (None, "Español Castellano", "es"), (None, "Latino", "es-419"),
                ("und", "English 5.1", "en"), ("ger", None, "de"), ("deu", None, "de"), ("fre", None, "fr"), (None, "VF", "fr"),
                ("pt-br", None, "pt-BR"), ("por", None, "pt"), ("xyz", None, ""), (None, None, "")):
            self.assertEqual(media.language(stream(1, "audio", "aac", lang, title)), code, (lang, title))

    def test_the_wanted_one_first_then_its_sister(self):
        tracks = [stream(1, "audio", "aac", "eng"), stream(2, "audio", "aac", "spa", "Latino"),
                  stream(3, "audio", "aac", "fre"), stream(4, "audio", "aac", "und", "Castellano")]

        def order(wanted):
            return [s["index"] for s in media.by_language(tracks, wanted)]
        self.assertEqual(order("es"), [4, 2, 1, 3])
        self.assertEqual(order("es-419"), [2, 4, 1, 3])
        self.assertEqual(order("fr"), [3, 1, 2, 4])
        self.assertEqual(order(""), [1, 2, 3, 4])


class Reading(Case):
    def test_numbers_of_a_file(self):
        self.assertAlmostEqual(media.fps({"avg_frame_rate": "24000/1001"}), 23.976, 3)
        self.assertEqual(media.fps({"avg_frame_rate": "0/0", "r_frame_rate": "50/1"}), 50)
        self.assertEqual(media.fps({}), 25)
        self.assertEqual([media.ratio(v, 1.0) for v in ("64:45", "0:1", "x", None, "4:0")], [64 / 45, 0.0, 1.0, 1.0, 1.0])
        self.assertTrue(media.is_hdr({"color_transfer": "smpte2084"}))
        self.assertTrue(media.interlaced({"field_order": "tt"}))
        self.assertFalse(media.interlaced({"field_order": "progressive"}))
        self.assertIsNone(media.parse_probe(b"not json"))
        self.assertIsNone(media.parse_probe(b'{"format": {}}'))

    def test_what_this_ffmpeg_can_do(self):
        def ffmpeg(argv):
            if "-encoders" in argv:
                return b" V....D libx264   H.264\n V....D libx265   H.265\n A....D aac   AAC\n V....D hevc_videotoolbox   H.265\n"
            if "-filters" in argv:
                return b" TS.. zscale  V->V  x\n .S. tonemap  V->V  y\n"
            return b"scale AVOptions: out_transfer" if "filter=scale" in argv else b"MD5=0"

        def learn(silicon, run):
            tools = media.Tools()
            tools.ffmpeg, tools.encoders = "ffmpeg", None
            with mock.patch.object(media.platforms, "apple_silicon", return_value=silicon):
                tools.learn(run)
                return tools.encoder("hevc"), tools.encoder("h264"), tools.hdr_filter
        self.assertEqual(learn(False, ffmpeg), ("libx265", "libx264", "scale"))
        self.assertEqual(learn(True, ffmpeg), ("hevc_videotoolbox", "libx264", "scale"))
        self.assertEqual(learn(True, lambda argv: b"" if "md5" in argv else ffmpeg(argv))[0], "libx265")     # a virtual Mac
        self.assertEqual(learn(False, lambda argv: b"" if "filter=scale" in argv else ffmpeg(argv))[2], "zscale")
        self.assertEqual(learn(False, lambda argv: b""), (None, None, None))
