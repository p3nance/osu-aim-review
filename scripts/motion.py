"""Compare camera and replay deltas with a fixed transform and a held-out interval."""

import argparse
import csv
import hashlib
import json
from pathlib import Path

import numpy as np


def rows(file):
    if not file.is_file():
        return []
    with file.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def length(z):
    return np.linalg.norm(z, axis=-1)


def closest(t, u):
    return np.searchsorted((t[:-1] + t[1:]) * 0.5, u)


def model(x, y):
    """Row vectors, multiplied by the same 2x2 matrix for the whole clip."""
    A = np.linalg.lstsq(x, y, rcond=None)[0]
    for _ in range(4):
        d = length(x @ A - y)
        wt = (1 + (d / max(0.5, np.median(d))) ** 2) ** (-0.35)
        A = np.linalg.lstsq(x * wt[:, None], y * wt[:, None], rcond=None)[0]
    return A


def require(ok, text):
    if not ok:
        raise SystemExit(text)


def quantiles(v):
    v = v[np.isfinite(v)]
    return {
        "n": len(v),
        "median_px": float(np.median(v)) if len(v) else None,
        "p90_px": float(np.percentile(v, 90)) if len(v) else None,
    }


def projection(residual, direction):
    norm = length(direction)
    return np.divide(
        (residual * direction).sum(axis=-1),
        norm,
        out=np.full(norm.shape, np.nan),
        where=norm > 1e-6,
    )


def sign_check(values):
    """Sensitivity to the tested shifts only. No statistical significance implied."""
    if not values or any(v is None for v in values):
        return "unavailable"
    if min(values) > 0:
        return "positive"
    if max(values) < 0:
        return "negative"
    return "touches_or_crosses_zero"


def sweep(tm, step, rate, pos, playable, p, matrix, dy, centers, paired, controls):
    """Move the whole replay clock. Keep the camera exposures, transform and pairs fixed."""
    shifts = sorted({0.0, -5.0, 5.0, -round(step * 500, 6), round(step * 500, 6)})
    common = np.ones(len(paired), dtype=bool)
    cases = []
    half_min = np.full(len(tm), np.inf)
    for shift in shifts:
        times = tm + shift * rate
        supported = playable(times)
        xy = pos(times)
        residual = (xy - xy[p]) @ matrix - dy
        gap = length(residual)
        if shift == 0 or abs(shift) == round(step * 500, 6):
            half_min = np.minimum(half_min, np.where(supported, gap, np.nan))
        direction = (centers[paired] - xy[p[paired]]) @ matrix
        toward = projection(residual[paired], direction)
        common &= supported[paired] & supported[controls] & np.isfinite(toward)
        cases.append((shift, gap[paired] - gap[controls], toward))
    rows = [
        {
            "replay_shift_ms": shift,
            "paired_difference": quantiles(diff[common]),
            "toward_target": quantiles(toward[common]),
        }
        for shift, diff, toward in cases
    ]
    return (
        {
            "nominal_pairs": len(paired),
            "common_pairs": int(common.sum()),
            "paired_difference_sign": sign_check(
                [r["paired_difference"]["median_px"] for r in rows]
            ),
            "toward_target_sign": sign_check([r["toward_target"]["median_px"] for r in rows]),
            "scenarios": rows,
        },
        half_min,
        set(paired[common]),
    )


