"""Render measured osu! replay episodes against game footage or a clearly labeled diagram."""

import argparse
import csv
import json
import math
import subprocess
import sys
from pathlib import Path

import av
import cairocffi as cairo
import cv2
import numpy as np

W, H, FPS = 1920, 1080, 60


def rgb(hex_color):
    return tuple(value / 255 for value in bytes.fromhex(hex_color))


INK = rgb("090d15")
PANEL = rgb("121b28")
GRID = rgb("2c3d50")
WHITE = rgb("f8fbff")
CYAN = rgb("46ebcc")
GOLD = rgb("ffcc55")
VIOLET = rgb("b4a0ff")
MUTED = rgb("afc0d6")
LEFT = (44, 124, 1024, 576)
RIGHT = (1092, 124, 784, 576)
NORMAL, SLOW, ZOOM = 192, 144, 30
HOLDS = (72, 54, 180)
EPISODE = NORMAL + SLOW + ZOOM + sum(HOLDS)
cv2.setNumThreads(1)


def valid(condition, reason):
    if not condition:
        raise ValueError(reason)


def context(image):
    surface = cairo.ImageSurface.create_for_data(image, cairo.FORMAT_RGB24, W, H)
    c = cairo.Context(surface)
    c.set_line_join(cairo.LINE_JOIN_ROUND)
    c.set_line_cap(cairo.LINE_CAP_ROUND)
    return c


def label(c, x, y, text, size, color=WHITE, width=820, center=False, bold=True):
    c.select_font_face("Open Sans", 0, int(bold))
    c.set_font_size(size)
    span = c.text_extents(text)[4]
    if span > width:
        c.set_font_size(size * width / span)
        span = width
    c.move_to(x - span / 2 if center else x, y)
    c.set_source_rgb(*color)
    c.show_text(text)


def circle(c, xy, radius, color, stroke=0):
    c.new_sub_path()
    c.arc(*xy, radius, 0, math.tau)
    c.set_source_rgb(*color)
    if stroke:
        c.set_line_width(stroke)
        c.stroke()
    else:
        c.fill()


def dot(c, xy, color, size=14):
    circle(c, xy, size + 5, INK)
    circle(c, xy, size, color)


def path(c, points, color, width):
    c.move_to(*points[0])
    for p in points[1:]:
        c.line_to(*p)
    c.set_source_rgb(*color)
    c.set_line_width(width)
    c.stroke()


def timestamp(ms):
    ms = round(ms)
    sign = "-" if ms < 0 else ""
    ms = abs(ms)
    return f"{sign}{ms // 60000:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"


def csv_rows(folder, name):
    with (folder / name).open(encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)


def read_analysis(args):
    meta = json.loads((args.analysis / "summary.json").read_text(encoding="utf-8"))
    args.meta = meta
    title = " ".join(str(args.title or meta.get("title") or "osu!").split())
    args.name = title if len(title) <= 38 else title[:36] + "…"
    args.rate = float(meta.get("rate") or 1)
    if args.speed is None:
        args.speed = args.rate
    valid(all(0.05 <= n <= 10 for n in [args.rate, args.speed]), "Check rate and speed")
    valid(
        (args.video is not None) or (not args.playfield and args.map_start_ms is None),
        "Supply --video for playback timing or field overrides",
    )
    args.samples = np.array(
        [
            (float(r["t_ms"]), float(r["x"]), float(r["y"]))
            for r in csv_rows(args.analysis, "replay.csv")
        ],
        dtype=float,
    )
    valid(len(args.samples) > 1 and np.isfinite(args.samples).all(), "Invalid replay.csv")
    args.samples = args.samples[args.samples[:, 0].argsort(kind="stable")]
    objects = args.analysis / "objects.csv"
    args.circles = np.empty((0, 3))
    if not args.video and objects.exists():
        circles = [
            (float(o["object_ms"]), float(o["x"]), float(o["y"]))
            for o in csv_rows(args.analysis, "objects.csv")
            if o["type"] == "circle"
        ]
        args.circles = np.array(circles, dtype=float).reshape((-1, 3))
        valid(np.isfinite(args.circles).all(), "Invalid circle positions")
    jumps = {
        int(float(row["t_ms"])): row
        for row in csv_rows(args.analysis, "jumps.csv")
        if row.get("eligible", "1") == "1"
    }
    times = args.press_ms or meta.get("recommendations_ms", [])[:1]
    valid(times, "No mapped jump selected. Supply a matching map and an analyzed jump.")
    for t in dict.fromkeys(map(int, times)):
        valid(t in jumps, f"{t} ms missing or ineligible in jumps.csv")
        jump = jumps[t]
        center = np.array([float(jump[k]) for k in ("cx", "cy")])
        radius = float(jump["radius"])
        pre = int(float(jump["pre_ms"]))
        valid(
            np.isfinite(center).all() and 0 < radius < 200 and 0 < pre < 800,
            "Invalid geometry or pre_ms",
        )
        sel = args.samples[(args.samples[:, 0] >= t - pre) & (args.samples[:, 0] <= t)]
        valid(
            len(sel) >= 2 and sel[0, 0] == t - pre and sel[-1, 0] == t,
            f"No exact before/press samples at {t - pre}, {t} ms",
        )
        for stamp in (t - pre, t):
            xy = sel[sel[:, 0] == stamp, 1:]
            valid(np.max(np.ptp(xy, axis=0)) < 0.01, f"Ambiguous positions at {stamp} ms")
        yield t, center, radius, sel


