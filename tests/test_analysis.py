"""Synthetic checks for replay parsing, clock alignment and motion calibration."""

import hashlib
import json
import lzma
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

TESTS = Path(__file__).resolve().parent
SCRIPTS = TESTS.parent / "scripts"
sys.path[:0] = [str(SCRIPTS), str(TESTS)]

import analyze
import camera
from make_demo import chart, replay_bytes, samples


class ReplayTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        job = Path(tmp.name)
        self.osr = job / "play.osr"
        self.osu = job / "chart.osu"
        data = chart()
        self.osu.write_bytes(data)
        self.osr.write_bytes(replay_bytes(data, *samples()[:3]))

    def measure(self, **updates):
        args = {
            "input": self.osr,
            "map": self.osu,
            "blind": True,
            "rate": None,
            "hr": False,
            "ez": False,
            "cs": None,
            "screen": (1920, 1080),
            "mouse_grid": True,
            "area": None,
        }
        args.update(updates)
        return analyze.analyse(SimpleNamespace(**args))

    def test_exact_map_bytes(self):
        data = self.osu.read_bytes()
        digest = hashlib.md5(data, usedforsecurity=False).hexdigest()
        modified = data.replace(b"\n", b"\r\n")
        self.osu.write_bytes(modified)
        with self.assertRaises(ValueError):
            self.measure()
        archive = self.osu.with_suffix(".osz")
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("chart.osu", modified)
            z.writestr("other/actual.osu", data)
        self.assertEqual(analyze.map_bytes(archive, digest), data)
        self.assertFalse((archive.parent / "other").exists())

    def test_extension_is_blind_until_reveal(self):
        original = self.measure()
        extra = {"mods": [{"acronym": "DT"}, {"acronym": "AA"}]}
        block = lzma.compress(json.dumps(extra).encode(), format=lzma.FORMAT_ALONE)
        with self.osr.open("ab") as fh:
            fh.write(struct.pack("<I", len(block)) + block)
        blind = self.measure()
        self.assertEqual(original[0], blind[0])
        np.testing.assert_array_equal(original[1], blind[1])
        self.assertEqual(original[2:], blind[2:])
        revealed = self.measure(blind=False)
        self.assertEqual(revealed[0]["rate"], 1.5)
        self.assertEqual(revealed[0]["counts"]["eligible"], blind[0]["counts"]["eligible"])
        self.assertTrue(any("assisted" in s.lower() for s in revealed[0]["warnings"]))

    def test_grid_requires_baseline_and_known_targets(self):
        summary, _, _, jumps = self.measure()
        grid = summary["mouse_grid"]
        self.assertTrue(grid["supported"])
        self.assertGreater(grid["early"]["n"], 0)
        self.assertEqual(grid["early"]["off"], 0)
        self.assertGreater(grid["late"]["off"], 0)
        self.assertGreater(sum(j["eligible"] for j in jumps), 0)
        scaled, *_ = self.measure(screen=(1280, 720))
        self.assertFalse(scaled["mouse_grid"]["supported"])
        basic, _, objects, jumps = self.measure(map=None)
        self.assertIn("click_controls", basic)
        self.assertNotIn("mouse_grid", basic)
        self.assertFalse(objects or jumps or basic["recommendations_ms"])


class TimingTests(unittest.TestCase):
    def test_manual_anchor_units(self):
        clock, _, fit = camera.manual_model(SimpleNamespace(anchor=[[2, 1000]], rate=1.5))
        self.assertEqual(clock(4), 4000)
        self.assertFalse(fit["independent_validation"])
        with self.assertRaises(ValueError):
            camera.manual_model(SimpleNamespace(anchor=[[0, 0], [1, 1100], [2, 1000]]))

    def test_audio_alignment_sign_and_coverage(self):
        noise = np.random.default_rng(24).normal(0, 0.1, 14 * 12000)
        delayed = np.r_[np.zeros(2400), noise]
        args = SimpleNamespace(cam="cam", reference="game", ref_zero_ms=-2000, rate=1.5)
        with patch.object(camera, "decode", side_effect=[noise, delayed]):
            clock, supported, fit = camera.audio_model(args)
        self.assertAlmostEqual(clock(3), 2800, delta=0.1)
        self.assertTrue(supported(3))
        self.assertFalse(supported(20))
        self.assertGreater(fit["held_out_count"], 1)
        self.assertLess(fit["held_out_abs_ms_p50_p90"][1], 0.1)

    def test_fixed_projection_during_lag_search(self):
        # On a circle, a change in lag can masquerade as a rotation.
        t = np.arange(0, 8, 0.02)
        rt = np.arange(0, 10001, 10)
        xy = np.c_[np.sin(rt / 130), np.cos(rt / 130)] * 120 + [220, 213]
        projection = np.array([[0.30, 0.10], [-0.10, 0.42]])
        wheel = xy[100:900:2] @ projection + [520, 311]
        with tempfile.TemporaryDirectory() as td:
            job = Path(td)
            (job / "summary.json").write_text(json.dumps({"md5": "f" * 32}))
            np.savetxt(
                job / "replay.csv",
                np.c_[rt, xy, np.zeros(len(rt))],
                delimiter=",",
                header="t_ms,x,y,keys",
                comments="",
            )
            np.savetxt(
                job / "cam.csv",
                np.c_[t, t * 1000 + 1064, wheel, np.ones(len(t))],
                delimiter=",",
                header="camera_s,map_ms,x,y,confidence",
                comments="",
            )
            out = job / "fit"
            subprocess.run(
                [
                    sys.executable,
                    SCRIPTS / "motion.py",
                    "--analysis",
                    job,
                    "--tracks",
                    job / "cam.csv",
                    "--out",
                    out,
                    "--matrix",
                    *map(str, projection.ravel()),
                ],
                stdout=subprocess.PIPE,
                check=True,
            )
            result = json.loads((out / "motion.json").read_text())
            fit = np.genfromtxt(out / "motion.csv", delimiter=",", names=True)
        self.assertAlmostEqual(result["lag_ms"], 64, delta=0.25)
        self.assertLess(result["holdout"]["median_px"], 0.01)
        self.assertFalse(result["warnings"])
        earliest = fit["start_index"][fit["heldout"] == 1].min()
        self.assertGreater(t[int(earliest)], result["calibration_camera_s"][1] + 0.25)


if __name__ == "__main__":
    unittest.main()
