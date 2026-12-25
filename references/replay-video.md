# Replay video without a handcam

Use `scripts/replay_video.py` with an analysis directory from `analyze.py`. Check the map hash and warnings in `summary.json` first. The renderer needs a matched map and at least one eligible jump. A bare replay without a map can describe motion but cannot establish the position of the target.

Run these examples from the skill directory with the Python environment activated. Replace the example paths, timestamps and speed with the values for the recording.

## From a replay alone

```sh
python scripts/replay_video.py --analysis work/run --out outputs/diagram.mp4
```

Without footage the left panel says **Map diagram**. It shows the latest recorded cursor samples in white, nearby circles in gray and the selected circle in violet. The right panel centers on that circle. A white arrow points toward the cursor when it leaves the detail view. The diagram omits slider bodies, approach timing and game effects.

The renderer uses the first recommended press by default. To select your own, repeat `--press-ms` with values from the `t_ms` column of eligible rows in `jumps.csv`. Choose a typical jump alongside an unusual one. `--title "Play 01"` replaces the displayed song title. It cannot hide text in a recording.

## With gameplay footage

Use the same play. If you need to capture a replay, open the matched map in the client, select **Watch replay** and record only the game window. Keep a constant playback speed through each segment. Leave at least three seconds of real play before each selected press and half a second after it, scaled for playback speed. Split recordings at seeks, pauses or speed changes.

The renderer needs the map time at the first displayed frame and the rate at which map time advances. For two matching anchors, use map times `M1` and `M2` in milliseconds and video times `S1` and `S2` in seconds.

```text
speed        = (M2 - M1) / (1000 * (S2 - S1))
map_start_ms = M1 - 1000 * S1 * speed
```

Verify against several widely separated movements. The client's timer may start at the first object. Include rate mods and any playback slowdown in `--speed`. Keep the same timing model across a continuous recording.

### Check registration

```sh
python scripts/replay_video.py --analysis work/run --press-ms 112838 \
  --video capture.mkv --map-start-ms 107091 --speed 0.42 \
  --check work/alignment.jpg
```

Inspect the six frames. The teal ring marks the expected cursor position at each video timestamp, interpolated for this check only. A gold ring highlights the selected target near the press. Compare both with the footage, especially through fast jumps. If they disagree, check timing, field placement, mods, crops and stacking. If you cannot resolve the mismatch, use the diagram.

For a custom layout, supply `--playfield X Y WIDTH HEIGHT` in source pixels. These bounds describe the 512 × 384 osu! coordinate area. For a standard 1920 × 1080 recording, the default rectangle is `384 126 1152 864`. If you select several jumps the script numbers the check sheets.

### Render

```sh
python scripts/replay_video.py --analysis work/run --press-ms 112838 \
  --video capture.mkv --map-start-ms 107091 --speed 0.42 \
  --out outputs/review.mp4
```

Each 11.2-second episode plays at normal speed, repeats the approach at one-eighth speed and zooms in on the replay coordinates for a freeze frame. Output is silent H.264 at 1920 × 1080 and 60 fps. Choose a fresh filename. Inspect the beginning, the press and the freeze before sharing.

## Reading the panels

- **Teal** marks the recorded position before the press. **Yellow** marks the position at the press. The line joins recorded samples for clarity. Neither marker represents an independent measurement of the player's hand.
- The distance is a percentage of the target radius. At 0% the cursor is centered. At 100% it is on the rim. The chart shows map milliseconds, including when a rate mod changes real elapsed time.
- The lower left shows the share of off-grid steps across the analyzed replay when the mouse grid check passes. Otherwise it shows the 10th, 50th and 90th percentiles of distance at the press across eligible jumps. An em dash means no measurement.
- The freeze uses the nearest available video frame. Its signed offset from the press describes frame selection under the supplied timing model. It cannot measure synchronization accuracy. A discrepancy in one jump is insufficient to establish aim assist.