def geometry(args):
    if not args.video:
        return np.array([384.0, 126.0]), 2.25
    valid(
        args.map_start_ms is not None and np.isfinite(args.map_start_ms),
        "Supply --map-start-ms for the first displayed frame. Verify with --check.",
    )
    valid(args.video.is_file(), "Expected a local game recording")
    with av.open(str(args.video.resolve())) as src:
        frame = next(src.decode(video=0))
        w, h = frame.width, frame.height
        valid(frame.time is not None, "Game recording needs presentation timestamps")
        args.first_pts_ms = frame.time * 1000
    args.factor = min(W / w, H / h)
    args.pad = np.round((np.array([W, H]) - np.array([w, h]) * args.factor) / 2).astype(int)
    if args.playfield:
        x, y, fw, fh = args.playfield
        valid(fw > 0 and fh > 0 and abs(fw / fh - 4 / 3) < 0.01, "Use a 4:3 playfield")
        valid(x >= 0 and y >= 0 and x + fw <= w + 1 and y + fh <= h + 1, "Playfield outside frame")
        scale = fw / 512
    else:
        scale = h / 480
        x, y = w / 2 - 256 * scale, 56 * scale
        valid(x >= 0, "Provide an uncropped game frame or --playfield")
    print(
        "Manual video timing. Verify the predicted positions on the --check sheet.", file=sys.stderr
    )
    return args.pad + np.array([x, y]) * args.factor, scale * args.factor


def video_frames(args, times):
    # PTS relative to the first displayed frame. No local time warping.
    requested = (np.array(times) - args.map_start_ms) / args.speed + args.first_pts_ms
    valid(requested[0] >= args.first_pts_ms - 1, "Capture starts too late for selected moment")
    with av.open(str(args.video.resolve())) as src:
        stream = src.streams.video[0]
        stream.codec_context.thread_count = 2
        start = int((requested[0] - 300) / (1000 * stream.time_base))
        if requested[0] - args.first_pts_ms > 1500:
            src.seek(start, stream=stream, backward=True)
        it = src.decode(video=0)
        right, left, cached = next(it), None, None
        for target in requested:
            while right is not None and right.time * 1000 < target:
                left, right = right, next(it, None)
            frame = min(
                (f for f in (left, right) if f is not None),
                key=lambda f: abs(f.time * 1000 - target),
            )
            dt = frame.time * 1000 - target
            valid(abs(dt) <= 60, "Gap or missing footage near requested time")
            if cached != frame.pts:
                srcimg = frame.to_ndarray(format="bgra")
                x, y = args.pad
                image = np.zeros((H, W, 4), np.uint8)
                image[y : H - y, x : W - x] = cv2.resize(
                    srcimg, (W - 2 * x, H - 2 * y), interpolation=cv2.INTER_AREA
                )
                cached = frame.pts
            yield image, args.map_start_ms + (frame.time * 1000 - args.first_pts_ms) * args.speed


