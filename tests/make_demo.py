"""Build a silent synthetic pair and run the analysis and motion pipelines.

The CSV contains the exact wheel position used to draw each camera frame.
This exercises the renderer and calibration without testing object detection.
Fractional steps and a brief offset at 12.8 seconds are injected by design.
No samples, recordings, skins or usernames are read from the machine.
"""

import argparse
import hashlib
import json
import lzma
import math
import struct
import subprocess
import sys
from pathlib import Path

import cairocffi as cairo
import numpy as np

STEP, START, STOP = 160, 1600, 14400  # milliseconds
PRESS = 12800
POINTS = np.array(
    [
        (88, 122),
        (247, 56),
        (418, 152),
        (384, 316),
        (180, 329),
        (72, 192),
        (248, 154),
        (415, 81),
        (384, 276),
        (200, 303),
        (123, 129),
        (319, 57),
        (354, 175),
        (204, 175),
        (102, 302),
        (268, 330),
    ]
)
# Slot 12 is a 150-unit slider. It reaches the next point after one step.
SLOTS = np.arange(START, STOP, STEP)
SLIDER = 12
MINT, PURPLE, GOLD = (0.27, 0.98, 0.83), (0.71, 0.59, 1.0), (1.0, 0.78, 0.33)


def chart():
    lines = [
        """osu file format v14

[General]
Mode:0

[Metadata]
Title:Parallax
Artist:Simulation
Version:Synthetic

[Difficulty]
CircleSize:5
OverallDifficulty:8
ApproachRate:10
SliderMultiplier:1.5

[TimingPoints]
0,160,4,1,1,100,1,0

[HitObjects]"""
    ]
    for n, t in enumerate(SLOTS):
        slot = n % len(POINTS)
        if slot == SLIDER + 1:
            continue
        x, y = POINTS[slot]
        params = "1,0"
        if slot == SLIDER:
            a, b = POINTS[slot + 1]
            params = f"2,0,L|{a}:{b},1,150"
        lines.append(f"{x},{y},{t},{params},0:0:0:0:")
    return ("\n".join(lines) + "\n").encode()


def samples():
    """Construct the replay and camera paths in parallel, before encoding."""
    t = np.arange(0, STOP, 10)
    slot, phase = np.divmod(t - START, STEP)
    phase = phase[:, None] / STEP
    i = slot % len(POINTS)
    slider = i == SLIDER
    u = np.where(slider[:, None], phase, phase**2 * (3 - 2 * phase))
    path = POINTS[i] * (1 - u) + POINTS[(i + 1) % len(POINTS)] * u
    replay = np.round(path * 2.25) / 2.25
    # Known fractional steps in the last 40 ms of selected jumps and on sliders.
    edit = (slot >= 0) & (slot % 5 != 0) & (phase[:, 0] >= 0.75)
    edit |= (slot >= 0) & slider & (slot % 32 == SLIDER)
    replay[edit, 0] += np.sin(t[edit] / 5.0) * 0.22
    held = (slot >= 0) & (i != SLIDER + 1) & (slider | (phase[:, 0] < 0.25))
    keys = np.where(held, 1 + slot % 2, 0)
    # Fixed oblique camera, a little grip drift and a short physical offset.
    wheel = (path - [256, 192]) @ np.array([[0.49, 0.155], [-0.13, 0.41]])
    wheel += [467.0, 323.0] + np.c_[6 * np.sin(t / 2000.0), 4 * np.cos(t / 1300.0)]
    wheel += np.exp(-(((t[:, None] - PRESS) / 35.0) ** 2)) * [-8, 7]
    return t, replay, keys, wheel


def replay_bytes(map_bytes, t, positions, keys):
    digest = hashlib.md5(map_bytes, usedforsecurity=False).hexdigest().encode()
    frames = "".join(
        f"{dt}|{x:.6f}|{y:.6f}|{k},"
        for dt, (x, y), k in zip(np.diff(t, prepend=0), positions, keys)
    )
    payload = lzma.compress(frames.encode(), format=lzma.FORMAT_ALONE)
    # Empty player, replay hash, scoring fields and life graph.
    return (
        struct.pack("<BI", 0, 20240101)
        + b"\x0b\x20"
        + digest
        + bytes(2 + 23 + 1 + 8)
        + struct.pack("<i", len(payload))
        + payload
        + struct.pack("<q", -1)
    )


