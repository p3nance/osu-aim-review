"""Local handcam tracker. All times are relative to the respective media start."""

import argparse
import csv
import json
import subprocess
from pathlib import Path

import av
import cv2
import numpy as np

cv2.setNumThreads(1)


def frames(path, start, end=None):
    """Return the presentation time of each displayed frame, including repeats."""
    with av.open(str(path), options={"protocol_whitelist": "file"}) as src:
        if not src.streams.video:
            raise ValueError("Camera input has no video track")
        v = src.streams.video[0]
        v.codec_context.thread_count = 2
        origin = (src.start_time or 0) / av.time_base
        if start > 0:
            src.seek(int((start + origin) / v.time_base), stream=v)
        prev = -np.inf
        for f in src.decode(v):
            if f.pts is None:
                raise ValueError("Frame without PTS. Normalize the source timing before tracking.")
            t = float(f.time) - origin
            if t < start - 1e-7:
                continue
            if end is not None and t >= end - 1e-7:
                break
            if t <= prev:
                raise ValueError("Non-increasing frame timestamps")
            prev = t
            if f.rotation % 90:
                raise ValueError("Unsupported display rotation. Normalize the video first.")
            image = np.rot90(f.to_ndarray(format="gray"), f.rotation // 90)
            yield t, image


def decode(path, sr):
    # Use the same origin as the video, including silence before a delayed track.
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-protocol_whitelist",
        "file,pipe",
        "-i",
        str(path),
        "-map",
        "0:a:0",
        "-af",
        f"aresample={sr}:async=1:first_pts=0",
        "-ac",
        "1",
        "-f",
        "f32le",
        "-",
    ]
    a = np.frombuffer(subprocess.check_output(cmd), "<f4")
    if len(a) < 3 * sr or not (np.std(a) > 1e-6):
        raise ValueError("Need at least 3 seconds of non-silent shared audio or manual anchors")
    return a


def peak(x, y, radius=None):
    """Partially whitened cross-correlation. Positive delay means later in y."""
    from scipy.fft import irfft, next_fast_len, rfft

    size = next_fast_len(len(x) + len(y), real=True)
    z = rfft(y, size) * rfft(x, size).conj()
    z *= (abs(z) + 0.001 * abs(z).mean() + 1e-12) ** -0.75
    c = irfft(z, size)
    if radius is None:
        j = int(np.argmax(abs(c)))
        if j > len(y):
            j -= size
    else:
        j = int(np.argmax(abs(np.r_[c[-radius:], c[: radius + 1]]))) - radius
    return j, float(abs(c[j]) / (c.std() + 1e-12))


def audio_model(args):
    from scipy.ndimage import gaussian_filter1d, median_filter
    from scipy.signal import resample_poly

    sr = 12000
    cam, ref = (decode(p, sr) for p in (args.cam, args.reference))
    lag, peak_score = peak(*(resample_poly(x, 1, 4) for x in (cam, ref)))
    lag *= 4
    width, radius = int(0.60 * sr), int(0.425 * sr)
    start, end = max(-lag, 0), min(len(cam), len(ref) - lag)
    anchors = []
    for i in range(start, end - width + 1, width):
        x = cam[i : i + width]
        if np.std(x) < 1e-5:
            continue
        left, right = max(0, i + lag - radius), i + lag + width + radius
        y = ref[left:right]
        j, q = peak(x, y)
        d = (left + j - i) / sr
        if q >= 10 and abs(d * sr - lag) <= radius:
            anchors.append(((i + width / 2) / sr, d))
    if len(anchors) < 5:
        raise ValueError("Insufficient matching audio. Check the pair or supply manual anchors.")
    t, delay = np.array(anchors).T
    # Hold out every fifth window to check timing independently of local fitting.
    test = np.arange(len(t)) % 5 == 2
    train = ~test
    for k in (9, 5):
        pred = np.interp(t, t[train], median_filter(delay[train], k, mode="nearest"))
        train &= abs(delay - pred) < 0.015
        if train.sum() < 4:
            raise ValueError("No consistent audio offset. Verify clip pairing and playback speed.")
    x = t[train]
    offsets = gaussian_filter1d(median_filter(delay[train], 3, mode="nearest"), 1.0)
    err_ms = abs(delay[test] - np.interp(t[test], x, offsets)) * 1000
    reliable = (err_ms <= 12).mean()
    if reliable < 0.70 or np.any(np.diff(x + offsets) <= 0):
        raise ValueError("Timing validation failed. Use matching uncut audio or manual anchors.")

    # No local shifts based on motion, aiming, clicks, or target coordinates.
    def clock(sec):
        ref_s = sec + np.interp(sec, x, offsets)
        return args.ref_zero_ms + 1000 * args.rate * ref_s

    def support(sec):
        j = np.searchsorted(x, sec)
        return abs(sec - x[max(0, j - 1)]) <= 2 or abs(sec - x[min(len(x) - 1, j)]) <= 2

    details = {
        "method": "audio",
        "reference_map_zero_ms": args.ref_zero_ms,
        "map_rate": args.rate,
        "coarse_ref_minus_camera_s": lag / sr,
        "coarse_peak_score": peak_score,
        "train_count": int(train.sum()),
        "held_out_count": int(test.sum()),
        "held_out_fraction_within_12ms": float(reliable),
        "held_out_abs_ms_p50_p90": np.percentile(err_ms, [50, 90]).tolist(),
        "max_anchor_gap_s": float(np.max(np.diff(x))),
        "camera_s_and_ref_minus_camera_s": np.column_stack((x, offsets)).round(7).tolist(),
    }
    return clock, support, details