def registration_sheet(args, event):
    t, center, radius, _ = event
    times = t + args.rate * np.array([-2380, -1700, -900, -170, -50, 0])
    panels = []
    for image, tm in video_frames(args, times):
        image = image.copy()
        c = context(image)
        xy = np.array([np.interp(tm, args.samples[:, 0], v) for v in args.samples[:, 1:].T])
        predicted = args.origin + args.scale * xy
        for color, lw in [(INK, 11), (CYAN, 5)]:
            circle(c, predicted, 53, color, lw)
        dot(c, predicted, CYAN, 6)
        if tm > t - 220:
            circle(c, args.origin + center * args.scale, radius * args.scale, GOLD, 3)
        label(c, 960, 86, timestamp(tm), 48, CYAN, center=True)
        panels.append(cv2.resize(image[:, :, :3], (720, 405), interpolation=cv2.INTER_AREA))
    return np.vstack([np.hstack(panels[j : j + 2]) for j in range(0, 6, 2)])


def box(c, x, y, w, h, color, radius=0):
    if radius:
        r = min(radius, w / 2, h / 2)
        c.new_sub_path()
        for i, (u, v) in enumerate(
            ((x + w - r, y + r), (x + w - r, y + h - r), (x + r, y + h - r), (x + r, y + r))
        ):
            c.arc(u, v, r, (i - 1) * math.pi / 2, i * math.pi / 2)
        c.close_path()
    else:
        c.rectangle(x, y, w, h)
    c.set_source_rgb(*color)
    c.fill()


def ease(t):
    t = min(1.0, max(0.0, t))
    return t * t * (3 - 2 * t)


def trail(args, tm):
    # Draw only recorded samples, with no interpolation over missing input.
    u, v = np.searchsorted(args.samples[:, 0], [tm - 130 * args.rate, tm + 0.00001])
    points = args.samples[u:v]
    if not len(points) or tm - points[-1, 0] > 50 * args.rate:
        return np.empty((0, 2))
    return points[:, 1:]


def draw_grid(c, origin, scale):
    for i in range(9):
        path(c, origin + scale * np.array([[64 * i, 0], [64 * i, 384]]), GRID, 1.5)
    for j in range(7):
        path(c, origin + scale * np.array([[0, 64 * j], [512, 64 * j]]), GRID, 1.5)


def diagram(args, event, tm):
    _, center, radius, _ = event
    image = np.empty((H, W, 4), np.uint8)
    c = context(image)
    box(c, 0, 0, W, H, PANEL)
    origin, scale = args.origin, args.scale
    draw_grid(c, origin, scale)
    a, b = np.searchsorted(args.circles[:, 0], [tm - 80, tm + 400])
    for _, x, y in args.circles[a:b]:
        circle(c, origin + scale * np.array([x, y]), radius * scale, MUTED, 3)
    circle(c, origin + center * scale, radius * scale, VIOLET, 6)
    circle(c, origin + center * scale, 6, VIOLET)
    points = origin + scale * trail(args, tm)
    if len(points):
        for point in points[:-1]:
            circle(c, point, 8, MUTED)
        dot(c, points[-1], WHITE, 13)
    label(
        c,
        960,
        1041,
        "White dot   /   cursor         Violet ring   /   selected circle",
        34,
        MUTED,
        width=1580,
        center=True,
        bold=False,
    )
    return image, tm


def frames(args, event, times):
    if args.video:
        yield from video_frames(args, times)
    else:
        for tm in times:
            yield diagram(args, event, tm)


