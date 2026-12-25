"""Exercise the timing, drift and fallback rules without a game installation."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from handcam_video import background, samples, stats_for_panel


class ReviewTests(unittest.TestCase):
    def test_frame_schedule(self):
        clock = np.arange(360) / 25
        args = SimpleNamespace(mode="both", fps=60, seconds=7.5)
        live, slow, hold = (times for stage, times in samples(clock, 320, args))
        self.assertEqual([len(live), len(slow), len(hold)], [480, 168, 192])
        np.testing.assert_allclose(slow, np.repeat(live[409:451], 4))
        np.testing.assert_allclose(hold, clock[320])
        args.mode = "live"
        self.assertEqual(len(list(samples(clock, 320, args))), 1)

    def test_field_ignores_single_jump(self):
        time = np.arange(250) / 25
        point = np.full((250, 2), 50.0)
        good = np.ones(len(time), dtype=bool)
        point[41] = [660, 203]
        point[130:, 0] += 25
        fixed = background(time, point, good, 5, fixed=True)
        follow = background(time, point, good, 5)
        np.testing.assert_allclose(fixed[0], fixed[-1])
        np.testing.assert_allclose(follow[41], [50, 50])
        np.testing.assert_allclose(follow[-1], [75, 50])

    def test_no_misleading_grid_percentages(self):
        ref = {"n": 8, "median_px": 1.4}
        meta = dict.fromkeys(["holdout", "paired_press", "off_press_speed_matched"], ref)
        data = {"mouse_grid": {"supported": False}}
        self.assertEqual(stats_for_panel(data, meta, "wheel")[0], "Median gap")
        data["mouse_grid"]["supported"] = True
        self.assertEqual(stats_for_panel(data, meta, "pen")[0], "Median gap")
        data["counts"] = {"pairs": 10}
        for key in ["early", "late", "linear"]:
            data["mouse_grid"][key] = {"n": 0, "off": 0}
        self.assertIsNone(stats_for_panel(data, meta, "wheel")[2][0][1])
