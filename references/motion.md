# Comparing a handcam with a replay

Use one [analysis](analysis.md) directory and one [camera track](camera.md) per play. The scripts below assume the skill environment is active. Replace the example paths, game clock and press time with measured values.

## Calibrate once

```sh
python "$SKILL/scripts/motion.py" --analysis "$JOB/mouse" \
  --tracks "$JOB/tracks.csv" --out "$JOB/motion"
```

Read `motion.json` before rendering. The first 35% of active samples set the calibration boundary. One lag within ±200 ms and one 2×2 matrix apply to the entire recording. Evaluation starts 250 ms beyond calibration. A separate stable passage works too. Set `--calibration START_S END_S` in camera seconds.

- A positive `--lag-ms` subtracts time from the map clock after scaling by the map rate. Use a known delay or limit the fit with `--search-ms`. Do not refit at individual presses.
- `--matrix A B C D` uses a known transform with the same camera, grip and device settings. The image displacement is `(dx*A + dy*C, dx*B + dy*D)`.
- Check warnings, tracked fraction, held-out error and motion cosine. A short, static or poorly matched track can leave no defensible comparison. Recheck timing, orientation, camera motion and the wheel template. If there is no reliable match, switch to [replay-only video](replay-video.md).
- In `motion.csv`, measure only intervals with both `valid=1` and `heldout=1`. A missing reading is different from a zero gap.

## Pick the moment

`suggested_ms` proposes a press near the 85th percentile of the gap and, if available, one near the median. Review both in context. For a custom selection use a `press_ms` from `presses.csv`. State why that segment was chosen. A large gap may reflect a grip shift, rotation, lift, occlusion or sync error.

The yellow path is the independently tracked wheel or pen. At each frame, start the teal path at the marker's position about 80 ms earlier, then add the replay's transformed displacement. The red line measures endpoint separation in camera pixels. Set `--window-ms` on the motion command to change the interval. The lower plot scales to fit the paths. Read the numbers for absolute lengths.

A positive `toward_target_px` means that the replay advanced farther along the direction toward the circle. Look for repetition across comparable movements. A 25 fps camera cannot resolve a 5 ms correction. Check the sensitivity of direction to plausible global lag errors.

## Render the overlay

```sh
python "$SKILL/scripts/handcam_video.py" --analysis "$JOB/mouse" \
  --motion "$JOB/motion" --camera "$CAM" --game "$GAME" \
  --game-zero-ms -2000 --out "$JOB/review.mp4"
```

At 1× the example assumes map zero is two seconds into the recording. Verify the [capture geometry and time model](replay-video.md) first. Override `--game-rate` for a known number of map seconds per real second. Use `--field X Y W H` for a custom 512 × 384 playfield in capture pixels. Omit the game arguments to use the labeled chart diagram, which only draws object heads.

The default 14-second episode uses a 7.5-second lead-in, up to half a second after the selected frame, a 0.7-second passage repeated at 0.25× and a 3.2-second hold. Less available footage shortens the live segment. The game plays at capture cadence. The registered image on the hand uses the nearest tracked exposure. It can differ by a frame from the left panel.

| Option | Use |
| --- | --- |
| `--press-ms 12800` | Pick a measured key time in map milliseconds. |
| `--seconds 5` | Change the normal-speed lead-in in camera seconds. |
| `--mode live` | Show only the normal-speed segment. Any covered end time can be used. |
| `--mode review` | Show measured paths, repeat and hold without projecting the field onto the hand. |
| `--marker pen` | Use the pen legend and disable drift correction. |
| `--fixed-field` | Keep field placement constant even with a mouse. |
| `--drift-px 5` | Change the threshold for sustained repositioning, in camera pixels. |
| `--crop-width 720` | Show a wider view of the hand. The default width is 588 source pixels. |
| `--opacity 0.68` | Adjust the projected capture independently of the traces. |
| `--audio` | Include the first game audio stream, quieter at normal tempo under the repeat. Check the recording for private speech. |
| `--index 2 --total 5` | Mark a play within a series. |
| `--title "Play 02"` | Replace the displayed chart title. Recorded pixels remain unchanged. |
| `--prediction uncertain` | Show a previously recorded call. The other choices are `on` and `off`. |
| `--note "Only 12 matched presses."` | Add a short, accurate English caption on the hold. |

The projected field follows persistent changes in robust one-second bins. Its position never enters the reported gap. Watch for mismatched orientation and hidden markers. The left chart shows whole-replay off-grid rates when the mouse baseline supports them. Otherwise it shows median camera gaps. The chart is descriptive in either mode.

## Report the controls

Start with `near_press` for eligible held-out movements. Each accepted exposure is within 0.69 median camera intervals of the key time and has exactly one associated rising action event. `ambiguous_presses_excluded` counts candidate presses rejected at this last check. Windows that span a lost marker, a long sample gap, a break or a spinner are excluded. Calibration rejects lag candidates that leave fewer than 25 or less than 80% of the original training windows.

Compare `paired_press` with `off_press_speed_matched`. Each control window, including a margin of 0.72 median frame intervals on both sides, must be free of presses at nominal alignment. Controls match projected speed within 15% or one camera pixel per nominal window, whichever is larger. Durations differ by up to 18 ms and directions by up to 60°. Each control is used once. Windows can overlap and controls can contain assistance too. Report the number of pairs and the median of `paired_difference`. That value can differ from the difference of the two medians.

## Does the direction survive a clock shift?

Inspect `motion.json` → `timing_sensitivity`. The script adds 0, ±5 ms and ±half a median camera interval to the replay lookup time, combining identical shifts. Each shift is in real milliseconds and is multiplied by `map_rate` before adding it to the aligned map time. A positive shift samples the replay later. All scenarios reuse the same camera exposures, target assignments, controls and transform.

- Report `nominal_pairs` and `common_pairs`. The second set requires support for both windows and a defined target direction at every shift. Find those rows using `common_to_all_shifts` in `presses.csv`. Compare scenarios to their own zero-shift row. Top-level `toward_target` includes unpaired presses.
- `paired_difference` measures the press gap minus its control gap. `toward_target` projects replay displacement minus marker displacement onto the direction from the replay start point of that window to the circle centre, in camera pixels. Direction can reverse while the distance stays large.
- Each `*_sign` summarizes the scenario medians. `touches_or_crosses_zero` leaves the sign unresolved. `unavailable` means there were no common pairs. A consistent sign only describes the tested alignments. Wider clock uncertainty, rotation and parallax can still dominate the result.
- This replaces the old per-window best-shift summaries. The CSV column `half_frame_min_px` is a local lower bound over the three half-frame checks, unavailable if a check lacks coverage. Never use it to retime the video or choose an alignment for each movement.

Decode the entire MP4 and inspect a fast movement and the freeze. Compare the gap on the hold to `error_px` in the selected row of `presses.csv`. The default hold also reports the difference between camera frame time and key time in map milliseconds.