def overview(c, meta):
    """Keep device-independent statistics available when the grid is unsupported."""
    grid = meta.get("mouse_grid") or {}
    eligible = meta.get("counts", {}).get("eligible", 0)
    if grid.get("supported"):
        title = "Off-grid cursor steps"
        suffix = "Full replay   /   off-grid ÷ eligible steps"
        values = [
            (key, grid[name]["fraction"])
            for key, name in [
                ("Start of jump", "early"),
                ("Before circle", "late"),
                ("Straight sliders", "linear"),
            ]
        ]
    else:
        title = "Distance at press"
        suffix = f"{eligible:,} eligible jumps   /   % of radius"
        stats = meta.get("jump_error_r") or {}
        values = [
            (key, stats.get(name))
            for key, name in [
                ("10th percentile", "p10"),
                ("Median", "median"),
                ("90th percentile", "p90"),
            ]
        ]
    label(c, 74, 769, title, 31)
    label(c, 805, 767, suffix, 22, MUTED, width=447, center=True, bold=False)
    span = max([1.0] + [value for _, value in values if value is not None])
    counts = [grid[name] for name in ("early", "late", "linear")] if grid.get("supported") else []
    width = 390 if counts else 530
    for j, (name, value) in enumerate(values):
        y = 825 + j * 58
        label(c, 74, y, name, 25, MUTED, bold=False)
        box(c, 327, y - 17, width, 14, GRID, 7)
        if value is not None and value > 0:
            box(c, 327, y - 17, max(3, width * value / span), 14, VIOLET, 7)
        if counts and value is not None:
            part = counts[j]
            label(c, 813, y, f"{part['off']:,}/{part['n']:,}", 22, MUTED, width=152, center=True)
        number = "—" if value is None else f"{value * 100:.1f}%"
        label(c, 961, y, number, 28, VIOLET if value else MUTED, width=168, center=True)


def backdrop(args, number, count):
    image = np.empty((H, W, 4), np.uint8)
    c = context(image)
    box(c, 0, 0, W, H, INK)
    box(c, 44, 35, 123, 55, PANEL, 9)
    label(c, 105, 72, f"{number:02} / {count:02}", 23, CYAN, width=105, center=True)
    label(c, 191, 76, args.name, 42, width=1000)
    box(c, 44, 107, 1832, 4, GRID)
    for x, y, w, h in (LEFT, RIGHT):
        box(c, x - 1, y - 1, w + 2, h + 2, GRID)
        box(c, x, 722, w, 266, PANEL, 14)
    box(c, *RIGHT, PANEL)
    overview(c, args.meta)
    return image


def detail(c, args, event, tm, zoom, stage):
    """Frame the selected target without inferring a hand position."""
    _, center, radius, samples = event
    x, y, w, h = RIGHT
    # The diagram already shows the full playfield on the left.
    # With footage, keep a wide coordinate view until the freeze.
    wide = min((h - 60) / (384 + 2 * radius), w / (512 + 2 * radius)) if args.video else 75 / radius
    reach = np.max(abs(samples[:, 1:] - center))
    tight = min(196 / radius, 216 / max(1.0, reach))
    scale = wide + (tight - wide) * zoom
    focus = (1 - zoom) * np.array([256, 192]) + zoom * center if args.video else center
    anchor = np.array([x + w / 2, y + h / 2 + 27])
    origin = anchor - scale * focus
    goal = origin + scale * center
    c.save()
    c.rectangle(x, y + 54, w, h - 54)
    c.clip()
    draw_grid(c, origin, scale)
    circle(c, goal, radius * scale, VIOLET, 4)
    circle(c, goal, 4, VIOLET)
    if stage < 0:
        points = origin + scale * trail(args, tm)
        if len(points):
            for point in points[:-1]:
                circle(c, point, 4, MUTED)
            delta = points[-1] - anchor
            edge = max(abs(delta[0]) / (w / 2 - 26), abs(delta[1]) / ((h - 54) / 2 - 26))
            if edge <= 1:
                dot(c, points[-1], WHITE, 8)
            else:
                # Indicate the direction of an off-screen cursor, never a fake sample.
                tip = anchor + delta / edge
                front = delta / np.linalg.norm(delta)
                side = np.array([-front[1], front[0]])
                tail = tip - 17 * front
                path(c, [tail - 10 * side, tip, tail + 10 * side], WHITE, 5)
    else:
        points = origin + scale * samples[:, 1:]
        if stage and max(np.diff(samples[:, 0])) <= 35 * args.rate:
            path(c, points, INK, 11)
            path(c, points, GOLD, 5)
        near = np.linalg.norm(points[-1] - points[0]) < 32
        dot(c, points[0], CYAN, 24 if near and stage else 13)
        if stage:
            dot(c, points[-1], GOLD, 12)
    c.restore()
    label(
        c,
        x + 26,
        y + 37,
        "REPLAY COORDINATES" if args.video else "TARGET DETAIL",
        19,
        CYAN,
        width=230,
    )
    label(
        c,
        x + w - 138,
        y + 37,
        f"Circle radius   {radius:g} osu!",
        19,
        MUTED,
        width=224,
        center=True,
        bold=False,
    )


