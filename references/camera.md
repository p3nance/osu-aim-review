# Tracking the handcam

Use a local handcam and, if available, a recording of the same play with shared audio. The tracker searches the image independently of the replay. Check the resulting timing and marker positions before comparing movement.

## Place the template

1. Inspect the start, middle and end of the clip. Use the displayed image after rotation. Split the recording wherever there is a cut, pause, zoom, clock reset or change of camera angle.
2. Pick a sharp frame. For `--template SEC X Y W H`, give the time in seconds from the start of the camera file, then the left edge, top edge, width and height in full-frame pixels. Centre the patch on the mouse wheel. Include the edges of the housing for contrast and keep moving fingers outside it. For a tablet, track a visible pen tip. A wrist or obscured tip cannot locate the contact point reliably.
3. Set `--roi X Y W H` to cover the marker's entire path, leaving room for the full template and some margin at each edge. Both rectangles must fit the displayed frame. The tracker lowers confidence when a match touches a search boundary.

## Align the recordings

Set `SKILL` to the installed directory, `JOB` to the working directory and `CAM` and `GAME` to the respective files. Replace all example coordinates and times. Start with a short interval.

```sh
python "$SKILL/scripts/camera.py" "$CAM" --output "$JOB/tracks.csv" \
  --template 12.4 907 430 82 100 --roi 550 100 800 750 \
  --reference "$GAME" --ref-zero-ms -2000 --rate 1 --start 10 --end 45
```

`--start` and `--end` limit video tracking without resetting timestamps. Audio alignment uses both complete files. The first audio stream in each file must contain the same audio played at the same speed. Use several distinctive cursor movements or pauses to verify that the recordings belong to the same attempt. Two plays of the same song can align by sound.

`--ref-zero-ms` is the map time at the start of the **reference file**. If map zero occurs two seconds into the reference, use `-2000` at 1× or `-3000` at 1.5×. If the reference begins 12 seconds into the map, use `12000`. The game progress bar can start at the first object. Verify the offset against the replay.

`--rate` is map seconds per reference second. Use `1.5` for standard Double Time if both recordings play at that rate. An original song at a different speed is unsuitable for this alignment.

### Without shared audio

Use independent visual events with known map times. Each anchor is a camera timestamp in seconds followed by map time in milliseconds. This example maps 12.4 camera seconds to 10,400 map ms.

```sh
python "$SKILL/scripts/camera.py" "$CAM" --output "$JOB/manual.csv" \
  --template 12.4 907 430 82 100 --roi 550 100 800 750 \
  --anchor 12.4 10400 --anchor 47.4 45400 --start 10 --end 45
```

With at least two anchors, the script fits a single straight line. With one, it takes the slope from `--rate` and cannot measure drift. Check the fit against other events. If there is no reliable alignment, use the [replay-only review](replay-video.md).

### Try the tracker on the demo

If you generated the synthetic example with `tests/make_demo.py`, set `DEMO` to its output directory. The example has no audio, and its two clocks start together.

```sh
python "$SKILL/scripts/camera.py" "$DEMO/camera.mp4" --output "$DEMO/tracks.csv" \
  --template 0 433 262 71 97 --roi 290 145 350 345 \
  --anchor 0 0 --anchor 14 14000
```

Compare the resulting X and Y columns with `synthetic-tracks.csv`. The latter contains the exact wheel positions used to draw the demo. For a motion check use `tracks.csv` and a fresh output directory.

## Check the output

The script writes a CSV and a JSON sidecar to fresh paths. For `tracks.csv`, open `tracks.json`.

- **Clock.** `camera_s` comes from video presentation timestamps relative to the file start. `map_ms` is the corresponding map time. Audio alignment estimates a coarse offset, then interpolates smoothed delays from non-overlapping windows. Every fifth matching window is withheld from that local fit. `sync.held_out_abs_ms_p50_p90` reports median and 90th-percentile absolute errors between audio tracks. Check `held_out_count` and `max_anchor_gap_s` too. Positions more than two seconds from the nearest fitted audio anchor receive zero confidence.
- **Marker.** X and Y are full-frame pixels. Confidence compares the template score with competing peaks. Use 0.65 as the default cutoff. Inspect the marker on fast and slow movements, reversals, edges of the search region and each selected example. Exclude blur, occlusion, grip changes, camera shake and lifts. A rotating mouse moves its wheel and sensor differently.
- **Repeats.** Check `accepted_unique`, `valid_fraction_of_unique` and `median_unique_interval_ms`. A 60 fps file can contain only 25 distinct images per second. Rows marked `duplicate=1` preserve timing but do not count as new motion samples. The default `--dup 0.55` compares mean absolute luma differences over a subsampled search region. Verify it against adjacent frames. Use `--dup 0` to disable duplicate detection.

Audio timing does not measure the delay of the camera image. [Motion calibration](motion.md) estimates one time correction on an initial segment and evaluates it on separate frames. Use `--adjust-ms` only for a known additive shift in map milliseconds. Avoid applying the same correction twice. After changing the template, recheck the entire interval.
