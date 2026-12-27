# A multi-play handcam review

Render one clip per play with [handcam_video.py](motion.md). Use 1080p60 and set `--index` and `--total` to match the final order. Use `--title` for public labels. The assembler copies each clip's video stream, so it cannot remove names in the footage or change text already on screen.

Create a local `playlist.json` with an ordered array. Paths are relative to the manifest file.

```json
[
  {
    "clip": "first/review.mp4",
    "analysis": "first/analysis",
    "title": "Play 01",
    "prediction": "uncertain"
  },
  {
    "clip": "second/review.mp4",
    "analysis": "second/analysis",
    "title": "Play 02",
    "prediction": "off"
  }
]
```

Each `analysis` directory must contain the matching `summary.json`. Check that each clip and analysis belong together. Only `clip` and `analysis` are required. The default title is the play number. Optional predictions are `on`, `off` or `uncertain`. Omit the prediction if none was made.

For a blind review, freeze the predictions before the reveal. Follow [blind evaluation](evaluation.md) to score a separate roster by neutral ID. Keep the original manifest. To include an authorized reveal, add a short `result` string to each verified play in a copy, such as `"result": "AA enabled"`. The assembler displays the supplied text verbatim. A missing result stays unknown. Do not infer settings from motion.

```sh
python scripts/series_video.py --manifest playlist.json --out outputs/series.mp4
```

Add `--audio` to retain existing clip audio. Title cards and silent clips stay silent. The exported MP4 opens with a crop of the first handcam, explains the overlay, plays each clip in order and summarizes up to seven plays per page. Verified settings, when supplied, appear only after the prediction pages. Review the title crop, labels, transitions and final pages before sharing.