def measurements(c, args, event, tm, stage):
    t, center, radius, samples = event
    pre = round(t - samples[0, 0])
    d = np.linalg.norm(samples[[0, -1], 1:] - center, axis=1) / radius
    label(c, 1122, 769, "Distance to center", 29)
    label(c, 1628, 767, "% of circle radius", 21, MUTED, bold=False)
    if stage < 0:
        points = trail(args, tm)
        coords = (
            f"{100 * np.linalg.norm(points[-1] - center) / radius:.1f}%" if len(points) else "—"
        )
        dot(c, (1135, 833), WHITE, 7)
        label(c, 1166, 842, "Latest replay sample", 26)
        label(c, 1720, 842, coords, 30, width=230, center=True)
        label(c, 1122, 924, "Press at " + timestamp(t), 30, GOLD)
        label(c, 1551, 924, f"{tm - t:+.0f} map ms", 26, MUTED, width=296)
    else:
        for j, (name, color, value) in enumerate(
            [(f"{pre} map ms before", CYAN, d[0]), ("At press", GOLD, d[1])]
        ):
            if j > stage:
                break
            y = 842 + 81 * j
            dot(c, (1136, y - 10), color, 10)
            label(c, 1165, y, name, 27, color, width=281)
            relation = "On edge" if 0.995 < value < 1.005 else "Inside" if value <= 1 else "Outside"
            label(c, 1496, y, relation, 26, MUTED, bold=False)
            label(c, 1745, y, f"{100 * value:.1f}%", 29, color, width=186, center=True)
    if stage == 2:
        change = (
            "closer to the center"
            if d[1] < d[0] - 0.005
            else "farther from the center"
            if d[1] > d[0] + 0.005
            else "at nearly the same distance"
        )
        return f"The cursor was {change} at the press. A single jump cannot establish aim assist."
    if stage >= 0:
        return "Teal marks the sample before the press. Yellow marks the sample at the press."
    if args.video:
        return "The white dot follows replay samples. The violet ring marks the selected target."
    return "The right panel centers on the selected circle. A white arrow points toward the cursor when it moves out of view."


def compose(base, image, args, event, tm, frame, zoom=0.0, stage=-1):
    t, center, radius, _ = event
    result = base.copy()
    x, y, w, h = LEFT
    # Preserve the full source frame, including any letterbox padding.
    result[y : y + h, x : x + w] = cv2.resize(image, (w, h), interpolation=cv2.INTER_AREA)
    c = context(result)
    if args.video and -225 < (tm - t) / args.rate < 50:
        c.save()
        c.rectangle(*LEFT)
        c.clip()
        goal = np.array([x, y]) + (args.origin + center * args.scale) * w / W
        for j in range(4):
            ang = math.pi * (0.5 * j + 0.25)
            c.new_sub_path()
            c.arc(*goal, radius * args.scale * w / W + 10, ang - 0.18, ang + 0.18)
            c.set_source_rgb(*VIOLET)
            c.set_line_width(4)
            c.stroke()
        c.restore()
    phase, color = (
        ("NORMAL SPEED", CYAN)
        if frame < NORMAL
        else ("SLOW MOTION   /   0.125×", GOLD)
        if frame < NORMAL + SLOW
        else ("FREEZE FRAME", VIOLET)
    )
    label(c, 1440, 72, phase, 22, color, width=360, center=True)
    label(c, 1761, 75, timestamp(t if stage >= 0 else tm), 33, width=230, center=True)
    box(c, 44, 107, 1832 * (frame + 1) / EPISODE, 4, color)
    detail(c, args, event, tm, zoom, stage)
    note = measurements(c, args, event, tm, stage)
    label(c, 46, 1045, "GAME CAPTURE" if args.video else "MAP DIAGRAM", 21, CYAN)
    label(c, 277, 1046, note, 25, width=1589, bold=False)
    if args.video and frame >= NORMAL + SLOW:
        box(c, x + 12, y + 12, 310, 42, INK, 6)
        label(c, x + 27, y + 41, f"VIDEO FRAME   {tm - t:+.1f} map ms", 19, MUTED, width=280)
    return result


