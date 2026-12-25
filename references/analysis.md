# Reading a replay

Work in a separate directory per attempt. Set `SKILL` to the installed skill directory, `JOB` to the working directory and `OSR` to the replay. Run these commands in the Python environment used for the skill.

## Find the right difficulty

If the exact chart is available, skip the lookup. Set `MAP` to its `.osu` file or the `.osz` archive containing it. Otherwise, point `LIBRARY` at the local `Songs` directory, lazer `files` store or beatmap exports.

```sh
mkdir -p "$JOB"
python "$SKILL/scripts/find_map.py" "$OSR" "$LIBRARY" --save "$JOB/chart.osu"
MAP="$JOB/chart.osu"
```

The lookup checks the MD5 in the replay against the original chart bytes, including line endings. It only writes the matched chart. If nothing matches, use the replay-only command below. There is no target geometry to inspect until a matching chart is available.

## Choose one analysis

Use `--blind` from the first run of a blind test. It skips interpretation of scores, mods and replay extensions. Keep conditions hidden and record the comparison rules and predictions before inspecting score metadata or footage that reveals them. The numbers here are examples. Use the player's actual settings.

```sh
# Replay alone
python "$SKILL/scripts/analyze.py" "$OSR" --out "$JOB/basic" --blind

# Verified targets, with supported geometry and speed mods read from the replay
python "$SKILL/scripts/analyze.py" "$OSR" --map "$MAP" --out "$JOB/mapped"

# Relative mouse input
python "$SKILL/scripts/analyze.py" "$OSR" --map "$MAP" --out "$JOB/mouse" \
  --blind --mouse-grid --screen 1920 1080

# Absolute tablet input, width and height in millimetres
python "$SKILL/scripts/analyze.py" "$OSR" --map "$MAP" --out "$JOB/tablet" \
  --screen 2560 1440 --area 50 30
```

The output directory of the selected command becomes `--analysis` for later steps. Start with `summary.json` and its warnings.

- Blind mode assumes base geometry and 1× speed. Apply `--hr`, `--ez`, `--cs` (effective circle size) or `--rate` (map seconds per real second) only when known independently. At 1.5×, 150 ms of map time lasts 100 ms on camera.
- Normal mode handles HR, EZ, DT, NC, HT, DC and DA settings. Unsupported transforms can disable target measurements. Check orientation, scale and object positions in the game capture. Stacking near slider tails is approximate. Split checks at pauses and cuts.
- In normal mode, a saved Morasooma `AA` flag triggers an assisted-input warning. An export can omit that flag. Treat an absent label as unknown until independently confirmed. A replay records the client’s processed coordinates.

## What the files measure

**`replay.csv`** gives map time (`t_ms`), cursor coordinates in osu! units and the recorded key mask. The parser skips legacy lead-in placeholders and RNG data. It keeps duplicate timestamps and reports minor clock regressions. If there are clicks, `summary.json` includes `click_controls`. Compare moving steps ending up to 40 ms before a press with those at least 50 ms from any press. Slowing down near a click is common.

**`objects.csv`** lists circle centres, slider starts and spinner intervals. Use the map clock for displayed timestamps. Convert to recording time with the measured rate and offset.

**`jumps.csv`** starts from consecutive circles 110–190 map ms apart and at least 120 osu! units apart. The second circle must have exactly one rising action event within ±45 map ms and be the nearest object in time to that press. A matched press can miss. Report `counts.pairs`, `counts.matched` and `counts.eligible` separately.

| Field | Meaning |
| --- | --- |
| `eligible` | Use 1 for comparisons. Ambiguous timestamps, large gaps and sparse sampling can disqualify a jump. |
| `t_ms`, `pre_ms`, `after_ms` | Absolute press time, positive offset back to a recorded sample near 16 ms before it, and forward to the next sample 16–50 ms after it, if present. |
| `err_r`, `pre_r`, `after_r` | Distances to the circle centre in units of its radius. |
| `step_in` | The preceding timestamp was at least one radius away and the press landed within 0.1 radii. Sampling rate matters. |
| `turn_deg` | Angle between two 24 ms movements ending at the click. |
| `gain_r` | Distance from the target centre to the preceding line of motion minus the error at the click, in radii. Omitted for near-stationary approaches. |

The last two measures use interpolated positions 48 and 24 ms before the press. Curves, reversals and late samples can all give large values. Compare similar speeds, jump lengths and directions. `recommendations_ms` prioritises high gain, near-median click error and a precise click, keeping examples at least three seconds apart. Show a typical example alongside a striking one.

## Check the input model

### Mouse

Use the gameplay viewport resolution for `--screen`. A downscaled recording can have a different resolution. Check `mouse_grid.supported` first. The baseline needs at least 20 steps longer than 0.5 px in the interval from 1,200 to 350 ms before the first object. At least 95% must be within 0.01 px of an integer on both axes.

For each sample, multiply the change in position by viewport height divided by 480. An off-grid step differs from a whole pixel by more than 0.1 px on either axis. Count steps longer than 5 px with positive intervals up to 40 ms. Compare `off` with `n` for each window. A missing denominator means no eligible movement.

| Window | End of a step, in map time |
| --- | --- |
| `early` | 20–60 ms after the first circle |
| `late` | Final 40 ms before the second circle |
| `linear` | First pass of a simple straight slider, excluding the first 20 and last 16 ms, with at least three samples |

The grid uses the object clock independently of click matching. Interpolation, scaling, input filters and client versions can change these proportions. Compare runs on the same device and client. A percentage describes steps and says nothing by itself about the probability of assistance.

### Tablet

Use `--area` only with confirmed full-screen absolute mapping. For each axis, multiply the osu! distance by the screen height divided by 480, then by the active area in mm divided by the matching screen dimension in pixels. `dist_mm` estimates the offset under that mapping. Cropping, rotation, aspect correction and filters can change the physical distance.
