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
import motion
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
        self.assertIsNone(scaled["mouse_grid"]["late_minus_early_per_jump"])
        basic, _, objects, jumps = self.measure(map=None)
        self.assertIn("click_controls", basic)
        self.assertNotIn("mouse_grid", basic)
        self.assertFalse(objects or jumps or basic["recommendations_ms"])

    def test_legacy_metadata_is_ignored_in_blind_mode(self):
        original = self.measure()[0]
        raw = bytearray(self.osr.read_bytes())
        # Fixed synthetic header, empty player name and score hash.
        for flag in (128, 2048, 8192):
            with self.subTest(flag=flag):
                struct.pack_into("<I", raw, 60, flag)
                self.osr.write_bytes(raw)
                self.assertEqual(self.measure()[0], original)
                notes = self.measure(blind=False)[0]["warnings"]
                self.assertTrue(any("Assisted" in note for note in notes))

    def export(self):
        job = self.osr.parent / "analysis"
        subprocess.run(
            [
                sys.executable,
                SCRIPTS / "analyze.py",
                self.osr,
                "--blind",
                "--map",
                self.osu,
                "--mouse-grid",
                "--screen",
                "1920",
                "1080",
                "--out",
                job,
            ],
            stdout=subprocess.PIPE,
            check=True,
        )
        return job

    def test_grid_trace_reconstructs_counts(self):
        job = self.export()
        info = json.loads((job / "summary.json").read_text())["mouse_grid"]
        trace = np.genfromtxt(job / "grid.csv", delimiter=",", names=True)
        raw = np.genfromtxt(job / "replay.csv", delimiter=",", names=True)
        np.testing.assert_array_equal(raw["t_ms"][trace["sample_index"].astype(int)], trace["t_ms"])
        self.assertEqual(trace["preplay"].sum(), info["preplay_n"])
        early = set(trace["jump_object_index"][trace["early"] == 1])
        late = set(trace["jump_object_index"][trace["late"] == 1])
        self.assertNotIn(0, early | late)
        self.assertEqual(len(early & late), info["paired_jumps"])
        self.assertEqual(info["late_minus_early_per_jump"]["median"], 1)
        self.assertEqual(info["exit"]["off"], 0)
        self.assertGreater(info["entry"]["off"], 0)
        for key in ["early", "late", "exit", "entry", "linear"]:
            self.assertGreater(info[key]["n"], 0)
            self.assertEqual(info[key]["n"], trace[key].sum())
            self.assertEqual(info[key]["off"], trace[key] @ trace["off"])
            self.assertIsNone(info["same_length_60_90px"][key]["fraction"])

    def test_sweep_uses_common_controls_and_physical_time(self):
        times = np.arange(0.0, 110, 10)
        previous = np.maximum(0, np.arange(len(times)) - 1)

        def pos(t):
            return np.c_[(t / 10) ** 2, np.zeros(len(t))]

        xy = pos(times)
        report, lower, common = motion.sweep(
            times,
            0.01,
            1.5,
            pos,
            lambda t: (t[previous] >= 0) & (t <= 95),
            previous,
            np.eye(2),
            xy - xy[previous],
            xy + [30, 0],
            np.array([3, 7]),
            np.array([5, 9]),
        )
        self.assertEqual(common, {3})
        self.assertTrue(np.isnan(lower[9]))
        self.assertEqual(report["nominal_pairs"], 2)
        self.assertEqual(report["common_pairs"], 1)
        self.assertEqual(report["toward_target_sign"], "touches_or_crosses_zero")
        self.assertEqual([r["replay_shift_ms"] for r in report["scenarios"]], [-5, 0, 5])
        for row in report["scenarios"]:
            self.assertEqual(row["toward_target"]["n"], 1)
            self.assertAlmostEqual(row["toward_target"]["median_px"], row["replay_shift_ms"] * 0.3)
        self.assertEqual(motion.sign_check([None]), "unavailable")

    def test_ambiguous_exposure_and_bad_windows(self):
        job = self.export()
        t, xy, keys, wheel = samples()
        # Simulate another action just after the key down at 6.72 s.
        keys[t == 6730] = 3
        keep = (t <= 8100) | (t >= 8220)
        np.savetxt(
            job / "replay.csv",
            np.c_[t, xy, keys][keep],
            comments="",
            delimiter=",",
            header="t_ms,x,y,keys",
        )
        np.savetxt(
            job / "tracks.csv",
            np.c_[t / 1000.0, t, wheel, t != 7080][::4],
            comments="",
            delimiter=",",
            header="camera_s,map_ms,x,y,confidence",
        )
        args = SimpleNamespace(
            analysis=job,
            tracks=job / "tracks.csv",
            out=job / "motion",
            lag_ms=0,
            window_ms=80,
            calibration=None,
            matrix=None,
            confidence=0.65,
        )
        with patch("builtins.print"):
            motion.compute(args)
        meta = json.loads((args.out / "motion.json").read_text())
        self.assertEqual(meta["ambiguous_presses_excluded"], 1)
        windows = np.genfromtxt(args.out / "motion.csv", delimiter=",", names=True)
        for end in (7120, 8240):
            self.assertEqual(windows["valid"][windows["map_ms"] == end].item(), 0)
        hits = np.genfromtxt(args.out / "presses.csv", delimiter=",", names=True)
        self.assertNotIn(6720, hits["press_ms"])
        sensitivity = meta["timing_sensitivity"]
        self.assertGreater(sensitivity["common_pairs"], 0)
        self.assertEqual(sensitivity["common_pairs"], hits["common_to_all_shifts"].sum())
        press = t[(keys & ~np.r_[keys[0], keys[:-1]]) != 0]
        for s in hits["control_camera_s"]:
            if np.isfinite(s):
                self.assertFalse(((press >= s * 1000 - 108.8) & (press <= s * 1000 + 28.8)).any())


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
