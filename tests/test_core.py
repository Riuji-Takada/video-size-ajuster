"""UI に依存しないロジックのテスト（標準ライブラリの unittest のみで実行可能）。

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from video_size_adjuster import config
from video_size_adjuster.estimate import effective_audio_kbps, estimate_size, target_video_kbps
from video_size_adjuster.ffmpeg import build_command
from video_size_adjuster.formatting import default_output_path, format_duration, format_size
from video_size_adjuster.models import ConvertSettings, Resolution, VideoInfo
from video_size_adjuster.probe import _parse_rate, _rotation
from video_size_adjuster.resolution import fps_options, resolution_options

H264, H265 = config.CODECS


def make_info(**kw) -> VideoInfo:
    base = dict(path=Path("in.mov"), width=1920, height=1080, duration=100.0, fps=30.0,
                size_bytes=200_000_000, video_kbps=8000, audio_kbps=192, has_audio=True,
                codec="h264")
    base.update(kw)
    return VideoInfo(**base)


def make_settings(**kw) -> ConvertSettings:
    base = dict(resolution=Resolution(1280, 720, "720p"), bpp=0.08, fps=None,
                audio_kbps=128, codec=H264)
    base.update(kw)
    return ConvertSettings(**base)


class ResolutionOptionsTest(unittest.TestCase):
    def sizes(self, w, h):
        return [(r.width, r.height) for r in resolution_options(w, h)]

    def test_full_hd(self):
        self.assertEqual(self.sizes(1920, 1080)[:4],
                         [(1920, 1080), (1600, 900), (1280, 720), (960, 540)])

    def test_first_is_original(self):
        first = resolution_options(1920, 1080)[0]
        self.assertTrue(first.is_original)
        self.assertIn("元のサイズ", first.label)

    def test_all_even_and_same_aspect(self):
        for w, h in [(1920, 1080), (1080, 1920), (1440, 1080), (2560, 1080), (1080, 1080)]:
            for rw, rh in self.sizes(w, h):
                self.assertEqual((rw % 2, rh % 2), (0, 0), (w, h, rw, rh))
                self.assertAlmostEqual(rw / rh, w / h, places=6, msg=(w, h, rw, rh))

    def test_never_upscale(self):
        for rw, rh in self.sizes(1280, 720):
            self.assertLessEqual(rw, 1280)

    def test_portrait(self):
        self.assertIn((720, 1280), self.sizes(1080, 1920))

    def test_approximate_ratio(self):
        # 1366×768 は 16:9 に近いが厳密には 683:384 → 近似サイズに ≈ が付く
        labels = [r.label for r in resolution_options(1366, 768)]
        self.assertTrue(any("720p≈" in label for label in labels))

    def test_odd_size_is_trimmed(self):
        first = resolution_options(641, 361)[0]
        self.assertEqual((first.width, first.height), (640, 360))
        self.assertFalse(first.is_original)  # 切り詰めるのでスケーリングが必要

    def test_small_video_gets_percent_fallback(self):
        self.assertGreaterEqual(len(resolution_options(320, 240)), 2)


class FpsOptionsTest(unittest.TestCase):
    def test_ntsc(self):
        values = [v for _, v in fps_options(59.94)]
        self.assertEqual(values, [None, 30.0, 24.0, 15.0])

    def test_no_near_duplicate(self):
        # 29.97 fps の動画に「30 fps」は出さない
        values = [v for _, v in fps_options(29.97)]
        self.assertEqual(values, [None, 24.0, 15.0])


class EstimateTest(unittest.TestCase):
    def test_formula(self):
        # 0.08 × 1280 × 720 × 30 / 1000 = 2211.84 kbps
        self.assertAlmostEqual(target_video_kbps(make_info(), make_settings()), 2211.84)

    def test_h265_is_smaller(self):
        info = make_info()
        self.assertLess(estimate_size(info, make_settings(codec=H265)),
                        estimate_size(info, make_settings(codec=H264)))

    def test_capped_by_source_bitrate(self):
        info = make_info(video_kbps=1000)
        self.assertEqual(target_video_kbps(info, make_settings(bpp=0.12)), 1000)

    def test_minimum_bitrate(self):
        s = make_settings(resolution=Resolution(16, 16, "tiny"))
        self.assertEqual(target_video_kbps(make_info(), s), config.MIN_VIDEO_KBPS)

    def test_audio(self):
        info = make_info(audio_kbps=96)
        self.assertEqual(effective_audio_kbps(info, make_settings(audio_kbps=128)), 96)
        self.assertEqual(effective_audio_kbps(info, make_settings(audio_kbps=None)), 0)
        self.assertEqual(effective_audio_kbps(make_info(has_audio=False), make_settings()), 0)

    def test_size(self):
        info = make_info(duration=10)
        s = make_settings()
        expected = int((2211.84 + 128) * 1000 / 8 * 10 * config.CONTAINER_OVERHEAD)
        self.assertEqual(estimate_size(info, s), expected)


class BuildCommandTest(unittest.TestCase):
    def test_scale_and_audio(self):
        cmd = build_command("ffmpeg", make_info(), make_settings(), Path("out.mp4"))
        self.assertIn("scale=1280:720:flags=lanczos", cmd)
        self.assertEqual(cmd[cmd.index("-b:v") + 1], "2211k")
        self.assertEqual(cmd[cmd.index("-b:a") + 1], "128k")
        self.assertEqual(cmd[-1], "out.mp4")

    def test_original_size_no_filter(self):
        s = make_settings(resolution=Resolution(1920, 1080, "orig", is_original=True))
        cmd = build_command("ffmpeg", make_info(), s, Path("out.mp4"))
        self.assertNotIn("-vf", cmd)

    def test_fps_and_no_audio(self):
        s = make_settings(fps=24.0, audio_kbps=None)
        cmd = build_command("ffmpeg", make_info(), s, Path("out.mp4"))
        self.assertIn("scale=1280:720:flags=lanczos,fps=24", cmd)
        self.assertIn("-an", cmd)
        self.assertNotIn("-c:a", cmd)

    def test_h265(self):
        cmd = build_command("ffmpeg", make_info(), make_settings(codec=H265), Path("out.mp4"))
        self.assertEqual(cmd[cmd.index("-c:v") + 1], "libx265")
        self.assertIn("hvc1", cmd)


class FormattingTest(unittest.TestCase):
    def test_size(self):
        self.assertEqual(format_size(1023), "1023 B")
        self.assertEqual(format_size(1024), "1.0 KB")
        self.assertEqual(format_size(5 * 1024 ** 2), "5.0 MB")

    def test_duration(self):
        self.assertEqual(format_duration(61), "1:01")
        self.assertEqual(format_duration(3661), "1:01:01")
        self.assertEqual(format_duration(-5), "0:00")

    def test_output_path_avoids_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "会議.mov"
            first = default_output_path(src)
            self.assertEqual(first.name, "会議_変換後.mp4")
            first.touch()
            self.assertEqual(default_output_path(src).name, "会議_変換後(2).mp4")

    def test_output_dir(self):
        with tempfile.TemporaryDirectory() as d:
            out = default_output_path(Path("C:/x/a.mov"), Path(d))
            self.assertEqual(out.parent, Path(d))


class ProbeHelpersTest(unittest.TestCase):
    def test_parse_rate(self):
        self.assertAlmostEqual(_parse_rate("30000/1001"), 29.97, places=2)
        self.assertEqual(_parse_rate("25"), 25.0)
        self.assertEqual(_parse_rate("0/0"), 0.0)
        self.assertEqual(_parse_rate(None), 0.0)

    def test_rotation(self):
        self.assertEqual(_rotation({"side_data_list": [{"rotation": -90}]}), -90)
        self.assertEqual(_rotation({"tags": {"rotate": "90"}}), 90)
        self.assertEqual(_rotation({}), 0)


if __name__ == "__main__":
    unittest.main()
