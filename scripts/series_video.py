"""Assemble English handcam reviews and optional score reveals in manifest order."""

import argparse
import json
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import av
import cv2
import layout as ui

FPS = 60
PAGE_SIZE = 7
CALLS = {None: "—", "on": "Likely on", "off": "Likely off", "uncertain": "Uncertain"}


@dataclass
class Play:
    clip: Path
    frames: int
    audio: bool
    title: str
    jumps: int
    rates: list
    prediction: str
    result: str


def load(manifest):
    items = json.loads(manifest.read_text(encoding="utf-8-sig"))
    if not isinstance(items, list) or not items:
        raise ValueError("Expected a nonempty array of handcam reviews")
    for number, item in enumerate(items, 1):
        if not isinstance(item, dict) or not all(
            isinstance(item.get(k, ""), str) for k in ("clip", "analysis", "title", "result")
        ):
            raise ValueError(f"Play {number}: use text for paths and public labels")
        clip = (manifest.parent / item["clip"]).resolve()
        analysis = manifest.parent / item["analysis"] / "summary.json"
        meta = json.loads(analysis.read_text(encoding="utf-8"))
        call = item.get("prediction")
        if call is not None and (not isinstance(call, str) or call not in CALLS):
            raise ValueError(f"Play {number}: prediction must be on, off or uncertain")
        title = " ".join((item.get("title") or f"Play {number:02}").split())
        result = " ".join((item.get("result") or "").split())
        if not title or len(title) > 48 or len(result) > 48:
            raise ValueError(f"Play {number}: use short public labels (up to 48 characters)")
        grid = meta.get("mouse_grid") or {}
        rates = []
        for key in ("early", "late", "linear"):
            measure = grid.get(key) if grid.get("supported") else None
            rate = measure["off"] / measure["n"] if measure and measure["n"] else None
            rates.append(rate)
        with av.open(str(clip)) as media:
            v = media.streams.video[0]
            codec = v.codec_context
            if (codec.name, codec.width, codec.height, v.average_rate, codec.pix_fmt) != (
                "h264",
                1920,
                1080,
                FPS,
                "yuv420p",
            ) or v.frames < 1:
                raise ValueError(f"Play {number}: render an H.264 1080p60 handcam MP4 first")
            frames, audio = v.frames, bool(media.streams.audio)
        yield Play(clip, frames, audio, title, meta["counts"]["pairs"], rates, CALLS[call], result)


def header(c, right):
    for i, h in enumerate((12, 25, 41, 31, 17)):
        ui.line(c, (82 + 9 * i, 71 - h / 2), (82 + 9 * i, 71 + h / 2), ui.mint, 4)
    ui.label(c, 149, 81, "osu!   /   AIM REVIEW", 28)
    ui.label(c, 1840, 80, right, 23, ui.mint, mono=True, align=1)
    ui.line(c, (80, 120), (1840, 120), ui.grid, 2)


def cover(plays):
    image, c = ui.canvas()
    # Use the actual right panel, below its handcam badge, with no extra source files.
    with av.open(str(plays[0].clip)) as media:
        for n, frame in enumerate(media.decode(video=0)):
            if n >= min(90, plays[0].frames - 1):
                break
    crop = frame.to_ndarray(format="bgra")[198:700, 1092:1876]
    image[:, 450:] = cv2.resize(crop[:, 50:733], (1470, 1080))
    c = ui.ctx(image)
    fade = ui.ca.LinearGradient(450, 0, 1660, 0)
    for x, alpha in [(0, 1), (0.32, 1), (0.74, 0.15), (1, 0.03)]:
        fade.add_color_stop_rgba(x, *ui.ink, alpha)
    c.set_source(fade)
    c.paint()
    header(c, "HANDCAM SERIES")
    words = (
        ("Was Aim Assist", "enabled?")
        if any(p.prediction != "—" for p in plays)
        else ("Replay and", "handcam")
    )
    ui.label(c, 76, 488, words[0], 130, lim=995)
    ui.label(c, 76, 639, words[1], 130, ui.mint, lim=995)
    count = "1 play" if len(plays) == 1 else f"{len(plays)} plays"
    ui.label(c, 82, 766, f"{count}   /   Cursor and hand movement", 36, ui.soft, False)
    return image


