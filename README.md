# osu! Aim Review

A Codex skill for reviewing osu!standard replays, with or without a handcam. Compare cursor movement with a mouse or pen recording, render a slow-motion review and check blind predictions against independent labels. You can also run the Python scripts directly.

[Install](INSTALL.md) · [Try the demo](#try-the-demo) · [Pilot findings](#what-the-pilot-tests-showed) · [Next experiments](#where-to-take-this-next) · [Dataset discussion](https://github.com/p3nance/osu-aim-review/issues/1)

![An English review frame with the game on the left, a projected playfield over a synthetic mouse on the right and a pair of motion traces below.](docs/review.jpg)

*Parallax, a synthetic play. At 00:12.800 the two paths end 10.5 camera pixels apart. That gap is intentional. You can reproduce the comparison without downloading a map or recording a play.*

## What the two paths mean

Watch the wheel as the cursor reaches a circle. The yellow line follows the wheel in the video. The teal line starts at the same point and follows the displacement recorded in the replay. After 80 ms, the red segment connects their endpoints.

The field projected onto the hand can shift as the mouse drifts. The measurements use the original tracks, so sliding the overlay cannot improve the numbers. On a tablet, the field stays fixed.

A review runs at **1080p60** with a normal-speed lead-in, a quarter-speed repeat and a freeze frame. The percentages in the lower left count cursor steps that fall outside a pixel-grid tolerance. They depend on how the client handles input. A rotating mouse, a late camera frame or a change in grip can also separate the paths. None of these measurements alone establishes cheating.

## What the pilot tests showed

**Five milliseconds changed the answer to “which way?”** In three handcam recordings we matched 209 movements near presses to similar movements away from presses. The median gap difference was positive in all three plays. When we tested the alignment 5 ms earlier and 5 ms later, the apparent direction reversed in every play.

| Play | Matched pairs | Median paired gap difference | Toward target at −5 ms | At 0 ms | At +5 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| A | 84 | +0.43 | +2.21 | −0.66 | −3.23 |
| B | 33 | +0.57 | +5.99 | +2.52 | −1.66 |
| C | 92 | +1.36 | +5.78 | +2.60 | −0.16 |

All distances are in camera pixels over 80 ms. The gap difference is the median of press gap minus control gap at the original alignment. The last three columns describe direction. A positive value points toward the target. Camera scale varies between recordings.

Three other checks shaped this skill.

- **False alarms.** An earlier review flagged one of 48 scorable manual attempts by one player. Both false time marks landed in that play, during measured clock slowdowns. The timing overlap does not establish a cause. Of 54 planned attempts, five lacked exports and one ended before the first object.
- **Missing samples.** In one blind pair, 10 of 11 time marks matched a fixed list of 14 reference episodes in the assisted play. The four remaining episodes fell entirely between replay samples. One mark was extra under the original definition. The manual play had no marks.
- **Missing labels.** The blind calls agreed with all ten local results in one small test. Eight had assistance enabled. All eight corresponding exports omitted the flag. An absent field means **unknown**. The test covered one player and one mouse.

These are anonymized observations from earlier experiments with different protocols. The raw sessions are private. They explain the checks below and cannot establish accuracy for new players or client versions.

## Try the demo

From the repository root, with the [environment active](INSTALL.md), run the following commands. Use an empty directory for the first command.

```sh
python tests/make_demo.py demo
python scripts/handcam_video.py --analysis demo/analysis --motion demo/motion \
  --camera demo/camera.mp4 --game demo/game.mp4 --game-zero-ms 0 \
  --press-ms 12800 --crop-width 720 --out demo/review.mp4
```

Open `demo/review.mp4`. The expected hold is at **00:12.800 on the map clock**. Check the corresponding row of `demo/motion/presses.csv`. The demo uses known wheel positions so you can test calibration and rendering separately from [optical tracking](references/camera.md#try-the-tracker-on-the-demo).

Open `demo/motion/motion.json` and find `timing_sensitivity`. The synthetic example keeps 19 matched pairs across all shifts. Check how the medians change even though the pairs and the camera transform stay fixed. The frame-by-frame grid measurements are in `demo/analysis/grid.csv`.

## Bring a play

| What you have | What you can check |
| --- | --- |
| A replay (`.osr`) | Recorded movement, timing and key transitions. |
| A replay and its exact `.osu` or `.osz` | Jumps, slider sections and cursor positions relative to circles. A diagram works without game footage. |
| A matching gameplay capture | The same moments inside the original play, with the recorded skin. |
| A handcam as well | An independent marker track, a drift-compensated overlay and matched movements away from presses. |

A useful first request in Codex is short.

> Use $osu-aim-review on the files in this folder. Track the wheel, show one typical jump and one larger gap, and give me an English video. Tell me how sensitive the result is to sync.

For a blind comparison, have a curator give the reviewer neutral IDs and only the allowed files. Start with `--blind`. Freeze predictions and time marks before the reveal. Check distinctive cursor movements as well as audio to distinguish attempts on the same song. Keep the reference labels separate until the reviewer has permission to see them.

After the reveal, run the [worked example](references/evaluation.md#small-synthetic-example) with two small JSON files. It needs only Python.

```sh
python scripts/evaluate.py --predictions predictions.json --labels labels.json --tolerance-ms 5
```

The example tolerance is illustrative. Choose it independently before scoring. Report wrong calls, coverage and extra time marks along with matches. A play can be labeled correctly even if every time mark is wrong.

## Where to take this next

1. **Reproduce the false alarm.** Start with verified manual plays. Repeat a map on the same setup across smooth sessions and sessions with frame drops. Compare the replay clock with independent timestamps when available. Count flagged attempts and extra marks per reviewed minute. Keep failed exports in the roster.
2. **Test where the grid works.** Group by client build, input mode and viewport. Compare early and late steps within the same jump, then check similar step lengths and straight sliders. Publish how many plays lack a usable baseline. Keep absolute pen input separate.
3. **Measure handcam uncertainty.** Film repeated manual jumps at different capture rates. Mark lifts, grip rotation, occlusion and repeated frames before looking at the replay. With consent, compare synchronized raw mouse deltas to the wheel track and replay. Report which conclusions survive a fixed clock shift on the same windows.
4. **Build a blind benchmark.** Pair documented on/off recordings from the same player, map and setup. Randomize order, hold back entire players and maps, and keep repeated takes together. Score attempt decisions and timed events separately. Compare any learned model with a simple baseline on the same untouched split. Publish false positives, misses, abstentions and uncertainty by player.

**Want to help?** Start in [issue #1](https://github.com/p3nance/osu-aim-review/issues/1) with a proposed control, a setup description or a synthetic test case. Keep recordings, replays, logs and download links out of the public thread. Agree on consent, access, retention and withdrawal before collecting anyone’s files. The [MIT license](LICENSE) covers the repository. Participants retain control of their recordings.

## Working notes

- [Replay analysis](references/analysis.md) covers exact map matching, input settings and the CSV columns.
- [Camera alignment](references/camera.md) covers shared audio, manual anchors and tracking confidence.
- [Motion and video](references/motion.md) explains calibration, comparison windows, the overlay and its controls.
- [Replay-only video](references/replay-video.md) explains the different marker legend and how to verify capture alignment.
- [Series](references/series.md) shows how to assemble multiple plays with chapters and an optional reveal.
- [Blind evaluation](references/evaluation.md) defines the independent roster, timing rules, coverage and one-to-one matching.

To check a change, run `python -m unittest discover -s tests -v` from the repository root. A useful pull request includes a small synthetic example where the previous measurement failed.

The scripts process files locally. They don’t log into osu!, fetch beatmaps or control gameplay. Capture pixels and recorded audio can still contain a name or voice. Check both before sharing an export.
