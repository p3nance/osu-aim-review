# osu! Aim Review

A Codex skill for comparing an osu!standard replay with a recording of the player’s mouse or pen. You can also run the Python scripts directly.

[Install](INSTALL.md) · [Try the demo](#try-the-demo) · [Track a handcam](references/camera.md) · [Review a replay](references/replay-video.md) · [Cut a series](references/series.md)

![An English review frame with the game on the left, a projected playfield over a synthetic mouse on the right and a pair of motion traces below.](docs/review.jpg)

*Parallax, a synthetic play. At 00:12.800 the two paths end 10.5 camera pixels apart. That gap is intentional. You can reproduce this frame without downloading a map or recording a play.*

## What the two paths mean

Watch the wheel as the cursor reaches a circle. The yellow line follows the wheel in the video. The teal line starts at the same point and follows the displacement recorded in the replay. After 80 ms, the red segment connects their endpoints.

The field projected onto the hand can shift as the mouse drifts. The measurements use the original tracks, so sliding the overlay cannot improve the numbers. On a tablet, the field stays fixed.

A review runs at **1080p60** with a normal-speed lead-in, a quarter-speed repeat and a freeze frame. The percentages in the lower left count cursor steps that fall outside a pixel-grid tolerance. They depend on how the client handles input. A rotating mouse, a late camera frame or a change in grip can also separate the paths. None of these measurements alone establishes cheating.

## Try the demo

From the repository root, with the [environment active](INSTALL.md), run the following commands. Use an empty directory for the first command.

```sh
python tests/make_demo.py demo
python scripts/handcam_video.py --analysis demo/analysis --motion demo/motion \
  --camera demo/camera.mp4 --game demo/game.mp4 --game-zero-ms 0 \
  --press-ms 12800 --crop-width 720 --out demo/review.mp4
```

Open `demo/review.mp4`. The expected hold is at **00:12.800 on the map clock**. Check the corresponding row of `demo/motion/presses.csv`. The demo uses known wheel positions so you can test calibration and rendering separately from [optical tracking](references/camera.md#try-the-tracker-on-the-demo).

## Bring a play

| What you have | What you can check |
| --- | --- |
| A replay (`.osr`) | Recorded movement, timing and key transitions. |
| A replay and its exact `.osu` or `.osz` | Jumps, slider sections and cursor positions relative to circles. A diagram works without game footage. |
| A matching gameplay capture | The same moments inside the original play, with the recorded skin. |
| A handcam as well | An independent marker track, a drift-compensated overlay and matched movements away from presses. |

A useful first request in Codex is short.

> Use $osu-aim-review on the files in this folder. Track the wheel, show one typical jump and one larger gap, and give me an English video. Tell me how sensitive the result is to sync.

For a blind comparison, ask for `--blind` before opening score data. Keep the predictions, then compare them to the original local scores. Some exports drop mod fields. Two attempts on the same song can share the same audio, so check cursor movement too.

## Working notes

- [Replay analysis](references/analysis.md) covers exact map matching, input settings and the CSV columns.
- [Camera alignment](references/camera.md) covers shared audio, manual anchors and tracking confidence.
- [Motion and video](references/motion.md) explains calibration, comparison windows, the overlay and its controls.
- [Replay-only video](references/replay-video.md) explains the different marker legend and how to verify capture alignment.
- [Series](references/series.md) shows how to assemble multiple plays with chapters and an optional reveal.

The scripts process files locally. They don’t log into osu! or fetch beatmaps. Capture pixels and recorded audio can still contain a name or voice. Check both before sharing an export.