def guide():
    image, c = ui.canvas()
    header(c, "READING THE OVERLAY")
    ui.label(c, 78, 252, "Two paths, one starting point", 70)
    ui.label(
        c,
        80,
        335,
        "Follow the markers on the handcam and the enlarged trace below it.",
        35,
        ui.soft,
        False,
    )
    entries = [
        ("Handcam", ui.gold, "Wheel or pen tip", "tracked in the video"),
        ("Replay", ui.mint, "Cursor displacement", "from the replay file"),
        ("Gap", ui.coral, "Distance between the", "two ends in camera pixels"),
    ]
    for i, (name, color, first, second) in enumerate(entries):
        x = 80 + 594 * i
        ui.rect(c, x, 414, 572, 345, ui.panel, r=16)
        if i == 2:
            ui.line(c, (x + 42, 503), (x + 94, 503), color, 8)
        else:
            ui.disk(c, (x + 64, 503), 21 if i else 15, color, 6 if i else 0)
        ui.label(c, x + 123, 520, name, 45, color)
        ui.label(c, x + 42, 622, first, 33)
        ui.label(c, x + 42, 678, second, 33, ui.soft, False)
    ui.label(
        c,
        82,
        886,
        "Off-grid steps differ from whole pixels by more than 0.1 px on either axis.",
        34,
        lim=1750,
    )
    ui.label(
        c,
        82,
        966,
        "Camera timing and grip changes can separate the paths. A gap alone cannot establish aim assist.",
        29,
        ui.soft,
        False,
        lim=1750,
    )
    return image


