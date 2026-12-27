"""Render an English, side-by-side osu! handcam review with a registered playfield."""

import argparse
import csv
import hashlib
import json
import math
import subprocess
import tempfile
from pathlib import Path

import av
import cv2
import numpy as np
from layout import (
    animbar,
    canvas,
    clock,
    coral,
    ctx,
    dec,
    disk,
    ease,
    gold,
    grid,
    hi,
    ink,
    label,
    line,
    mint,
    panel,
    pct,
    rect,
    soft,
    trace,
    txt,
    violet,
)
from motion import closest, require

cv2.setNumThreads(1)
GAME = (1024, 576)
HAND = (784, 576)


def near_frames(path, times):
    """Yield real frames nearest increasing presentation times. Never use frame number as time."""
    with av.open(str(path)) as con:
        stream = con.streams.video[0]
        stream.codec_context.thread_count = 2
        zero = (con.start_time or 0) / av.time_base
        if times[0] > 0.5:
            con.seek(int((times[0] - 0.4 + zero) / stream.time_base), stream=stream)
        rate = float(stream.average_rate or 30)
        tol = max(0.052, 1.5 / rate)

        def sequence():
            for f in con.decode(stream):
                if f.pts is not None:
                    yield f.time - zero, f

        it = sequence()
        first = next(it, None)
        require(first is not None, "No frames in the requested interval")
        prev = first
        next_f = next(it, None)
        last = None
        for t in times:
            while next_f is not None and t > (prev[0] + next_f[0]) / 2:
                prev = next_f
                next_f = next(it, None)
            require(
                abs(prev[0] - t) <= tol,
                f"{path.name} has a gap or insufficient coverage near {t:.3f} s",
            )
            if last != prev[0]:
                f = prev[1]
                require(f.rotation % 90 == 0, "Normalize source rotation first")
                img = np.ascontiguousarray(np.rot90(f.to_ndarray(format="bgr24"), f.rotation // 90))
                last = prev[0]
            yield img


def background(t, observed, good, threshold, fixed=False):
    """For display only. Follow changes persistent across adjacent robust one-second bins."""
    require(good.sum() >= 10, "Not enough reference points for camera placement")
    center = np.median(observed[good], axis=0)
    if fixed:
        return np.broadcast_to(center, observed.shape)
    samples = []
    epochs = []
    for s in np.arange(t[0], t[-1], 1.0):
        take = good & (t >= s) & (t < s + 1.0)
        if take.sum() >= 5:
            epochs.append(np.median(t[take]))
            samples.append(np.median(observed[take], axis=0))
    if len(samples) < 3:
        return np.broadcast_to(center, observed.shape)
    # Deadband prevents re-centring on individual hits.
    base = np.median(samples[:2], axis=0)
    anchors = [base]
    for i in range(1, len(samples)):
        q = np.median(samples[max(0, i - 1) : i + 2], axis=0)
        if np.linalg.norm(q - base) > threshold:
            base = q
        anchors.append(base)
    return np.column_stack([np.interp(t, epochs, v) for v in np.array(anchors).T])


def on_hand(v, img, mat, center, field, opacity):
    h, w = img.shape[:2]
    x, y, ww, hh = field or (w / 2 - h * 8 / 15, h * 7 / 60, h * 16 / 15, h * 0.8)
    require(ww > 0 and hh > 0, "Invalid playfield")
    B = np.diag([512 / ww, 384 / hh]) @ mat
    trans = center - np.array([x + ww / 2, y + hh / 2]) @ B
    poly = np.rint(
        np.array([[-289, -225], [289, -225], [289, 225], [-289, 225]]) @ mat + center
    ).astype(np.int32)
    lo = np.maximum(poly.min(axis=0) - 3, 0)
    hi = np.minimum(poly.max(axis=0) + 4, [v.shape[1], v.shape[0]])
    if np.any(lo >= hi):
        return
    dest = v[lo[1] : hi[1], lo[0] : hi[0]]
    view = cv2.warpAffine(
        img, np.c_[B.T, trans - lo], tuple(map(int, hi - lo)), flags=cv2.INTER_LINEAR
    )
    mask = np.zeros(view.shape[:2], np.uint8)
    cv2.fillConvexPoly(mask, poly - lo, 255, lineType=16)
    f = (
        mask.astype(np.float32) / 255 * opacity * (0.30 + 0.70 * np.clip(view.max(2) / 155, 0, 1))
    )[:, :, None]
    dest[:] = dest * (1 - f) + view * f
    cv2.polylines(v, [poly], True, (42, 42, 42), 3, 16)
    cv2.polylines(v, [poly], True, (242, 242, 242), 1, 16)


def fit_game(image):
    """Letterbox the game without changing its aspect ratio."""
    h, w = image.shape[:2]
    factor = min(GAME[0] / w, GAME[1] / h)
    width, height = round(w * factor), round(h * factor)
    x, y = (GAME[0] - width) // 2, (GAME[1] - height) // 2
    out = np.zeros((GAME[1], GAME[0], 3), np.uint8)
    out[y : y + height, x : x + width] = cv2.resize(
        image,
        (width, height),
        interpolation=cv2.INTER_AREA if factor < 1 else cv2.INTER_LINEAR,
    )
    return out


class Diagram:
    """Fallback when there is no game capture. Only chart heads and replay samples are known."""

    def __init__(self, analysis):
        with (analysis / "objects.csv").open(encoding="utf-8-sig", newline="") as f:
            self.heads = np.array(
                [
                    [float(r[k]) for k in ("object_ms", "x", "y", "radius")]
                    for r in csv.DictReader(f)
                    if r["type"] in ("circle", "slider")
                ]
            ).reshape(-1, 4)
        data = np.genfromtxt(analysis / "replay.csv", delimiter=",", names=True)
        self.times = data["t_ms"]
        self.xy = np.c_[data["x"], data["y"]]

    def image(self, tm):
        out = np.zeros((576, 1024, 4), np.uint8)
        c = ctx(out)
        rect(c, 0, 0, 1024, 576, ink)

        def project(p):
            return p * 1.2 + [204.8, 67.2]

        lo, last = np.searchsorted(self.heads[:, 0], [tm - 85, tm + 620])
        for timestamp, x, y, r in self.heads[lo:last][::-1]:
            p = project(np.array([x, y]))
            disk(c, p, 1.2 * r, hi, 0, 0.78)
            disk(c, p, 1.2 * r, violet, 2.4)
            if timestamp > tm:
                disk(c, p, 1.2 * r * (1 + (timestamp - tm) / 360), soft, 1.8, 0.72)
        cursor = np.array([np.interp(tm, self.times, arr) for arr in self.xy.T])
        disk(c, project(cursor), 8, mint)
        return cv2.cvtColor(out, cv2.COLOR_BGRA2BGR)


def stats_for_panel(summary, meta, marker):
    """Do not report a lattice rate on an unverified scale or on absolute tablet input."""
    lattice = summary.get("mouse_grid") or {}
    if marker == "wheel" and lattice.get("supported"):
        rows = []
        for key, caption in [
            ("early", "Start of jump"),
            ("late", "Before circle"),
            ("linear", "Straight sliders"),
        ]:
            part = lattice[key]
            rate = part["off"] / part["n"] if part["n"] else None
            value = "—" if rate is None else f"{part['off']:,}/{part['n']:,}   {pct(100 * rate)}"
            rows.append((caption, rate, value))
        return "Off-grid cursor steps", "Full replay   /   off-grid ÷ eligible steps", rows
    items = [
        ("holdout", "All test windows"),
        ("paired_press", "Near presses"),
        ("off_press_speed_matched", "Between presses"),
    ]
    scale = max([1] + [meta[k]["median_px"] or 0 for k, _ in items])
    rows = []
    for key, caption in items:
        value = meta[key]["median_px"]
        rows.append(
            (
                caption,
                None if value is None else value / scale,
                "—" if value is None else dec(value, 2),
            )
        )
    return "Median gap", f"{meta['paired_press']['n']} pairs   /   camera pixels", rows


def frame_base(a, summary, meta, stats):
    v, c = canvas()
    title = " ".join((a.title or summary.get("title") or "osu!").split())[:100]
    rect(c, 44, 35, 133, 55, hi, 1, 9)
    label(c, 110, 72, f"{a.index:02} / {a.total:02}", 23, mint, True, True, 0.5, 120)
    label(c, 201, 77, title, 43, txt, lim=1090)
    for idx in range(a.total):
        rect(
            c,
            44 + idx * 1840 / a.total,
            107,
            1840 / a.total - 8,
            4,
            mint if idx < a.index - 1 else grid,
        )
    rect(c, 43, 123, 1026, 578, grid)
    rect(c, 1091, 123, 786, 578, grid)
    rect(c, 44, 722, 1024, 266, panel, 1, 14)
    title, scope, values = stats
    label(c, 74, 771, title, 30)
    label(c, 1034, 768, scope, 21, soft, False, align=1, lim=490)
    for j, (caption, rate, result) in enumerate(values):
        y = 825 + j * 58
        label(c, 74, y, caption, 24, soft, False, lim=248)
        label(c, 1033, y + 1, result, 26, violet if rate else soft, True, True, 1, 292)
    rect(c, 1092, 722, 784, 266, panel, 1, 14)
    label(c, 1122, 769, f"Movement over {meta['median_window_ms']:.0f} ms", 28, lim=490)
    label(c, 1848, 766, "camera pixels", 20, soft, False, align=1)
    for n in range(-6, 7):
        x = 1316 + 29 * n
        line(c, (x, 790), (x, 965), grid, 1, 0.67)
    for n in range(-3, 4):
        y = 877 + 29 * n
        line(c, (1118, y), (1512, y), grid, 1, 0.67)
    for n, (name, col) in enumerate(
        [
            ("Pen" if a.marker == "pen" else "Wheel", gold),
            ("Replay", mint),
            ("Gap", coral),
        ]
    ):
        x = 1554
        y = 827 + 57 * n
        if n == 0:
            disk(c, (x, y - 8), 6.5, col)
        if n == 1:
            disk(c, (x, y - 8), 8, col, 3.5)
        if n == 2:
            line(c, (x - 8, y - 8), (x + 8, y - 8), col, 4)
        label(c, x + 23, y, name, 23, txt)
    return v


def tag(c, x, y, string):
    width = 26 + 12.4 * len(string)
    rect(c, x, y, width, 42, ink, 0.94, 6)
    label(c, x + width / 2, y + 28, string, 19, gold, True, True, 0.5, width - 14)


def annotate(c, a, meta, stats, stage, time, progress, elapsed, delta):
    rect(
        c,
        44 + (a.index - 1) * 1840 / a.total,
        107,
        (1840 / a.total - 8) * progress,
        4,
        mint,
    )
    label(c, 1876, 75, clock(time / 1000), 33, txt, True, True, 1, 231)
    title = [
        "GAMEPLAY" if a.game else "MAP DIAGRAM",
        "REPLAY   /   0.25×",
        "FREEZE FRAME",
    ][stage]
    color = [mint, gold, violet][stage]
    label(c, 1611, 72, title, 22, color, align=1)
    if stage:
        rect(c, 44, 124, 1024, 5, color)
    tag(c, 1112, 144, f"HANDCAM  /  ~{meta['camera_rate_hz']:.0f} FPS")
    if not a.game:
        tag(c, 64, 144, "DIAGRAM  /  OBJECT HEADS")
    for n, (_, rate, _) in enumerate(stats[2]):
        animbar(
            c,
            335,
            807 + 58 * n,
            385,
            14,
            (rate or 0) * ease((elapsed - 0.06 * n) / 0.7),
            violet,
        )
    if stage == 2:
        if a.prediction:
            label(c, 46, 1045, "PREDICTION", 21, violet)
            label(
                c,
                239,
                1046,
                {"on": "Likely on", "off": "Likely off", "uncertain": "Uncertain"}[a.prediction],
                30,
                txt,
            )
        else:
            label(c, 46, 1045, "PRESS OFFSET", 21, gold)
            label(c, 263, 1046, f"{delta:+.1f} map ms", 28, txt, True, True)
        label(
            c,
            593,
            1046,
            a.note or "A gap alone cannot establish whether aim assist was active.",
            25,
            soft,
            False,
            lim=1275,
        )
    elif stage == 1:
        label(c, 46, 1045, "SLOW MOTION", 21, gold)
        label(
            c,
            268,
            1046,
            "Both paths start together. The red line joins their endpoints in camera pixels.",
            25,
            txt,
            False,
            lim=1598,
        )
    else:
        label(c, 46, 1045, "AIM REVIEW", 21, mint)
        info = (
            "The playfield stays fixed."
            if a.fixed_field
            else "Only the playfield follows long-term drift."
        )
        if a.mode == "review":
            info = "The camera shows the measured paths without a projected playfield."
        label(
            c,
            241,
            1046,
            info + " The gap uses the original measurements.",
            25,
            txt,
            False,
            lim=1625,
        )


def samples(t, j, args):
    """At 60 fps the default is 480 live, 168 slow and 192 frozen frames."""
    fps = args.fps
    lead = min(args.seconds, t[j] - t[0])
    require(lead >= 1 / fps, "No lead-in at this timestamp")
    before = math.floor(lead * fps + 0.00001)
    tail = min(round(fps * 0.5), int((t[-1] - t[j]) * fps))
    realtime = np.arange(-before, max(1, tail), dtype=float) / fps + t[j]
    yield 0, realtime
    if args.mode != "live":
        length = min(before, max(1, round(0.7 * fps)))
        slow = np.repeat(t[j] + np.arange(1 - length, 1) / fps, 4)
        yield 1, slow
        yield 2, np.full(round(3.2 * fps), t[j])


def load_inputs(a):
    meta = json.loads((a.motion / "motion.json").read_text(encoding="utf-8"))
    summary = json.loads((a.analysis / "summary.json").read_text(encoding="utf-8"))
    require(meta["md5"] == summary["md5"], "Map mismatch")
    checksum = hashlib.sha256((a.analysis / "replay.csv").read_bytes()).hexdigest()
    require(
        checksum == meta["replay_csv_sha256"],
        "Different replay. Re-run motion.py with this analysis folder",
    )
    require(not meta["warnings"], "Calibration needs attention. " + str(meta["warnings"]))
    tr = np.genfromtxt(a.motion / "motion.csv", delimiter=",", names=True, ndmin=1)
    tm = tr["map_ms"]
    candidates = meta["suggested_ms"]
    key = a.press_ms if a.press_ms is not None else (candidates[0] if candidates else None)
    require(key is not None, "Specify --press-ms inside a reliable held-out interval")
    j = int(closest(tm, key))
    if a.mode != "live":
        hits = np.genfromtxt(a.motion / "presses.csv", delimiter=",", names=True, ndmin=1)
        require(
            len(hits) > 0 and np.any(abs(hits["press_ms"] - key) < 0.01),
            "Choose a measured time from presses.csv or use live mode.",
        )
        require(
            tr["valid"][j]
            and tr["heldout"][j]
            and abs(tm[j] - key) < 1000 * meta["map_rate"] / meta["camera_rate_hz"],
            "No reliable held-out frame at the requested timestamp.",
        )
    require(
        tm[0] <= key <= tm[-1] and abs(tm[j] - key) < 100,
        "Requested time outside tracked interval",
    )
    rate = a.game_rate if a.game_rate is not None else float(summary.get("rate") or 1)
    require(0.05 < rate <= 10, "Check game rate")
    return meta, summary, tr, rate, j, key


def render(a):
    if a.marker == "pen":
        a.fixed_field = True
    require(
        a.game is None or a.game_zero_ms is not None,
        "Specify map time at the start of gameplay with --game-zero-ms",
    )
    require(
        a.game or not (a.audio or a.field or a.game_zero_ms is not None or a.game_rate is not None),
        "Game options require --game",
    )
    require(
        0 <= a.opacity <= 1 and 1 <= a.fps <= 240 and a.seconds > 0 and a.crop_width > 0,
        "Check rendering options",
    )
    require(1 <= a.index <= a.total <= 100, "Check --index and --total")
    require(
        a.out.suffix.lower() == ".mp4" and a.drift_px >= 0,
        "Choose an MP4 file and nonnegative drift threshold",
    )
    require(not a.out.exists(), "Choose a new file to keep prior exports intact")
    meta, summary, tr, rate, j, key = load_inputs(a)
    t = tr["camera_s"]
    tm = tr["map_ms"]
    w = np.c_[tr["x"], tr["y"]]
    tracked = tr["tracked"] > 0
    good = (tr["valid"] > 0) & (tr["heldout"] > 0)
    A = np.array(meta["matrix_replay_to_camera"])
    xy = np.c_[tr["osu_x"], tr["osu_y"]]
    anchor = background(t, w - (xy - [256, 192]) @ A, tracked, a.drift_px, a.fixed_field)
    schedule = list(samples(t, j, a))
    total = sum(len(values) for _, values in schedule)
    first = schedule[0][1][0]
    origin = np.median(anchor[(t >= first) & (t <= t[j])], axis=0)
    stats = stats_for_panel(summary, meta, a.marker)
    base = frame_base(a, summary, meta, stats)
    diagram = Diagram(a.analysis) if not a.game else None

    def generate():
        n = 0
        for stage, times in schedule:
            indexes = closest(t, times)
            require(
                np.max(abs(t[indexes] - times)) < max(0.09, 2.2 / meta["camera_rate_hz"]),
                "Gap in camera coverage. Choose another interval.",
            )
            cam = near_frames(a.camera, t[indexes])
            # Retain capture frame rate in the left panel. Lock the projection to each exposure.
            map_times = np.interp(times, t, tm)
            if a.game:
                game = near_frames(a.game, (map_times - a.game_zero_ms) / (rate * 1000))
                projection = (
                    near_frames(a.game, (tm[indexes] - a.game_zero_ms) / (rate * 1000))
                    if a.mode != "review" and a.opacity
                    else None
                )
            else:
                projection = None
            still = None
            for idx, k in enumerate(indexes):
                # The measured frame does not change during the hold. Only advance the progress bar.
                if still is not None:
                    frame = still.copy()
                    rect(
                        ctx(frame),
                        44 + (a.index - 1) * 1840 / a.total,
                        107,
                        (1840 / a.total - 8) * (n + 1) / total,
                        4,
                        mint,
                    )
                    n += 1
                    yield frame
                    continue
                image = next(cam)
                g = next(game) if a.game else diagram.image(map_times[idx])
                h, b = image.shape[:2]
                ph = HAND[1] / HAND[0]
                zoom = min(a.crop_width, b, h / ph)
                scale = HAND[0] / zoom
                size = np.array([zoom, zoom * ph])
                corner = np.clip(origin - size * 0.5, 0, [b, h] - size)
                hand = cv2.warpAffine(
                    image,
                    np.c_[np.eye(2) * scale, -corner * scale],
                    HAND,
                    flags=cv2.INTER_LINEAR,
                )
                if a.mode != "review" and a.opacity:
                    plate = next(projection) if projection else diagram.image(tm[k])
                    on_hand(
                        hand,
                        plate,
                        A * scale,
                        (anchor[k] - corner) * scale,
                        a.field,
                        a.opacity,
                    )
                out = base.copy()
                out[124:700, 44:1068, :3] = fit_game(g)
                out[124:700, 1092:1876, :3] = hand
                c = ctx(out)
                nums = [None] * 3
                if good[k]:
                    p = int(tr["start_index"][k])
                    marker = w[p : k + 1]
                    path = w[p] + (xy[p : k + 1] - xy[p]) @ A
                    c.save()
                    c.rectangle(1092, 124, *HAND)
                    c.clip()
                    trace(
                        c,
                        (marker - corner) * scale + [1092, 124],
                        (path - corner) * scale + [1092, 124],
                        1.1,
                    )
                    c.restore()
                    both = np.vstack((marker, path))
                    mid = (both.max(0) + both.min(0)) * 0.5
                    mult = min(
                        7.6,
                        151 / max(1, np.ptp(both[:, 1])),
                        349 / max(1, np.ptp(both[:, 0])),
                    )
                    trace(
                        c,
                        (marker - mid) * mult + [1316, 877],
                        (path - mid) * mult + [1316, 877],
                        1.15,
                    )
                    nums = [
                        np.linalg.norm(marker[-1] - marker[0]),
                        np.linalg.norm(path[-1] - path[0]),
                        tr["error_px"][k],
                    ]
                else:
                    label(c, 1316, 883, "No reading", 23, soft, align=0.5)
                for m, col in enumerate((gold, mint, coral)):
                    label(
                        c,
                        1844,
                        828 + 57 * m,
                        dec(nums[m]) if nums[m] is not None else "—",
                        28,
                        col,
                        True,
                        True,
                        1,
                    )
                annotate(
                    c,
                    a,
                    meta,
                    stats,
                    stage,
                    tm[k],
                    (n + 1) / total,
                    n / a.fps,
                    tm[k] - key,
                )
                n += 1
                if stage == 2:
                    still = out
                yield out

    a.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=a.out.parent) as tmp:
        src = Path(tmp) / "video.mp4"
        cmd = [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgra",
            "-video_size",
            "1920x1080",
            "-framerate",
            str(a.fps),
            "-i",
            "-",
            "-filter_threads",
            "1",
            "-vf",
            "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
            "-c:v",
            "libx264",
            "-threads",
            "4",
            "-preset",
            "veryfast",
            "-crf",
            "16",
            "-colorspace",
            "bt709",
            "-color_trc",
            "bt709",
            "-color_primaries",
            "bt709",
            "-movflags",
            "+faststart",
            "-an",
            "-n",
            str(src),
        ]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
            for frame in generate():
                proc.stdin.write(frame.data)
        require(proc.returncode == 0, "Video encode failed")
        if a.audio:
            start = (np.interp(first, t, tm) - a.game_zero_ms) / (rate * 1000)
            require(start >= 0, "Audio starts before the capture")
            dest = Path(tmp) / "audio.mp4"
            seconds = total / a.fps
            live = len(schedule[0][1]) / a.fps
            effect = f"volume='if(lt(t,{live}),1,0.42)':eval=frame,apad,afade=t=in:d=0.09,afade=t=out:st={max(0, seconds - 0.35)}:d=0.35"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-nostdin",
                    "-i",
                    str(src),
                    "-ss",
                    str(start),
                    "-i",
                    str(a.game),
                    "-map",
                    "0:v:0",
                    "-map",
                    "1:a:0",
                    "-map_metadata",
                    "-1",
                    "-map_chapters",
                    "-1",
                    "-c:v",
                    "copy",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "224k",
                    "-ar",
                    "48000",
                    "-ac",
                    "2",
                    "-af",
                    effect,
                    "-t",
                    str(seconds),
                    "-movflags",
                    "+faststart",
                    "-n",
                    str(dest),
                ],
                check=True,
            )
            src = dest
        require(not a.out.exists(), "Output appeared during rendering")
        src.rename(a.out)
    print(
        json.dumps(
            {
                "map_ms": key,
                "camera_s": t[j],
                "measured_ms": tm[j],
                "mode": a.mode,
                "frames": total,
                "video": str(a.out),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    for s in ["motion", "analysis", "camera", "out"]:
        ap.add_argument("--" + s, type=Path, required=True)
    ap.add_argument("--game", type=Path)
    ap.add_argument("--game-zero-ms", type=float)
    ap.add_argument("--game-rate", type=float)
    ap.add_argument("--press-ms", type=float)
    ap.add_argument("--seconds", type=float, default=7.5, help="Lead-in duration in real seconds")
    ap.add_argument("--fps", type=int, default=60)
    ap.add_argument("--mode", choices=["both", "live", "review"], default="both")
    ap.add_argument("--field", nargs=4, type=float, metavar=("LEFT", "TOP", "WIDTH", "HEIGHT"))
    ap.add_argument(
        "--marker",
        choices=["wheel", "pen"],
        default="wheel",
        help="Pen mode fixes the playfield",
    )
    ap.add_argument("--fixed-field", action="store_true")
    ap.add_argument("--drift-px", type=float, default=5)
    ap.add_argument("--crop-width", type=float, default=588)
    ap.add_argument("--opacity", type=float, default=0.68)
    ap.add_argument("--title", help="Public map label to use instead of the chart title")
    ap.add_argument("--index", type=int, default=1, help="One-based position in a series")
    ap.add_argument("--total", type=int, default=1)
    ap.add_argument(
        "--audio",
        action="store_true",
        help="Include the supplied game audio, quieter during the repeat",
    )
    ap.add_argument(
        "--prediction",
        choices=["on", "off", "uncertain"],
        help="Optional pre-recorded hypothesis",
    )
    ap.add_argument("--note", help="Short English observation for the freeze frame")
    render(ap.parse_args())
