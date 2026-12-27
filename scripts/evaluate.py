"""Score frozen, local blind reviews against a separately verified roster."""

import argparse
import json
import re
from bisect import bisect_left, bisect_right
from collections import Counter
from pathlib import Path


class ReviewFormatError(ValueError):
    """The JSON is inconsistent with the blind review protocol."""


def unique_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ReviewFormatError(f"duplicate JSON field {key!r}")
        obj[key] = value
    return obj


def read_rows(path, field, choices, timing_fields):
    rows = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
    if not isinstance(rows, list):
        raise ReviewFormatError(f"{field} file must be an array")
    index = {}
    required = {"id", field}
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict) or set(row) not in (required, required | timing_fields):
            raise ReviewFormatError(f"invalid fields in {field} row {i}")
        key = row["id"]
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", key):
            raise ReviewFormatError(f"invalid ID in {field} row {i}")
        if key in index:
            raise ReviewFormatError(f"duplicate ID in {field} file: {key}")
        if row[field] not in choices:
            raise ReviewFormatError(f"{key}: {field} must be one of {choices}")
        index[key] = row
    return index


def check_timing(key, marks, label):
    start, end = label["start_ms"], label["end_ms"]
    if type(start) is not int or type(end) is not int or start >= end:
        raise ReviewFormatError(f"{key}: expected integer start_ms < end_ms")
    if not isinstance(marks, list) or not isinstance(label["events"], list):
        raise ReviewFormatError(f"{key}: marks_ms and events must be arrays")
    for event in label["events"]:
        if not isinstance(event, dict) or set(event) != {"time_ms", "sampled"}:
            raise ReviewFormatError(f"{key}: each event needs time_ms and sampled")
        if type(event["sampled"]) is not bool:
            raise ReviewFormatError(f"{key}: sampled must be a boolean")
    times = [e["time_ms"] for e in label["events"]]
    if any(type(t) is not int or not start <= t < end for t in marks + times):
        raise ReviewFormatError(f"{key}: all times must be integer ms in [{start}, {end})")


def match_events(marks, events, tolerance):
    """Match earliest compatible points on two sorted timelines, each at most once."""
    marks = sorted(marks)
    events = sorted(events, key=lambda e: e["time_ms"])
    times = [e["time_ms"] for e in events]

    def ambiguous(point, candidates):
        left = bisect_left(candidates, point - tolerance)
        right = bisect_right(candidates, point + tolerance)
        return right - left > 1

    # A point too early for the next partner is too early for every later one.
    # Matching the earliest feasible pair preserves the maximum number of pairs.
    pairs = []
    i = j = 0
    while i < len(marks) and j < len(events):
        delta = marks[i] - times[j]
        if delta < -tolerance:
            i += 1
        elif delta > tolerance:
            j += 1
        else:
            pairs.append(
                {
                    "mark_ms": marks[i],
                    "event_ms": times[j],
                    "sampled": events[j]["sampled"],
                    "ambiguous": ambiguous(marks[i], times) or ambiguous(times[j], marks),
                }
            )
            i += 1
            j += 1

    sampled = sum(e["sampled"] for e in events)
    sampled_matches = sum(p["sampled"] for p in pairs)
    counts = {
        "marks": len(marks),
        "events": len(events),
        "matched": len(pairs),
        "sampled_events": sampled,
        "matched_sampled": sampled_matches,
        "between_samples": len(events) - sampled,
        "matched_between_samples": len(pairs) - sampled_matches,
        "extra_marks": len(marks) - len(pairs),
        "unmatched_events": len(events) - len(pairs),
        "ambiguous_matches": sum(p["ambiguous"] for p in pairs),
    }
    return counts, pairs


def evaluate(predictions_path, labels_path, tolerance_ms=None):
    predictions = read_rows(
        predictions_path, "prediction", ("on", "off", "uncertain", "missing"), {"marks_ms"}
    )
    labels = read_rows(
        labels_path, "label", ("on", "off", "unknown"), {"start_ms", "end_ms", "events"}
    )
    if not labels:
        raise ReviewFormatError("empty roster")
    orphan = predictions.keys() - labels.keys()
    if orphan:
        raise ReviewFormatError(f"predictions outside roster: {sorted(orphan)}")
    if tolerance_ms is not None and (type(tolerance_ms) is not int or tolerance_ms < 0):
        raise ReviewFormatError("tolerance must be a non-negative integer")

    outcomes = {("on", "on"): "tp", ("off", "off"): "tn", ("off", "on"): "fp", ("on", "off"): "fn"}
    counts = Counter()
    timing = Counter()
    trials = []
    for key, reference in labels.items():
        review = predictions.get(key, {})
        prediction = review.get("prediction", "missing")
        label = reference["label"]
        result = "unknown" if label == "unknown" else outcomes.get((label, prediction), prediction)
        counts[result] += 1
        trial = {"id": key, "prediction": prediction, "label": label, "result": result}
        if ("events" in reference) != ("marks_ms" in review):
            raise ReviewFormatError(f"{key}: timing requires both marks_ms and reference events")
        if "events" in reference:
            if tolerance_ms is None:
                raise ReviewFormatError("declare --tolerance-ms for timing evaluation")
            check_timing(key, review["marks_ms"], reference)
            totals, pairs = match_events(review["marks_ms"], reference["events"], tolerance_ms)
            timing["attempts"] += 1
            timing.update(totals)
            trial["timing"] = {**totals, "pairs": pairs}
        trials.append(trial)

    if tolerance_ms is not None and not timing:
        raise ReviewFormatError("tolerance supplied without any timing data")
    verified = len(labels) - counts["unknown"]
    decided = sum(counts[name] for name in outcomes.values())
    attempts = {
        "total": len(labels),
        "verified": verified,
        "unknown": counts["unknown"],
        "decided_verified": decided,
        "coverage": decided / verified if verified else None,
        "uncertain": sum(t["prediction"] == "uncertain" for t in trials),
        "missing": sum(t["prediction"] == "missing" for t in trials),
        "verified_uncertain": counts["uncertain"],
        "verified_missing": counts["missing"],
        **{name: counts[name] for name in outcomes.values()},
    }
    return {
        "attempts": attempts,
        "timing": {"tolerance_ms": tolerance_ms, **timing} if timing else None,
        "trials": trials,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--predictions", required=True, type=Path, help="frozen JSON predictions")
    parser.add_argument("--labels", required=True, type=Path, help="independent JSON roster")
    parser.add_argument("--tolerance-ms", type=int, help="predeclared inclusive event tolerance")
    args = parser.parse_args()
    try:
        report = evaluate(args.predictions, args.labels, args.tolerance_ms)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