def recap(plays, start, reveal):
    image, c = ui.canvas()
    page = plays[start : start + PAGE_SIZE]
    scope = (
        f"PLAY {start + 1:02}" if len(page) == 1 else f"PLAYS {start + 1:02}–{start + len(page):02}"
    )
    header(c, f"{scope}    /    {len(plays):02}")
    ui.label(c, 78, 233, "Recorded settings" if reveal else "Replay summary", 68)
    headings = [(105, "PLAY"), (665, "JUMPS")]
    if reveal:
        headings += [(978, "PREDICTION"), (1270, "SCORE LABEL")]
    else:
        headings += [
            (847, "JUMP START"),
            (1050, "BEFORE CIRCLE"),
            (1290, "SLIDERS"),
            (1580, "PREDICTION"),
        ]
        ui.label(c, 1840, 219, "Share of off-grid cursor steps", 30, ui.soft, False, align=1)
    spacing = min(130, 544 // len(page))
    top = 339 + (544 - spacing * len(page)) // 2
    for x, name in headings:
        ui.label(c, x, top - 25, name, 20, ui.soft)
    for j, p in enumerate(page):
        y = top + j * spacing
        ui.rect(c, 80, y, 1760, spacing - 8, ui.panel, r=9)
        y += (spacing - 78) / 2
        ui.label(c, 106, y + 45, f"{start + j + 1:02}", 23, ui.dim, mono=True)
        ui.label(c, 178, y + 46, p.title, 29, lim=444)
        ui.label(c, 666, y + 46, f"{p.jumps:,}", 26, ui.soft, mono=True)
        ui.label(
            c,
            978 if reveal else 1580,
            y + 46,
            p.prediction,
            26,
            ui.gold if p.prediction == "Uncertain" else ui.mint,
            lim=148,
        )
        if reveal:
            ui.label(c, 1270, y + 46, p.result or "—", 26, ui.violet, lim=541)
        else:
            for x, rate in zip((847, 1050, 1290), p.rates):
                if rate is not None:
                    ui.animbar(c, x, y + 31, 77, 10, rate, ui.violet)
                ui.label(
                    c,
                    x + 91,
                    y + 46,
                    ui.pct(100 * rate) if rate is not None else "—",
                    24,
                    ui.violet if rate else ui.soft,
                    mono=True,
                    lim=98,
                )
    note = (
        "The score labels come from the supplied records. A dash marks a missing label."
        if reveal
        else "A dash means no verified grid, no qualifying steps or no recorded prediction."
    )
    ui.label(c, 82, 944, note, 30, ui.soft, False, lim=1755)
    ui.label(
        c,
        82,
        1004,
        "A replay shows processed input. These observations cannot prove cheating.",
        28,
        ui.soft,
        False,
    )
    return image


def ffmpeg(*args, stdout=None):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-n", *args], stdout=stdout, check=True)


def assemble(plays, output, keep_audio, folder):
    # Normalize time bases and strip ancillary tracks. Keep the existing review frames.
    parts, chapters = [], [";FFMETADATA1"]
    clock = 0
    keep_audio = keep_audio and any(p.audio for p in plays)
    with (folder / "audio.pcm").open("wb") as sound:

        def add(title, count, image=None, play=None):
            nonlocal clock
            dest = folder / f"{len(parts):04}.mp4"
            if image is not None:
                effect = (
                    f"fade=in:0:14,fade=out:{count - 17}:16,"
                    "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"
                )
                card = dest.with_suffix(".png")
                card.write_bytes(cv2.imencode(".png", image[:, :, :3])[1].tobytes())
                ffmpeg(
                    "-loop",
                    "1",
                    "-framerate",
                    "60",
                    "-i",
                    card,
                    "-frames:v",
                    str(count),
                    "-vf",
                    effect,
                    "-c:v",
                    "libx264",
                    "-colorspace",
                    "bt709",
                    "-color_trc",
                    "bt709",
                    "-color_primaries",
                    "bt709",
                    "-threads",
                    "4",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "16",
                    "-video_track_timescale",
                    "60000",
                    dest,
                )
            else:
                ffmpeg(
                    "-i",
                    play.clip,
                    "-map",
                    "0:v:0",
                    "-map_metadata",
                    "-1",
                    "-map_chapters",
                    "-1",
                    "-c:v",
                    "copy",
                    "-video_track_timescale",
                    "60000",
                    dest,
                )
                if keep_audio and play.audio:
                    ffmpeg(
                        "-i",
                        play.clip,
                        "-map",
                        "0:a:0",
                        "-t",
                        str(count / FPS),
                        "-ac",
                        "2",
                        "-ar",
                        "48000",
                        "-f",
                        "s16le",
                        "pipe:1",
                        stdout=sound,
                    )
            parts.append(f"file '{dest.name}'\nduration {count / FPS:.9f}\n")
            chapters.append(
                f"[CHAPTER]\nTIMEBASE=1/60\nSTART={clock}\nEND={clock + count}\ntitle={title}"
            )
            clock += count
            if keep_audio:
                sound.seek(clock * (48000 // FPS) * 4)  # 16-bit stereo, silence on cards
                sound.truncate()

        add("Handcam series", 4 * FPS, cover(plays))
        add("Reading the overlay", 8 * FPS, guide())
        for i, p in enumerate(plays, 1):
            add(f"Play {i:02}", p.frames, play=p)
        for reveal in [False, True]:
            if reveal and not any(p.result for p in plays):
                continue
            for start in range(0, len(plays), PAGE_SIZE):
                title = "Score reveal" if reveal else "Replay summary"
                add(f"{title} / {start // PAGE_SIZE + 1}", 10 * FPS, recap(plays, start, reveal))

    playlist, metadata = folder / "clips.txt", folder / "chapters.txt"
    playlist.write_text("".join(parts), encoding="utf-8")
    metadata.write_text("\n".join(chapters) + "\n", encoding="utf-8")
    audio = ["-f", "s16le", "-ar", "48000", "-ac", "2", "-i", sound.name] if keep_audio else []
    mapping = ["-map", "2:a:0", "-c:a", "aac", "-b:a", "224k"] if keep_audio else []
    video = folder / "series.mp4"
    ffmpeg(
        "-f",
        "concat",
        "-i",
        playlist,
        "-f",
        "ffmetadata",
        "-i",
        metadata,
        *audio,
        "-map",
        "0:v:0",
        *mapping,
        "-c:v",
        "copy",
        "-map_metadata",
        "1",
        "-map_chapters",
        "1",
        "-movflags",
        "+faststart",
        "-video_track_timescale",
        "60000",
        video,
    )
    with av.open(str(video)) as media:
        if media.streams.video[0].frames != clock:
            raise ValueError("Unexpected frame count after assembling the series")
    if output.exists():
        raise ValueError("Output appeared during rendering")
    video.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument(
        "--audio", action="store_true", help="Keep audio from the supplied review clips"
    )
    args = parser.parse_args()
    output = args.out.resolve()
    if output.exists() or output.suffix.lower() != ".mp4":
        raise ValueError("Choose a new MP4 output path")
    plays = list(load(args.manifest))
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        assemble(plays, output, args.audio, Path(tmp))


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        subprocess.CalledProcessError,
    ) as error:
        raise SystemExit(f"Unable to assemble series: {error}")