def context(image):
    h, w = image.shape[:2]
    surface = cairo.ImageSurface.create_for_data(image, cairo.FORMAT_RGB24, w, h)
    c = cairo.Context(surface)
    c.set_line_cap(cairo.LINE_CAP_ROUND)
    return c


def background(w, h, fabric=False):
    img = np.empty((h, w, 4), dtype=np.uint8)
    c = context(img)
    glow = cairo.RadialGradient(w * 0.28, h * 0.2, 0, w * 0.3, h * 0.28, w * 0.86)
    glow.add_color_stop_rgb(0, 0.115, 0.19, 0.25)
    glow.add_color_stop_rgb(1, 0.028, 0.04, 0.092)
    c.set_source(glow)
    c.paint()
    if fabric:
        weave = np.random.default_rng(4).normal(0, 4, (h, w, 1))
        weave[::2, 1::2] += 4
        img[:, :, :3] = np.clip(img[:, :, :3] + weave, 0, 255)
    else:
        for y in range(0, h, 24):
            for x in range(8, w, 24):
                disc(c, x, y, 1.0, MINT, 0.085)
    return img


def disc(c, x, y, radius, color, alpha=1.0, stroke=0.0):
    c.arc(x, y, radius, 0, math.tau)
    c.set_source_rgba(*color, alpha)
    if stroke:
        c.set_line_width(stroke)
        c.stroke()
    else:
        c.fill()


def capsule(c, a, b, width, color, alpha=1.0):
    c.move_to(*a)
    c.line_to(*b)
    c.set_source_rgba(*color, alpha)
    c.set_line_width(width)
    c.stroke()


