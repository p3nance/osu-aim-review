"""Synthetic attempts only. Run with python -m unittest discover -s tests."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import evaluate


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pred = Path(tmp.name) / "predictions.json"
        self.labels = Path(tmp.name) / "labels.json"

    def run_case(self, predictions, labels, tolerance=None):
        self.pred.write_text(json.dumps(predictions))
        self.labels.write_text(json.dumps(labels))
        return evaluate.evaluate(self.pred, self.labels, tolerance)

    def test_coverage_by_id_not_order(self):
        predictions = [
            {"id": key, "prediction": status}
            for key, status in zip(
                "ABCDEFGH", ["on", "off", "on", "off", "uncertain", "missing", "on", "uncertain"]
            )
        ]
        labels = [
            {"id": key, "label": label}
            for key, label in zip(
                "ABCDEFGHI", ["on", "off", "off", "on", "on", "off", "unknown", "unknown", "on"]
            )
        ]
        report = self.run_case(predictions[::-1], labels)
        self.assertEqual(
            report["attempts"],
            {
                "total": 9,
                "verified": 7,
                "unknown": 2,
                "decided_verified": 4,
                "coverage": 4 / 7,
                "uncertain": 2,
                "missing": 2,
                "verified_uncertain": 1,
                "verified_missing": 2,
                "tp": 1,
                "tn": 1,
                "fp": 1,
                "fn": 1,
            },
        )
        self.assertIsNone(report["timing"])
        self.assertEqual(
            [t["result"] for t in report["trials"]],
            ["tp", "tn", "fp", "fn", "uncertain", "missing", "unknown", "unknown", "missing"],
        )

    def test_unknown_never_treated_as_off(self):
        report = self.run_case([], [{"id": "A", "label": "unknown"}])
        self.assertIsNone(report["attempts"]["coverage"])
        self.assertEqual(report["attempts"]["tn"], 0)
        self.assertEqual(report["attempts"]["missing"], 1)

    def test_event_matching_no_reuse_no_cross_trial(self):
        self.run_case(
            [
                {"id": "A", "prediction": "on", "marks_ms": [200, 105, 104]},
                {"id": "B", "prediction": "off", "marks_ms": []},
            ],
            [
                {
                    "id": "A",
                    "label": "on",
                    "start_ms": 0,
                    "end_ms": 300,
                    "events": [
                        {"time_ms": 205, "sampled": False},
                        {"time_ms": 99, "sampled": True},
                    ],
                },
                {
                    "id": "B",
                    "label": "on",
                    "start_ms": 0,
                    "end_ms": 300,
                    "events": [{"time_ms": 105, "sampled": True}],
                },
            ],
            5,
        )
        cmd = [
            sys.executable,
            str(SCRIPTS / "evaluate.py"),
            "--predictions",
            str(self.pred),
            "--labels",
            str(self.labels),
            "--tolerance-ms",
            "5",
        ]
        report = json.loads(subprocess.check_output(cmd))
        self.assertEqual(
            report["timing"],
            {
                "attempts": 2,
                "tolerance_ms": 5,
                "marks": 3,
                "events": 3,
                "matched": 2,
                "sampled_events": 2,
                "matched_sampled": 1,
                "between_samples": 1,
                "matched_between_samples": 1,
                "extra_marks": 1,
                "unmatched_events": 1,
                "ambiguous_matches": 0,
            },
        )
        self.assertEqual(report["trials"][1]["timing"]["pairs"], [])

    def test_ambiguous_earliest_feasible_pair_preserves_max_count(self):
        events = [{"time_ms": 102, "sampled": True}, {"time_ms": 98, "sampled": False}]
        totals, pairs = evaluate.match_events([101, 104], events, 3)
        self.assertEqual(totals["ambiguous_matches"], 2)
        self.assertEqual([p["event_ms"] for p in pairs], [98, 102])
        totals, _ = evaluate.match_events([101], events, 3)
        self.assertEqual(totals["matched"], 1)
        self.assertEqual(totals["matched_sampled"], 0)
        self.assertEqual(totals["ambiguous_matches"], 1)
        totals, _ = evaluate.match_events([102, 102], events, 0)
        self.assertEqual(totals["extra_marks"], 1)
        self.assertEqual(totals["ambiguous_matches"], 1)

    def test_reject_bad_rosters(self):
        pred = {"id": "A", "prediction": "off"}
        ref = {"id": "A", "label": "off"}
        for predictions, labels in [
            ([], []),
            ([pred, pred], [ref]),
            ([pred], [ref, ref]),
            ([pred], [dict(ref, id="B")]),
            ([dict(pred, prediction="unsure")], [ref]),
            ([pred], [dict(ref, label=False)]),
            ([dict(pred, label="on")], [ref]),
            ([], [dict(ref, id="../bad")]),
            ([pred], [dict(ref, events=[])]),
            ([pred], {}),
            ({"A": "off"}, [ref]),
        ]:
            with (
                self.subTest(predictions=predictions, labels=labels),
                self.assertRaises(ValueError),
            ):
                self.run_case(predictions, labels)
        with self.assertRaises(ValueError):
            self.run_case([pred], [ref], 5)
        self.pred.write_text('[{"id":"A","prediction":"on","prediction":"off"}]')
        with self.assertRaisesRegex(ValueError, "duplicate JSON field"):
            evaluate.evaluate(self.pred, self.labels)

    def test_reject_incomplete_or_out_of_range_timing(self):
        pred = {"id": "A", "prediction": "uncertain", "marks_ms": [0]}
        event = {"time_ms": 0, "sampled": True}
        ref = {"id": "A", "label": "on", "start_ms": 0, "end_ms": 10, "events": [event]}
        self.assertEqual(self.run_case([pred], [ref], 0)["timing"]["matched"], 1)
        for tolerance in (None, -1, False, 1.2):
            with self.assertRaises(ValueError):
                self.run_case([pred], [ref], tolerance)
        for marks in (None, True, [False], [2.2], [10], [-1]):
            with self.subTest(marks=marks), self.assertRaises(ValueError):
                self.run_case([dict(pred, marks_ms=marks)], [ref], 5)
        for changes in (
            {"end_ms": 0},
            {"start_ms": False},
            {"events": None},
            {"events": [dict(event, time_ms=10)]},
            {"events": [{"time_ms": 0}]},
            {"events": [dict(event, sampled=1)]},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.run_case([pred], [dict(ref, **changes)], 5)
        with self.assertRaises(ValueError):
            self.run_case([], [ref], 5)
        with self.assertRaises(ValueError):
            self.run_case([pred], [{"id": "A", "label": "off"}], 5)


if __name__ == "__main__":
    unittest.main()