def manual_model(args):
    x, y = np.asarray(sorted(args.anchor)).T
    if not np.all(np.isfinite([x, y])) or np.any(np.diff(x) <= 0) or np.any(np.diff(y) <= 0):
        raise ValueError("Manual anchors must increase in both time domains")
    if len(x) > 1:
        speed, offset = np.polyfit(x, y, 1)
    else:
        speed, offset = args.rate * 1000, y[0] - args.rate * 1000 * x[0]
    errors = abs(x * speed + offset - y)
    if errors.max() > 40:
        raise ValueError("Manual anchors disagree by >40 ms. Check for pauses, cuts or errors.")
    return (
        (lambda sec: sec * speed + offset),
        (lambda sec: True),
        {
            "method": "manual",
            "camera_s_and_map_ms": args.anchor,
            "ms_per_camera_second": float(speed),
            "map_ms_at_camera_zero": float(offset),
            "fit_max_abs_ms": float(errors.max()),
            "independent_validation": False,
        },
    )


def check_rect(rect, image):
    x, y, w, h = rect
    if min(x, y) < 0 or min(w, h) < 10 or x + w > image.shape[1] or y + h > image.shape[0]:
        raise ValueError(f"Invalid rectangle {rect} for {image.shape[1]}x{image.shape[0]} video")
    return image[y : y + h, x : x + w]