def game_frame(bg, t, positions):
    img = bg.copy()
    c = context(img)
    c.select_font_face("Open Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    c.set_font_size(16)
    c.set_source_rgba(0.77, 0.88, 0.98, 0.86)
    c.move_to(24, 36)
    c.show_text("SYNTHETIC")
    c.translate(512, 298)
    c.scale(1.2, 1.2)
    c.translate(-256, -192)
    for n in reversed(np.flatnonzero((SLOTS > t - 260) & (SLOTS <= t + 540))):
        slot = n % len(POINTS)
        if slot == SLIDER + 1:
            continue
        dt = SLOTS[n] - t
        alpha = min(1.0, (540 - dt) / 140.0, 1 + (dt + STEP * (slot == SLIDER)) / 100.0)
        if alpha <= 0:
            continue
        x, y = POINTS[slot]
        color = (MINT, PURPLE, GOLD)[n % 3]
        if slot == SLIDER:
            for width, col in [(66, color), (61, (0.11, 0.16, 0.23))]:
                capsule(c, (x, y), POINTS[slot + 1], width, col, alpha)
        disc(c, x, y, 33, (0.03, 0.06, 0.12), alpha)
        disc(c, x, y, 31, color, 0.24 * alpha)
        disc(c, x, y, 32, color, alpha, 3)
        disc(c, x, y, 32 + abs(dt) * 0.122, color, alpha * 0.78, 1.7)
        c.set_font_size(28)
        c.set_source_rgba(1, 1, 1, alpha)
        c.move_to(x - 8, y + 10)
        c.show_text(str(n % 5 + 1))
    p = t // 10
    for j in range(max(1, p - 9), p + 1):
        a = (10 - p + j) / 10.0
        capsule(c, positions[j - 1], positions[j], 8 * a, MINT, 0.62 * a)
    for r, col, a in [
        (20, MINT, 0.15),
        (12, (0.02, 0.05, 0.08), 1.0),
        (9, MINT, 1.0),
        (4, (1, 1, 1), 1.0),
    ]:
        disc(c, *positions[p], r, col, a)
    return img


def mouse_frame(bg, wheel):
    img = bg.copy()
    c = context(img)
    c.translate(*wheel)
    c.rotate(0.306)

    def shell():
        c.move_to(0, -79)
        c.curve_to(84, -79, 102, -39, 95, 42)
        c.curve_to(90, 112, 126, 148, 89, 209)
        c.curve_to(58, 260, -60, 260, -89, 209)
        c.curve_to(-126, 148, -90, 112, -95, 42)
        c.curve_to(-102, -39, -84, -79, 0, -79)
        c.close_path()

    for j in range(10):
        c.save()
        c.translate(10, 22)
        shell()
        c.set_source_rgba(0, 0.02, 0.04, 0.095)
        c.set_line_width(4 * j + 1)
        c.stroke_preserve()
        c.fill()
        c.restore()
    c.save()
    c.translate(0, 7)
    shell()
    c.set_source_rgb(0.15, 0.23, 0.3)
    c.fill()
    c.restore()
    shell()
    finish = cairo.RadialGradient(-32, 53, 1, -18, 67, 180)
    finish.add_color_stop_rgb(0.0, 0.97, 0.99, 1.0)
    finish.add_color_stop_rgb(0.64, 0.84, 0.89, 0.95)
    finish.add_color_stop_rgb(1.0, 0.51, 0.59, 0.70)
    c.set_source(finish)
    c.fill_preserve()
    c.set_source_rgb(0.65, 0.74, 0.8)
    c.set_line_width(2)
    c.stroke()
    dark = (0.05, 0.09, 0.14)
    capsule(c, (0, -79), (0, 83), 3, dark)
    c.move_to(-94, 59)
    c.curve_to(-46, 90, 46, 90, 94, 59)
    c.stroke()
    capsule(c, (0, -30), (0, 45), 32, dark)
    capsule(c, (0, -21), (0, 21), 21, (0.27, 0.35, 0.44))
    for y in range(-25, 26, 5):
        capsule(c, (-8, y), (8, y), 2, dark)
    disc(c, 0, 42, 4, MINT)
    return img


def encode(path, fps, bg, draw):
    h, w = bg.shape[:2]
    command = [
        "ffmpeg",
        "-v",
        "error",
        "-n",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgra",
        "-s",
        f"{w}x{h}",
        "-r",
        str(fps),
        "-i",
        "-",
        "-an",
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-preset",
        "veryfast",
        "-crf",
        "16",
        "-pix_fmt",
        "yuv420p",
        str(path),
    ]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
        for t in range(0, STOP, 1000 // fps):
            encoder.stdin.write(draw(bg, t).data)
    if encoder.returncode:
        raise SystemExit(f"Encoding failed for {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, help="A new or empty directory")
    out = parser.parse_args().out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("Choose an empty output directory.")
    t, replay, keys, wheel = samples()
    data = chart()
    (out / "demo.osu").write_bytes(data)
    (out / "demo.osr").write_bytes(replay_bytes(data, t, replay, keys))
    # 25 fps ground truth. No optical tracking or audio clock needed for this test.
    np.savetxt(
        out / "synthetic-tracks.csv",
        np.c_[t / 1000.0, t, wheel, np.ones(len(t))][::4],
        delimiter=",",
        header="camera_s,map_ms,x,y,confidence",
        comments="",
        fmt="%.6f",
    )
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    subprocess.run(
        [
            sys.executable,
            scripts / "analyze.py",
            out / "demo.osr",
            "--map",
            out / "demo.osu",
            "--screen",
            "1920",
            "1080",
            "--mouse-grid",
            "--blind",
            "--out",
            out / "analysis",
        ],
        check=True,
    )
    subprocess.run(
        [
            sys.executable,
            scripts / "motion.py",
            "--analysis",
            out / "analysis",
            "--tracks",
            out / "synthetic-tracks.csv",
            "--out",
            out / "motion",
        ],
        check=True,
    )
    fit = json.loads((out / "motion" / "motion.json").read_text())
    clicks = np.genfromtxt(out / "motion" / "presses.csv", delimiter=",", names=True)
    gap = clicks["error_px"][clicks["press_ms"] == PRESS]
    if fit["warnings"] or abs(fit["lag_ms"]) > 1 or len(gap) != 1 or not 9 < gap[0] < 12:
        raise SystemExit("Unexpected calibration or missing synthetic offset.")
    encode(out / "game.mp4", 50, background(1024, 576), lambda img, ms: game_frame(img, ms, replay))
    encode(
        out / "camera.mp4",
        25,
        background(960, 720, fabric=True),
        lambda img, ms: mouse_frame(img, wheel[ms // 10]),
    )
    print(f"Synthetic files in {out}. Use --press-ms {PRESS} --game-zero-ms 0.")


if __name__ == "__main__":
    main()
