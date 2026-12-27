"""Local osu!standard replay measurements, never a cheat verdict. Requires NumPy."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import lzma
import math
import re
import struct
import zipfile
from pathlib import Path

import numpy as np

MB = 1024**2
JUMP = [
    "t_ms",
    "cx",
    "cy",
    "radius",
    "pre_ms",
    "x",
    "y",
    "pre_x",
    "pre_y",
    "object_ms",
    "object_index",
    "err_r",
    "pre_r",
    "after_ms",
    "after_r",
    "max_gap_ms",
    "turn_deg",
    "gain_r",
    "step_in",
    "dist_mm",
    "eligible",
    "delta_ms",
    "gap_ms",
    "distance_osu",
    "start_grid_n",
    "start_grid_off",
    "end_grid_n",
    "end_grid_off",
]
OBJECT = ["object_ms", "end_ms", "x", "y", "type", "radius"]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def decompress(data, cap):
    dec = lzma.LZMADecompressor(memlimit=128 * MB)
    result = dec.decompress(data, max_length=cap + 1)
    require(dec.eof and len(result) <= cap, "Truncated or oversized LZMA payload")
    return result


def replay(path, blind, warnings):
    require(path.stat().st_size <= 64 * MB, "Replay too large")
    f = io.BytesIO(path.read_bytes())

    def n(fmt):
        return struct.unpack("<" + fmt, f.read(struct.calcsize("<" + fmt)))[0]

    def string():
        marker = n("B")
        if marker == 0:
            return b""
        require(marker == 11, "Invalid replay string")
        size = 0
        for shift in range(0, 35, 7):
            v = n("B")
            size |= (v & 127) << shift
            if v < 128:
                require(size <= 8 * MB, "Replay string too long")
                return f.read(size)
        raise ValueError("Invalid string size")

    require(n("B") == 0, "Only osu!standard is supported")
    f.read(4)
    digest = string().decode("ascii").lower()
    require(re.fullmatch("[a-f0-9]{32}", digest), "Bad replay beatmap MD5")
    string()
    string()
    f.read(19)  # hit counts, score, combo, perfect
    if blind:
        f.seek(4, 1)
    else:
        raw_mods = f.read(4)
    string()
    f.read(8)
    length = n("i")
    require(0 < length <= 48 * MB, "No usable replay payload")
    raw = decompress(f.read(length), 48 * MB)
    require(raw.count(b",") <= 800000, "Too many replay frames")
    rows = []
    time = 0
    for block in raw.rstrip(b",\x00\r\n ").split(b","):
        dt, x, y, key = block.split(b"|")
        dt = int(dt)
        if dt == -12345:
            continue
        time += dt
        x, y, key = float(x), float(y), int(key)
        require(
            abs(time) < 10**9 and abs(x) < 1e7 and abs(y) < 1e7 and 0 <= key < 2**32,
            "Malformed replay coordinates, time or key mask",
        )
        if not rows and x == 256 and y == -500 and key == 0:
            continue  # skip legacy seed positions but keep their deltas
        rows.append((time, x, y, key))
    require(len(rows) >= 2, "Not enough replay data")
    a = np.asarray(rows, dtype=float)
    if np.any(np.diff(a[:, 0]) < 0):
        # Tiny out-of-order timestamps can occur near the start of a legacy replay.
        require(
            np.max(np.maximum.accumulate(a[:, 0]) - a[:, 0]) <= 2,
            "Replay clock goes backwards. Inspect raw segments separately.",
        )
        warnings.append(
            "Small non-monotonic timestamps. Preserved order, clamped regressions up to 2 ms."
        )
        a[:, 0] = np.maximum.accumulate(a[:, 0])
    if blind:
        warnings.append(
            "Blind mode. Assumes base geometry and 1x unless overrides supplied. Verify independently."
        )
        return digest, a, {}, False
    mask = int.from_bytes(raw_mods, "little")
    mods = {
        s: {}
        for bit, s in [
            (2, "EZ"),
            (16, "HR"),
            (64, "DT"),
            (128, "RX"),
            (256, "HT"),
            (512, "NC"),
            (2048, "AT"),
            (8192, "AP"),
        ]
        if mask & bit
    }
    unsupported = bool(mask & ((1 << 21) | (1 << 30)))
    f.read(8)
    if mask & (1 << 23):
        f.read(8)
    extra = f.read()
    if extra:
        try:
            if len(extra) >= 4 and int.from_bytes(extra[:4], "little") == len(extra) - 4:
                extra = extra[4:]
            info = json.loads(decompress(extra, 3 * MB))
            if info.get("pauses"):
                warnings.append("Pause data present. Synchronise video in continuous segments.")
            for m in info.get("mods", []):
                mod = m if isinstance(m, str) else m["acronym"]
                mods[mod] = {} if isinstance(m, str) else (m.get("settings") or {})
                require(isinstance(mods[mod], dict), "Invalid settings")
                if mod not in [
                    "NF",
                    "EZ",
                    "TD",
                    "HD",
                    "HR",
                    "SD",
                    "DT",
                    "RX",
                    "HT",
                    "NC",
                    "FL",
                    "AT",
                    "SO",
                    "AP",
                    "PF",
                    "V2",
                    "CL",
                    "DC",
                    "DA",
                    "AC",
                    "TP",
                    "CN",
                    "SG",
                    "AA",
                ]:
                    unsupported = True
        except (ValueError, lzma.LZMAError, TypeError, KeyError, AttributeError, RecursionError):
            warnings.append(
                "Could not decode replay extension. Verify rate and geometry before interpreting."
            )
            unsupported = True
    if unsupported:
        warnings.append("Unknown or changing geometry/rate. Target measurements disabled.")
    return digest, a, mods, unsupported


def map_bytes(path, digest):
    def correct(b):
        return hashlib.md5(b, usedforsecurity=False).hexdigest() == digest

    if path.suffix.lower() == ".osz":
        require(path.stat().st_size <= 1024 * MB, "Map archive too large")
        budget = 96 * MB
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                if info.filename.lower().endswith(".osu") and info.file_size <= 12 * MB:
                    budget -= info.file_size
                    require(budget >= 0, "Too many charts. Supply one .osu file.")
                    with z.open(info) as member:
                        b = member.read(12 * MB + 1)
                    if correct(b):
                        return b
    else:
        require(path.stat().st_size <= 12 * MB, "Beatmap too large")
        b = path.read_bytes()
        if correct(b):
            return b
    raise ValueError("No exact MD5 match. Need .osu with MD5 " + digest)


def stack(obs, threshold, rad):
    """v6+ stack pass. Slider endpoints are approximations when curve lengths differ."""
    heights = [0] * len(obs)

    def near(p, q):
        return (p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2 < 9

    work = 0
    for i in range(len(obs) - 1, 0, -1):
        if heights[i] or obs[i]["type"] == "spinner":
            continue
        cur = i
        circle = obs[i]["type"] == "circle"
        for n in range(i - 1, -1, -1):
            work += 1
            require(work <= 3000000, "Unusually dense stacking")
            if obs[n]["type"] == "spinner":
                continue
            if obs[cur]["object_ms"] - obs[n]["end_ms" if circle else "object_ms"] > threshold:
                break
            if circle and obs[n]["type"] == "slider" and near(obs[n]["tail"], obs[cur]["pos"]):
                delta = heights[cur] - heights[n] + 1
                for j in range(n + 1, i + 1):
                    if near(obs[n]["tail"], obs[j]["pos"]):
                        heights[j] -= delta
                break
            if near(obs[n]["pos" if circle else "tail"], obs[cur]["pos"]):
                heights[n] = heights[cur] + 1
                cur = n
    for h, o in zip(heights, obs):
        o["x"] = round(o["pos"][0] - h * rad * 0.1, 5)
        o["y"] = round(o["pos"][1] - h * rad * 0.1, 5)


def chart(data, mods, opts, warnings):
    sec = {}
    section = []
    lines = data.decode("utf-8-sig", errors="replace").splitlines()
    ver = re.search(r"file format v(\d+)", lines[0])
    for ln in lines:
        ln = ln.strip()
        if not ln or ln.startswith("//"):
            continue
        if ln.startswith("["):
            section = sec[ln[1:-1]] = []
        else:
            section.append(ln)

    def values(s):
        return {
            k.strip(): v.strip() for k, _, v in (line.partition(":") for line in sec.get(s, []))
        }

    d, general, meta = [values(s) for s in ("Difficulty", "General", "Metadata")]
    require(general.get("Mode", "0") == "0", "Not osu!standard")
    hr = opts.hr or "HR" in mods
    ez = opts.ez or "EZ" in mods
    require(not (hr and ez), "Incompatible HR/EZ geometry")
    cs = float(d.get("CircleSize", 5))
    ar = float(d.get("ApproachRate", d.get("OverallDifficulty", 5)))
    if hr:
        cs, ar = min(10, 1.3 * cs), min(10, 1.4 * ar)
    if ez:
        cs, ar = 0.5 * cs, 0.5 * ar
    da = mods.get("DA", {})
    cs = float(da.get("circle_size", cs))
    ar = float(da.get("approach_rate", ar))
    if opts.cs is not None:
        cs = opts.cs
    require(0 <= cs <= 11 and -5 <= ar <= 12, "Check CS and AR")
    rad = round(32 * (1 - 0.14 * (cs - 5)), 5)
    mult = float(d.get("SliderMultiplier", 1.4))
    require(0 < mult <= 100, "Invalid SliderMultiplier")
    points = []
    for line in sec.get("TimingPoints", []):
        p = line.split(",")
        at, value = map(float, p[:2])
        if math.isfinite(value) and value:
            points.append((at, value, len(p) < 7 or int(p[6])))
    points.sort(key=lambda x: x[0])
    j, beat, sv = 0, 500.0, 1.0
    obs = []
    require(0 < len(sec.get("HitObjects", [])) <= 120000, "Missing or excessive hit objects")
    for row in sec["HitObjects"]:
        p = row.split(",")
        x, y, t, kind = map(int, p[:4])
        require(
            abs(x) < 1e6
            and abs(y) < 1e6
            and abs(t) < 1e9
            and (not obs or t >= obs[-1]["object_ms"]),
            "Invalid chart geometry or order",
        )
        while j < len(points) and points[j][0] <= t:
            _, value, timing = points[j]
            if timing:
                beat, sv = value, 1.0
            else:
                sv = max(0.1, min(10, -100 / value)) if value < 0 else 1.0
            j += 1
        o = {
            "object_ms": t,
            "end_ms": t,
            "type": "circle",
            "radius": rad,
            "pos": (x, y),
            "tail": (x, y),
        }
        if kind & 8:
            o.update(type="spinner", end_ms=int(p[5]))
        elif kind & 2:
            spans = int(p[6])
            span = float(p[7]) * beat / (100 * mult * sv)
            require(1 <= spans < 10000 and 0 <= span * spans < 1e9, "Invalid slider")
            path = p[5].split("|")
            o.update(
                type="slider",
                end_ms=t + span * spans,
                span=span,
                straight=len(path) == 2 and path[0] == "L",
            )
            if spans % 2:
                o["tail"] = tuple(map(float, path[-1].split(":")[:2]))
                require(len(o["tail"]) == 2, "Bad slider endpoint")
        obs.append(o)
    preempt = 1200 - (150 if ar >= 5 else 120) * (ar - 5)
    if not ver or int(ver.group(1)) < 6:
        warnings.append("Pre-v6 timing and stacking are approximate. Verify centres in the client.")
    stack(obs, float(general.get("StackLeniency", 0.7)) * preempt, rad)
    if hr:
        for o in obs:
            o["y"] = 384 - o["y"]
        warnings.append("HR vertical flip applied to targets. Check against a rendered replay.")
    warnings.append(
        "Stacking near slider tails is approximate. Verify highlighted circles visually."
    )
    return obs, rad, meta.get("Title", "osu!"), meta.get("Version", "")


def distance(x):
    return np.linalg.norm(x, axis=-1)


def describe(a):
    if not len(a):
        return None
    return dict(zip(("p10", "median", "p90"), np.percentile(a, [10, 50, 90]).round(5).tolist()))


def points_at(t, xy, times):
    return np.stack([np.interp(times, t, col) for col in xy.T], axis=-1)


def grid(t, xy, steps, obs, T, jump, screen, warnings, trace=None):
    """Treat a pixel lattice as a hypothesis, not a device or assistance detector."""
    px = screen[1] / 480
    delta = np.diff(xy, prepend=xy[:1], axis=0) * px
    residual = np.max(np.abs(delta - np.rint(delta)), axis=1)
    meaningful = (steps > 0) & (steps <= 40)
    stride = distance(delta)
    valid = meaningful & (stride > 5)
    control = meaningful & (stride > 0.5) & (t >= T[0] - 1200) & (t < T[0] - 350)
    n = int(control.sum())
    supported = n >= 20 and np.mean(residual[control] <= 0.01) >= 0.95
    if not supported:
        warnings.append(
            "Insufficient pre-play integer-grid support. Do not interpret off-grid differences."
        )
    idx = np.searchsorted(T, t)
    q = np.clip(idx, 0, len(T) - 1)
    in_jump = valid & (idx < len(T)) & jump[q]
    first = in_jump & (t >= T[q - 1] + 20) & (t < T[q - 1] + 60)
    last = in_jump & (t >= T[q] - 40) & (t < T[q])
    # Crossing is a change between observed endpoints. Never extrapolate the path.
    inside = in_jump & (t - steps >= T[q - 1])
    centers = np.array([[o["x"], o["y"]] for o in obs])
    radii = np.array([o["radius"] for o in obs])
    prev = np.roll(xy, 1, axis=0)
    outgoing = inside & (distance(prev - centers[q - 1]) <= radii[q - 1])
    outgoing &= distance(xy - centers[q - 1]) > radii[q - 1]
    incoming = inside & (distance(prev - centers[q]) > radii[q])
    incoming &= distance(xy - centers[q]) <= radii[q]
    linear = np.zeros(len(t), dtype=bool)
    for o in obs:
        if o.get("straight") and o["object_ms"] + o["span"] <= t[-1]:
            u = o["object_ms"]
            a, b = t.searchsorted([u + 20, u + o["span"] - 16], side="right")
            if b - a >= 3:
                linear[a:b] = True
    off = residual > 0.1

    def measure(mask):
        count = int(mask.sum())
        high = int(np.count_nonzero(mask & off))
        return {"n": count, "off": high, "fraction": round(high / count, 5) if count else None}

    linear &= valid
    phases = {"early": first, "late": last, "exit": outgoing, "entry": incoming, "linear": linear}
    # A busy interval should not determine the entire comparison.
    bins = np.stack(
        [np.bincount(q[m], minlength=len(T)) for m in (first, first & off, last, last & off)],
        axis=1,
    )
    both = bins[(bins[:, 0] > 0) & (bins[:, 2] > 0)]
    contrast = both[:, 3] / both[:, 2] - both[:, 1] / both[:, 0]
    if trace is not None:
        keep = np.flatnonzero(control | in_jump | linear)
        trace.update(
            sample_index=keep,
            t_ms=t[keep],
            dt_ms=steps[keep],
            jump_object_index=np.where(in_jump[keep], q[keep] + 1, 0),
            length_px=stride[keep],
            residual_px=residual[keep],
            off=off[keep].astype(int),
            preplay=control[keep].astype(int),
            **{key: mask[keep].astype(int) for key, mask in phases.items()},
        )
    result = {
        "px_per_osu": px,
        "supported": bool(supported),
        "preplay_n": n,
        "preplay_within_001": int(np.count_nonzero(control & (residual <= 0.01))),
        **{key: measure(mask) for key, mask in phases.items()},
        "paired_jumps": len(both),
        "late_minus_early_per_jump": describe(contrast) if supported else None,
        "same_length_60_90px": {
            key: measure(mask & (stride >= 60) & (stride < 90)) for key, mask in phases.items()
        },
    }
    return result, bins


def recommendations(rows):
    good = [o for o in rows if o["eligible"]]
    if not good:
        return []
    median = np.median([o["err_r"] for o in good])
    selected = []
    for key in (
        lambda r: -r["gain_r"] if r["gain_r"] is not None else 1e9,
        lambda r: abs(r["err_r"] - median),
        lambda r: r["err_r"],
    ):
        for o in sorted(good, key=key):
            if all(abs(o["t_ms"] - prev["t_ms"]) >= 3000 for prev in selected):
                selected.append(o)
                break
    return [o["t_ms"] for o in selected]


def analyse(opts, grid_trace=None):
    warnings = []
    digest, a, mods, unsupported = replay(opts.input, opts.blind, warnings)
    rate = 1.0
    for mode in ("DT", "NC", "HT", "DC"):
        if mode in mods:
            rate = float(mods[mode].get("speed_change", 1.5 if mode in ("DT", "NC") else 0.75))
    if opts.rate is not None:
        rate = opts.rate
    require(0.1 <= rate <= 5.0, "Unsupported playback speed")
    if not opts.blind and {"RX", "AP", "AT", "CN", "AA"}.intersection(mods):
        warnings.append(
            "Assisted input/playback metadata present. Do not treat this as unassisted input."
        )
    t = a[:, 0].astype(np.int64)
    xy = a[:, 1:3]
    dt = np.diff(t, prepend=t[:1])
    # Left/right action bits cover keyboard and mouse in standard. Ignore smoke.
    k = a[:, 3].astype(np.int64) & 3
    down = np.flatnonzero(k & ~np.r_[k[0], k[:-1]])
    td = t[down]
    counts = {
        "samples": len(a),
        "presses": len(down),
        "duplicate_ms": int((dt[1:] == 0).sum()),
        "gaps_over_40ms": int((dt > 40).sum()),
        "matched": 0,
        "eligible": 0,
    }
    summary = {
        "md5": digest,
        "title": "osu!",
        "radius": None,
        "rate": rate,
        "warnings": warnings,
        "counts": counts,
        "recommendations_ms": [],
        "sample_dt_ms": describe(dt[dt > 0]),
        "start_ms": int(t[0]),
        "end_ms": int(t[-1]),
        "blind": opts.blind,
        "screen": opts.screen,
        "area_mm": opts.area,
    }
    rows = []
    if len(td):
        # Temporal controls remain available without any target geometry.
        j = np.searchsorted(td, t, side="right")
        until = np.where(j == len(td), np.inf, td[np.minimum(j, len(td) - 1)] - t)
        since = np.where(j == 0, np.inf, t - td[j - 1])
        step = distance(np.diff(xy, axis=0, prepend=xy[:1]))
        valid = (dt > 0) & (dt <= 40) & (t >= td[0]) & (t <= td[-1])
        move = valid & (step > 0.01)
        speed = step / np.maximum(dt, 1)

        def speed_stats(mask):
            return {"n": int(np.count_nonzero(mask)), "speed_osu_per_map_ms": describe(speed[mask])}

        summary["click_controls"] = {
            "interpress_ms": describe(np.diff(td)),
            "before": speed_stats(move & (until <= 40) & (since > 0)),
            "away": speed_stats(move & (np.minimum(since, until) >= 50)),
        }
    data = map_bytes(opts.map, digest) if opts.map else None
    if data is None or unsupported:
        warnings.append(
            "Replay only. No verified targets. No inference about attraction to circles."
        )
        return summary, a, [], rows
    obs, rad, title, difficulty = chart(data, mods, opts, warnings)
    summary.update(title=title, radius=rad, difficulty=difficulty)
    active = [o for o in obs if o["object_ms"] <= t[-1]]
    counts.update(objects=len(obs), objects_through_replay_end=len(active))
    if len(active) < len(obs):
        warnings.append(
            "Replay ends before the final object. Measurements cover only recorded play."
        )
    if not active:
        warnings.append("No overlap with chart.")
        return summary, a, obs, rows

    T = np.array([o["object_ms"] for o in active])
    C = np.array([[o["x"], o["y"]] for o in active])
    circles = np.array([o["type"] == "circle" for o in active])
    dist = distance(C - np.roll(C, 1, axis=0))
    gap = np.diff(T, prepend=T[:1])
    jump = circles & np.roll(circles, 1) & (gap >= 110) & (gap <= 190) & (dist >= 120)
    counts["pairs"] = int(jump.sum())
    grid_values = None
    if opts.mouse_grid:
        summary["mouse_grid"], grid_values = grid(
            t, xy, dt, active, T, jump, opts.screen, warnings, grid_trace
        )
    if not len(down):
        warnings.append("No action rising edges. Cannot associate clicks with targets.")
        return summary, a, obs, rows
    lo, hi = td.searchsorted(T - 45), td.searchsorted(T + 45, side="right")
    keys = down[np.clip(lo, 0, len(down) - 1)]
    nearest = np.searchsorted((T[1:] + T[:-1]) / 2, t[keys]) == np.arange(len(T))
    matched = (hi == lo + 1) & nearest & circles
    counts["matched_circles"] = int(matched.sum())
    summary["circle_error_r"] = describe(distance(C[matched] - xy[keys[matched]]) / rad)
    scale = (
        np.array(opts.area) * opts.screen[1] / 480 / np.array(opts.screen) if opts.area else None
    )
    if scale is not None:
        warnings.append(
            "Tablet distances assume full-screen absolute mapping. They are not raw pen data."
        )
    for index in np.flatnonzero(jump & matched):
        q = keys[index]
        c, u, end = C[index], int(t[q]), xy[q]
        if u - 48 < t[0]:
            continue
        # Use a recorded sample near -16ms, with no interpolation on the markers.
        pre = t.searchsorted(u - 16)
        prev = t.searchsorted(u) - 1
        if prev < 0:
            continue
        left = max(0, min(prev, pre - 1))
        right = min(prev, pre)
        pre = min((left, right), key=lambda g: abs(t[g] - u + 16))
        pre = min(prev, t.searchsorted(t[pre], side="right") - 1)
        post = t.searchsorted(u + 16)
        if post >= len(t) or t[post] - u > 50:
            post = None
        err = float(distance(end - c) / rad)
        pre_r = float(distance(xy[pre] - c) / rad)
        start = t.searchsorted(u - 64)
        maxgap = int(dt[start : q + 1].max())
        p0, p1 = points_at(t, xy, [u - 48, u - 24])
        v, w = p1 - p0, end - p1
        nv, nw = distance(v), distance(w)
        side = abs((c - p1) @ [v[1], -v[0]]) / (max(nv, 1e-6) * rad)
        angle = (
            math.degrees(math.atan2(abs(v[0] * w[1] - v[1] * w[0]), v @ w))
            if min(nv, nw) > 0.01
            else None
        )
        good = int(
            maxgap <= 32
            and int(u - t[pre]) <= 32
            and t[q - 1] < u
            and (pre == 0 or t[pre - 1] != t[pre])
            and (q + 1 == len(t) or t[q + 1] > u)
            and np.count_nonzero(dt[start : q + 1] > 0) >= 3
        )
        vals = list(map(int, grid_values[index])) if grid_values is not None else [None] * 4
        row = [
            u,
            *c,
            rad,
            int(u - t[pre]),
            *end,
            *xy[pre],
            int(T[index]),
            int(index + 1),
            err,
            pre_r,
            int(t[post] - u) if post is not None else None,
            distance(xy[post] - c) / rad if post is not None else None,
            maxgap,
            angle,
            side - err if nv > 0.35 * rad else None,
            int(distance(xy[prev] - c) >= rad and err < 0.1),
            distance((end - c) * scale) if scale is not None else None,
            good,
            int(u - T[index]),
            int(gap[index]),
            dist[index],
            *vals,
        ]
        rows.append(
            dict(
                zip(
                    JUMP,
                    [round(float(x), 6) if isinstance(x, (float, np.floating)) else x for x in row],
                    strict=True,
                )
            )
        )
    good = [o for o in rows if o["eligible"]]
    counts.update(
        matched=len(rows),
        eligible=len(good),
        near_center=sum(o["err_r"] <= 0.1 for o in good),
        last_step_from_outside_to_center=sum(o["step_in"] for o in good),
        pre_inside=sum(o["pre_r"] <= 1 for o in good),
    )
    if len(good) < 20:
        warnings.append("Few eligible jumps. Avoid generalising from isolated examples.")
    summary.update(
        recommendations_ms=recommendations(rows),
        jump_error_r=describe([o["err_r"] for o in good]),
        jump_gain_r=describe([o["gain_r"] for o in good if o["gain_r"] is not None]),
    )
    return summary, a, obs, rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", type=Path)
    p.add_argument("--map", type=Path, help="Exact .osu or matching .osz")
    p.add_argument("--out", required=True, type=Path, help="Fresh directory for CSV and JSON")
    p.add_argument(
        "--blind", action="store_true", help="Do not read mods or scoring data for analysis"
    )
    p.add_argument("--screen", type=int, nargs=2, metavar=("WIDTH", "HEIGHT"))
    p.add_argument("--area", type=float, nargs=2, metavar=("WIDTH_MM", "HEIGHT_MM"))
    p.add_argument("--mouse-grid", action="store_true", help="Test integer pixel step hypothesis")
    p.add_argument(
        "--rate", type=float, help="Chart ms per real ms, kept separate from map timestamps"
    )
    p.add_argument("--hr", action="store_true")
    p.add_argument("--ez", action="store_true")
    p.add_argument("--cs", type=float, help="Override effective circle size")
    args = p.parse_args()
    if (args.area or args.mouse_grid) and not args.screen:
        p.error("--screen W H required for --area or --mouse-grid")
    if args.area and args.mouse_grid:
        p.error("Choose absolute tablet mapping or a relative mouse-grid test")
    if args.screen and not all(0 < x <= 100000 for x in args.screen):
        p.error("Invalid resolution")
    if args.area and not all(0 < x <= 10000 for x in args.area):
        p.error("Invalid tablet area")
    try:
        trace = {}
        summary, a, obs, rows = analyse(args, trace)
        out = args.out
        out.mkdir(exist_ok=True, parents=True)
        names = ["summary.json", "replay.csv", "objects.csv", "jumps.csv", "grid.csv"]
        require(
            not any((out / n).exists() for n in names),
            "Analysis files already exist. Choose a fresh directory.",
        )
        with (out / "replay.csv").open("x", newline="", encoding="utf8") as f:
            w = csv.writer(f)
            w.writerow(["t_ms", "x", "y", "keys"])
            w.writerows((int(t), float(x), float(y), int(k)) for t, x, y, k in a)
        for name, fields, values in [("objects.csv", OBJECT, obs), ("jumps.csv", JUMP, rows)]:
            with (out / name).open("x", newline="", encoding="utf8") as f:
                w = csv.DictWriter(f, fields, extrasaction="ignore")
                w.writeheader()
                w.writerows(values)
        if trace:
            with (out / "grid.csv").open("x", newline="", encoding="utf8") as f:
                w = csv.writer(f)
                w.writerow(trace)
                w.writerows(zip(*trace.values(), strict=True))
        with (out / "summary.json").open("x", encoding="utf8") as f:
            json.dump(summary, f, ensure_ascii=False, allow_nan=False, indent=2)
        print(
            json.dumps(
                {k: summary[k] for k in ("md5", "counts", "recommendations_ms", "warnings")},
                ensure_ascii=False,
            )
        )
    except (
        ValueError,
        KeyError,
        IndexError,
        OverflowError,
        OSError,
        struct.error,
        lzma.LZMAError,
        TypeError,
        zipfile.BadZipFile,
        RuntimeError,
    ) as e:
        p.error(str(e))


if __name__ == "__main__":
    main()
