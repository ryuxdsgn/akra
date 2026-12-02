"""motion_probe.py: frame-difference stats and spike detection on synthetic frames (PIL only, no ffmpeg, no browser)."""
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "skills", "akra", "scripts"))
import motion_probe as mp  # noqa: E402

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None


def frame(level, size=(60, 40)):
    return Image.new("L", size, level)


@unittest.skipIf(Image is None, "Pillow missing")
class Diffs(unittest.TestCase):
    def test_identical_frames_zero(self):
        self.assertEqual(mp.frame_diffs([frame(100)] * 4), [0.0, 0.0, 0.0])

    def test_mean_abs_difference(self):
        d = mp.frame_diffs([frame(100), frame(110), frame(130)])
        self.assertAlmostEqual(d[0], 10.0)
        self.assertAlmostEqual(d[1], 20.0)

    def test_rgb_input_is_greyed(self):
        a = Image.new("RGB", (60, 40), (10, 10, 10))
        b = Image.new("RGB", (60, 40), (30, 30, 30))
        self.assertAlmostEqual(mp.frame_diffs([a, b])[0], 20.0)


class Analyse(unittest.TestCase):
    def test_steady_creep_has_no_spike(self):
        r = mp.analyse([2.0] * 60)
        self.assertEqual(r["spikes"], [])
        self.assertEqual(r["mean"], 2.0)
        self.assertEqual(r["max"], 2.0)

    def test_spike_detected_with_time(self):
        d = [1.0] * 60
        d[30] = 25.0
        r = mp.analyse(d, t0=10.0, fps=30)
        self.assertEqual(len(r["spikes"]), 1)
        self.assertAlmostEqual(r["spikes"][0]["t"], 10 + 31 / 30, places=2)
        self.assertEqual(r["max"], 25.0)

    def test_small_noise_under_min_diff_ignored(self):
        d = [0.0] * 40
        d[10] = 1.0
        self.assertEqual(mp.analyse(d)["spikes"], [])

    def test_cut_is_ignored(self):
        d = [1.0] * 60
        d[30] = 80.0
        t = 31 / 30
        self.assertEqual(len(mp.analyse(d, t0=0.0, fps=30)["spikes"]), 1)
        self.assertEqual(mp.analyse(d, t0=0.0, fps=30, cuts=[t])["spikes"], [])
        self.assertEqual(len(mp.analyse(d, t0=0.0, fps=30, cuts=[t + 1.0])["spikes"]), 1)

    def test_slow_ramp_is_not_a_spike(self):
        self.assertEqual(mp.analyse([1.0 + 0.1 * i for i in range(60)])["spikes"], [])

    def test_empty(self):
        self.assertEqual(mp.analyse([])["n"], 0)


@unittest.skipIf(Image is None, "Pillow missing")
class Cli(unittest.TestCase):
    def _folder(self, d, levels):
        for i, lv in enumerate(levels):
            frame(lv).save(os.path.join(d, f"f{i:04d}.png"))

    def test_exit_zero_on_smooth(self):
        with tempfile.TemporaryDirectory() as d, mock.patch("builtins.print"):
            self._folder(d, [100 + i for i in range(40)])
            self.assertEqual(mp.main(["--frames-dir", d]), 0)

    def test_exit_one_on_jump(self):
        with tempfile.TemporaryDirectory() as d, mock.patch("builtins.print"):
            self._folder(d, [100 + i for i in range(20)] + [220] + [120 + i for i in range(20)])
            self.assertEqual(mp.main(["--frames-dir", d]), 1)

    def test_cut_list_silences_the_jump(self):
        with tempfile.TemporaryDirectory() as d, mock.patch("builtins.print"):
            self._folder(d, [100 + i for i in range(20)] + [220] * 20)
            self.assertEqual(mp.main(["--frames-dir", d]), 1)
            self.assertEqual(mp.main(["--frames-dir", d, "--cuts", f"{20 / 30:.4f}"]), 0)

    def test_too_few_frames_is_usage_error(self):
        with tempfile.TemporaryDirectory() as d, mock.patch("builtins.print"), mock.patch("sys.stderr"):
            self._folder(d, [1, 2])
            self.assertEqual(mp.main(["--frames-dir", d]), 2)

    def test_range_parse(self):
        self.assertEqual(mp.parse_range("1.5,4"), (1.5, 4.0))
        with self.assertRaises(Exception):
            mp.parse_range("4,1")


if __name__ == "__main__":
    unittest.main()