def compute(a):
    data = a.analysis
    names = ("motion.csv", "presses.csv", "motion.json")
    require(not any((a.out / f).exists() for f in names), "Choose a fresh output directory")
    require(
        0 <= a.confidence <= 1 and 10 <= a.window_ms <= 500, "Check confidence and window length"
    )
    checksum = hashlib.sha256((data / "replay.csv").read_bytes()).hexdigest()
    summary = json.loads((data / "summary.json").read_text())
    r = np.genfromtxt(data / "replay.csv", delimiter=",", names=True, encoding="utf-8-sig")
    rt = np.atleast_1d(r["t_ms"])
    require(len(rt) > 10 and (np.diff(rt) >= 0).all(), "Need a monotonic, nonempty replay")
    one = np.r_[np.diff(rt) > 0, True]
    rx = np.c_[r["x"], r["y"]][one]
    rt = rt[one]
    require(len(rt) >= 2 and np.isfinite(rx).all(), "Need finite replay positions over time")
    h = np.genfromtxt(a.tracks, delimiter=",", names=True, encoding="utf-8-sig", ndmin=1)
    if "duplicate" in h.dtype.names:
        h = h[h["duplicate"] == 0]
    t = h["camera_s"]
    clock = h["map_ms"]
    w = np.c_[h["x"], h["y"]]
    require(
        len(t) >= 40 and (np.diff(t) > 0).all() and (np.diff(clock) > 0).all(),
        "Need ≥40 distinct, chronological camera frames and a strictly increasing map clock",
    )
    step = np.median(np.diff(t))
    rate = (clock[-1] - clock[0]) / (1000 * (t[-1] - t[0]))
    require(0.05 < rate < 5, "Check map_ms units, clock rate or offset")
    good = (h["confidence"] >= a.confidence) & np.isfinite(w).all(1)
    z = np.arange(len(t))
    p = closest(t, t - a.window_ms / 1000)
    window = t - t[p]

    # All intervening observations must be trustworthy, including both ends.
    def clean(flag):
        v = np.r_[0, np.cumsum(~flag)]
        return (v[1:] - v[p]) == 0

    jump = length(np.diff(w, axis=0))
    js = jump[good[1:] & good[:-1]]
    require(len(js) > 20, "Insufficient reliable tracking")
    limit = max(10, np.percentile(js, 95) * 2.75)
    select = clean(good) & clean(np.r_[True, (np.diff(t) <= 1.9 * step) & (jump <= limit)])
    select &= (
        (window >= 0.53 * a.window_ms / 1000) & (window <= 1.47 * a.window_ms / 1000) & (p < z)
    )
    obj = rows(data / "objects.csv")

    # Open exclusion intervals allow a window to end on the last real sample before a gap.
    dropped = np.flatnonzero(np.diff(rt) > max(48, 3.5 * np.median(np.diff(rt))))
    blocked = [(rt[j], rt[j + 1]) for j in dropped]
    last = 0
    for o in obj:
        lo, hi = float(o["object_ms"]), float(o["end_ms"])
        if lo > last + 1400:
            blocked.append((last + 300, lo - 50))
        if o["type"] == "spinner":
            blocked.append((np.nextafter(lo - 20, -np.inf), np.nextafter(hi + 180, np.inf)))
        last = max(last, hi)
    blocked.sort()
    starts = np.array([lo for lo, hi in blocked])
    ends = np.maximum.accumulate([-np.inf] + [hi for lo, hi in blocked])

    def playable(tm):
        keep = (tm[p] >= rt[0]) & (tm <= rt[-1])
        if obj:
            keep &= (tm[p] >= float(obj[0]["object_ms"])) & (tm <= last + 80)
        return keep & (tm[p] >= ends[np.searchsorted(starts, tm)])

    dy = w - w[p]
    movement = length(dy)
    initial = select & playable(clock)
    noise = max(0.8, 0.18 * np.median(movement[initial])) if initial.any() else 1.0
    energetic = initial & (movement > noise)
    require(energetic.sum() >= 50, "Too few moving, well-tracked windows. Check ROI, sync and map")
    a1, b1 = a.calibration or [t[0], np.quantile(t[energetic], 0.35)]
    require(0 <= a1 < b1 <= t[-1] + step, "Calibration bounds must be camera seconds")
    train = energetic & (t[p] >= a1) & (t <= b1)
    # Avoid overlapping training windows or leakage into the validation clip.
    held = (t[p] > b1 + 0.25) | (t < a1 - 0.25)
    require(
        train.sum() >= 25 and (held & energetic).sum() >= 20,
        "Insufficient calibration or holdout movement",
    )

    def pos(tm):
        return np.column_stack([np.interp(tm, rt, x) for x in rx.T])

    # A supplied projection must stay fixed while fitting lag too. A free rotation
    # can absorb real timing offsets, especially during a curved movement.
    fixed_matrix = np.asarray(a.matrix).reshape(2, 2) if a.matrix is not None else None
    if fixed_matrix is not None:
        require(np.isfinite(fixed_matrix).all(), "Matrix values must be finite")

    # A lag candidate may move an endpoint outside the replay or over a dropped sample.
    def solve(lag):
        tm = clock - lag * rate
        matched = train & playable(tm)
        if matched.sum() < max(25, 0.80 * train.sum()):
            return np.inf, None
        x = pos(tm[matched]) - pos(tm[p[matched]])
        y = dy[matched]
        A = model(x, y) if fixed_matrix is None else fixed_matrix
        gap = length(x @ A - y)
        return float(np.mean(np.minimum(gap, np.percentile(length(y), 65)))), A

    if a.lag_ms is None:
        require(1 <= a.search_ms <= 2000, "Choose a small positive lag search in milliseconds")
        test = np.arange(-a.search_ms, a.search_ms + 1, 4.0)
        coarse = min(test, key=lambda k: solve(k)[0])
        fine = np.arange(max(-a.search_ms, coarse - 4), min(a.search_ms, coarse + 4) + 0.01, 0.25)
        lag = float(min(fine, key=lambda k: solve(k)[0]))
    else:
        lag = a.lag_ms
    _, A = solve(lag)
    require(A is not None, "Lag leaves too few supported calibration windows")
    tm = clock - lag * rate
    xy = pos(tm)
    expected = (xy - xy[p]) @ A
    res = expected - dy
    gap = length(res)
    valid = select & playable(tm)
    test = valid & held
    moving = test & (movement > noise)
    require(moving.sum() >= 20, "Insufficient held-out coverage")
    score = 1 - float(np.median(gap[moving])) / max(1e-9, float(np.median(movement[moving])))
    q = expected[moving].ravel()
    ref = dy[moving].ravel()
    similarity = float(q @ ref) / max(1e-9, float(np.linalg.norm(q) * np.linalg.norm(ref)))
    warn = []
    if similarity < 0.65 or score < 0.35:
        warn.append("Poor motion agreement on unseen frames. Recheck tracking and sync.")
    if not np.isfinite(A).all() or np.linalg.cond(A) > 10:
        warn.append("Ill-conditioned camera projection.")
    if a.lag_ms is None and abs(lag) >= a.search_ms - 0.5:
        warn.append("Lag reached the search boundary.")
    if good.mean() < 0.5:
        warn.append("Less than half of the marker positions are reliable.")
    if np.median(window[test]) * 1000 > 150:
        warn.append("Coarse sampling for movement near hits.")
    down = np.asarray(r["keys"], int) & 3
    press = r["t_ms"][(down & ~np.r_[down[0], down[:-1]]) != 0]
    exposure_count = np.bincount(closest(tm, press), minlength=len(tm))
    targets = rows(data / "jumps.csv")
    matched = []
    centers = np.full_like(xy, np.nan)
    ambiguous = 0
    for hit in targets:
        if hit.get("eligible", "1").lower() in ["false", "0", "no"]:
            continue
        ms = float(hit["t_ms"])
        k = int(closest(tm, ms))
        if not test[k] or abs(tm[k] - ms) > step * 690 * rate:
            continue
        if exposure_count[k] != 1:
            ambiguous += 1
            continue
        center = np.array([float(hit["cx"]), float(hit["cy"])])
        centers[k] = center
        direction = (center - xy[p[k]]) @ A
        toward = float(projection(res[k], direction))
        matched.append((k, ms, toward))
    ids = np.array([k for k, ms, u in matched], int)
    # Matched-speed off-click windows separate timing/velocity effects from target proximity.
    off = test.copy()
    if len(press):
        margin = step * 720 * rate
        off &= np.searchsorted(press, tm[p] - margin) == np.searchsorted(
            press, tm + margin, side="right"
        )
    controls = []
    paired = []
    by_idx = {}
    magnitude = length(expected) / np.maximum(window, 0.001) * a.window_ms / 1000
    pool = np.flatnonzero(off)
    for k in ids:
        if not len(pool):
            break
        diff = abs(magnitude[pool] - magnitude[k])
        tolerance = max(1, 0.15 * magnitude[k])
        angle = (expected[pool] @ expected[k]) / np.maximum(
            length(expected[pool]) * length(expected[k]), 1e-6
        )
        comparable = (diff <= tolerance) & (abs(window[pool] - window[k]) <= 0.018) & (angle >= 0.5)
        if not comparable.any():
            continue
        cost = diff / tolerance + 1 - angle + abs(window[pool] - window[k]) * 40
        i = int(np.where(comparable, cost, np.inf).argmin())
        controls.append(pool[i])
        paired.append(k)
        by_idx[k] = pool[i]
        pool = np.delete(pool, i)
    paired = np.asarray(paired, int)
    controls = np.asarray(controls, int)
    sensitivity, lower, common = sweep(
        tm, step, rate, pos, playable, p, A, dy, centers, paired, controls
    )

    def optional(value):
        return value if np.isfinite(value) else ""

    hits = quantiles(gap[ids])
    ctl = quantiles(gap[controls])
    suggestions = []
    if not warn and len(ids):
        for percentile in (85, 50):
            idx = np.argsort(abs(gap[ids] - np.percentile(gap[ids], percentile)))
            for n in idx:
                k, ms, _ = matched[n]
                if (
                    t[k] - t[0] < 3.5
                    or t[-1] - t[k] < 0.55
                    or any(abs(ms - v) < 3000 * rate for v in suggestions)
                ):
                    continue
                suggestions.append(ms)
                break
    stat = {
        "md5": summary["md5"],
        "replay_csv_sha256": checksum,
        "camera_rate_hz": 1 / step,
        "unique_frames_per_second": (len(t) - 1) / (t[-1] - t[0]),
        "map_rate": rate,
        "lag_ms": lag,
        "map_time_definition": "map_ms - lag_ms * map_rate",
        "calibration_camera_s": [a1, b1],
        "matrix_replay_to_camera": A.tolist(),
        "confidence_cutoff": a.confidence,
        "tracked_fraction": good.mean(),
        "median_window_ms": float(1000 * np.median(window[test])),
        "calibration_windows": int((train & playable(tm)).sum()),
        "ambiguous_presses_excluded": ambiguous,
        "holdout": quantiles(gap[test]),
        "held_motion_cosine": similarity,
        "relative_median_improvement": score,
        "near_press": hits,
        "paired_press": quantiles(gap[paired]),
        "off_press_speed_matched": ctl,
        "paired_difference": quantiles(gap[paired] - gap[controls]),
        "timing_sensitivity": sensitivity,
        "toward_target": quantiles(np.array([v for k, ms, v in matched])),
        "suggested_ms": suggestions,
        "warnings": warn,
    }
    a.out.mkdir(exist_ok=True, parents=True)
    with (a.out / "motion.csv").open("x", newline="") as f:
        out = csv.writer(f)
        out.writerow(
            [
                "camera_s",
                "map_ms",
                "x",
                "y",
                "confidence",
                "tracked",
                "valid",
                "heldout",
                "start_index",
                "osu_x",
                "osu_y",
                "pred_x",
                "pred_y",
                "error_px",
                "half_frame_min_px",
            ]
        )
        for k in z:
            out.writerow(
                [
                    t[k],
                    tm[k],
                    *w[k],
                    h["confidence"][k],
                    int(good[k]),
                    int(valid[k]),
                    int(held[k]),
                    p[k],
                    *xy[k],
                    *(
                        [*(w[p[k]] + expected[k]), gap[k], optional(lower[k])]
                        if valid[k]
                        else [""] * 4
                    ),
                ]
            )
    with (a.out / "presses.csv").open("x", newline="") as f:
        out = csv.writer(f)
        out.writerow(
            [
                "press_ms",
                "camera_s",
                "delta_map_ms",
                "error_px",
                "toward_target_px",
                "half_frame_min_px",
                "control_camera_s",
                "control_error_px",
                "common_to_all_shifts",
            ]
        )
        for k, ms, v in matched:
            b = by_idx.get(k)
            ctl = [t[b], gap[b]] if b is not None else ["", ""]
            out.writerow(
                [
                    ms,
                    t[k],
                    tm[k] - ms,
                    gap[k],
                    optional(v),
                    optional(lower[k]),
                    *ctl,
                    int(k in common),
                ]
            )
    text = json.dumps(stat, ensure_ascii=False, indent=2, allow_nan=False)
    (a.out / "motion.json").write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    for arg in ["analysis", "tracks", "out"]:
        ap.add_argument("--" + arg, required=True, type=Path)
    ap.add_argument("--confidence", type=float, default=0.65)
    ap.add_argument("--window-ms", type=float, default=80)
    ap.add_argument("--calibration", nargs=2, type=float, metavar=("START_S", "END_S"))
    ap.add_argument("--lag-ms", type=float, help="Fixed physical-camera time lag to subtract")
    ap.add_argument("--search-ms", type=int, default=200)
    ap.add_argument(
        "--matrix", nargs=4, type=float, help="Fixed row-major 2x2 from separate calibration"
    )
    compute(ap.parse_args())