def episode(args, event, number, count):
    t = event[0]
    base = backdrop(args, number, count)
    normal = t + args.rate * (np.arange(NORMAL) / FPS - 2.9) * 1000
    slow = t + args.rate * (np.arange(SLOW) / FPS - 2.4) * 125
    frame = 0
    for times in (normal, slow):
        for image, ms in frames(args, event, times):
            yield compose(base, image, args, event, ms, frame)
            frame += 1
    image, ms = next(frames(args, event, [t]))
    print(f"Press {t} ms. Selected frame at {ms:.2f} ms on the supplied timeline.")
    for i in range(ZOOM):
        yield compose(base, image, args, event, ms, frame, ease((i + 1) / ZOOM))
        frame += 1
    for stage, duration in enumerate(HOLDS):
        for _ in range(duration):
            yield compose(base, image, args, event, ms, frame, 1.0, stage)
            frame += 1


def render(args, events):
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-n",
        "-v",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgra",
        "-video_size",
        "1920x1080",
        "-framerate",
        str(FPS),
        "-i",
        "-",
        "-filter_threads",
        "1",
        "-vf",
        "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
        "-c:v",
        "libx264",
        "-crf",
        "16",
        "-preset",
        "veryfast",
        "-threads",
        "4",
        "-colorspace",
        "bt709",
        "-color_trc",
        "bt709",
        "-color_primaries",
        "bt709",
        "-an",
        "-movflags",
        "+faststart",
        str(args.out.resolve()),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for index, event in enumerate(events, 1):
            for frame in episode(args, event, index, len(events)):
                proc.stdin.write(frame.data)
    finally:
        proc.stdin.close()
        proc.wait()
    valid(proc.returncode == 0, "ffmpeg failed")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--analysis", type=Path, required=True)
    p.add_argument("--title", help="Override the displayed map title")
    p.add_argument("--video", type=Path, help="Local uncut gameplay. Default uses a diagram.")
    p.add_argument("--map-start-ms", type=float, help="Map ms of the first video frame")
    p.add_argument("--speed", type=float, help="Map seconds per recorded second, including mods")
    p.add_argument(
        "--playfield",
        type=float,
        nargs=4,
        metavar=("X", "Y", "WIDTH", "HEIGHT"),
        help="512×384 playfield in source pixels, not the full window",
    )
    p.add_argument(
        "--press-ms",
        type=int,
        action="append",
        help="Key time in jumps.csv. Repeat for multiple episodes.",
    )
    p.add_argument("--check", type=Path, help="Registration contact sheet (.jpg or .png)")
    p.add_argument("--out", type=Path, help="New 1080p60 silent .mp4")
    args = p.parse_args()
    valid(args.check or args.out, "Request --check or --out")
    if args.check:
        valid(
            args.video and args.check.suffix.lower() in (".jpg", ".png"),
            "Check needs footage and a .jpg or .png",
        )
    if args.out:
        valid(not args.out.exists(), "Use a new output filename")
        valid(args.out.suffix.lower() == ".mp4", "Use .mp4")
    events = list(read_analysis(args))
    args.origin, args.scale = geometry(args)
    if args.check:
        for i, event in enumerate(events):
            check = args.check
            if len(events) > 1:
                check = check.with_name(check.stem + f"-{i + 1}" + check.suffix)
            sheet = registration_sheet(args, event)
            encoded = cv2.imencode(check.suffix, sheet)[1]
            check.parent.mkdir(exist_ok=True, parents=True)
            with check.open("xb") as f:
                f.write(encoded)
    if args.out:
        args.out.parent.mkdir(exist_ok=True, parents=True)
        render(args, events)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, StopIteration) as e:
        sys.exit(f"Unable to render: {e or 'missing video frames'}")