class Tracker:
    """Coarse full-region search and local subpixel refinement on the original image."""

    def __init__(self, patch):
        h, w = patch.shape
        if np.std(patch) < 8:
            raise ValueError("Template lacks contrast. Include the edges of the wheel.")
        self.scale = min(1.0, 28 / min(w, h))
        self.pattern = cv2.resize(
            patch, None, fx=self.scale, fy=self.scale, interpolation=cv2.INTER_AREA
        )
        self.variants = []
        for angle in (0, -15, 15, -30, 30):
            mat = cv2.getRotationMatrix2D(((w - 1) * 0.5, (h - 1) * 0.5), angle, 1.0)
            self.variants.append(
                cv2.warpAffine(patch, mat, (w, h), borderMode=cv2.BORDER_REPLICATE)
            )

    def locate(self, frame):
        small = cv2.resize(frame, None, fx=self.scale, fy=self.scale, interpolation=cv2.INTER_AREA)
        c = cv2.matchTemplate(small, self.pattern, cv2.TM_CCOEFF_NORMED)
        _, best, _, (u, v) = cv2.minMaxLoc(c)
        h, w = self.variants[0].shape
        hh, ww = self.pattern.shape
        c[max(0, v - hh // 2) : v + hh // 2 + 1, max(0, u - ww // 2) : u + ww // 2 + 1] = -1
        alt = float(c.max())
        xx, yy = round(u / self.scale), round(v / self.scale)
        radius = max(6, int(min(h, w) * 0.14))
        x, y = max(0, xx - radius), max(0, yy - radius)
        scan = frame[y : yy + h + radius, x : xx + w + radius]
        score = -np.inf
        for template in self.variants:
            q = cv2.matchTemplate(scan, template, cv2.TM_CCOEFF_NORMED)
            _, val, _, (a, b) = cv2.minMaxLoc(q)
            if val > score:
                i, j, score, grid = a, b, val, q
            if score > 0.97:
                break

        def subpixel(col, k):
            if k < 1 or k + 1 >= len(col):
                return 0.0
            a, b, c = col[k - 1 : k + 2].astype(float)
            return 0.5 * (c - a) / max(2 * b - a - c, 1e-9)

        dx, dy = subpixel(grid[j], i), subpixel(grid[:, i], j)
        conf = min(score, 0.5 + 1.5 * (max(score, best) - alt))
        if i in (0, grid.shape[1] - 1) or j in (0, grid.shape[0] - 1):
            conf = min(conf, 0.49)
        return x + i + dx + (w - 1) / 2, y + j + dy + (h - 1) / 2, float(np.clip(conf, 0, 1))


def run(args):
    numbers = [
        args.start,
        args.rate,
        args.adjust_ms,
        args.dup,
        *args.template,
        args.end,
        args.ref_zero_ms,
    ]
    if any(x is not None and not np.isfinite(x) for x in numbers):
        raise ValueError("Non-finite arguments are invalid")
    if args.dup < 0 or args.template[0] < 0:
        raise ValueError("Template time and duplicate threshold must be nonnegative")
    if args.start < 0 or (args.end is not None and args.end <= args.start) or not (args.rate > 0):
        raise ValueError("Invalid time range or map rate")
    if args.reference and args.ref_zero_ms is None:
        raise ValueError("Supply --ref-zero-ms, the map time in ms at reference media start")
    if args.anchor and args.ref_zero_ms is not None:
        raise ValueError("Use --ref-zero-ms only with --reference")
    if args.output.suffix.lower() != ".csv":
        raise ValueError("--output must end in .csv")
    info = args.output.with_suffix(".json")
    if any(p.exists() for p in (args.output, info)):
        raise ValueError("Choose a fresh output path for .csv and .json")
    still = frames(args.cam, args.template[0])
    try:
        when, image = next(still)
    except StopIteration:
        raise ValueError("Template timestamp is past the end of the clip")
    finally:
        still.close()
    rect = list(map(int, args.template[1:]))
    roi = args.roi or [0, 0, image.shape[1], image.shape[0]]
    check_rect(roi, image)
    if not all(0 <= r - o <= z - w for r, o, z, w in zip(rect[:2], roi[:2], roi[2:], rect[2:])):
        raise ValueError("Template must be inside the search region")
    tracker = Tracker(check_rect(rect, image))
    clock, support, details = audio_model(args) if args.reference else manual_model(args)
    previous = None
    seq = []
    for t, frame in frames(args.cam, args.start, args.end):
        if frame.shape != image.shape:
            raise ValueError("Frame geometry changed during the video")
        crop = check_rect(roi, frame)
        probe = np.ascontiguousarray(crop[::3, ::3])
        duplicate = previous is not None and cv2.mean(cv2.absdiff(previous, probe))[0] < args.dup
        if not duplicate:
            x, y, conf = tracker.locate(crop)
        previous = probe
        seq.append(
            [
                t,
                clock(t) + args.adjust_ms,
                x + roi[0],
                y + roi[1],
                conf if support(t) else 0,
                int(duplicate),
            ]
        )
    if not seq:
        raise ValueError("No frames in selected interval")
    a = np.array(seq)
    uniq = a[:, 5] == 0
    valid = uniq & (a[:, 4] >= 0.65)
    if valid.sum() < 1:
        raise ValueError("No valid matches. Verify ROI, template, audio overlap and timing.")
    metadata = {
        "sync": details,
        "adjustment_ms": args.adjust_ms,
        "frame_shape_hw": list(image.shape),
        "roi": roi,
        "template": [when, *rect],
        "frames": len(seq),
        "unique_frames": int(uniq.sum()),
        "accepted_unique": int(valid.sum()),
        "duplicate_threshold": args.dup,
        "valid_fraction_of_unique": float(valid.sum() / uniq.sum()),
        "median_unique_interval_ms": float(np.median(np.diff(a[uniq, 0])) * 1000)
        if uniq.sum() > 1
        else None,
    }
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["camera_s", "map_ms", "x", "y", "confidence", "duplicate"])
        for t, ms, x, y, c, d in seq:
            writer.writerow([f"{t:.9f}", f"{ms:.4f}", f"{x:.4f}", f"{y:.4f}", f"{c:.6f}", d])
    with info.open("x") as f:
        json.dump(metadata, f, indent=2, allow_nan=False)
    print(f"{valid.sum()}/{uniq.sum()} usable distinct frames. See {info} for sync checks.")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("cam", type=Path)
    p.add_argument("--output", required=True, type=Path)
    p.add_argument(
        "--template", type=float, nargs=5, required=True, metavar=("SEC", "X", "Y", "W", "H")
    )
    p.add_argument("--roi", type=int, nargs=4, metavar=("X", "Y", "W", "H"))
    p.add_argument("--start", type=float, default=0.0)
    p.add_argument("--end", type=float)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--reference", type=Path, help="Local reference at the same playback speed")
    g.add_argument("--anchor", nargs=2, type=float, action="append", metavar=("CAM_S", "MAP_MS"))
    p.add_argument("--ref-zero-ms", type=float, help="Map time at start of the reference")
    p.add_argument("--rate", type=float, default=1.0, help="Map seconds per reference second")
    p.add_argument(
        "--adjust-ms", type=float, default=0.0, help="Add a single signed shift to map_ms"
    )
    p.add_argument(
        "--dup", type=float, default=0.55, help="Mean absolute luma tolerance for duplicate frames"
    )
    args = p.parse_args()
    try:
        args.cam = args.cam.resolve(strict=True)
        if args.reference:
            args.reference = args.reference.resolve(strict=True)
        run(args)
    except (ValueError, OSError, subprocess.CalledProcessError) as e:
        p.error(str(e))


if __name__ == "__main__":
    main()
