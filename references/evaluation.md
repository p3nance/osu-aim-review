# Scoring a blind review

Use [evaluate.py](../scripts/evaluate.py) **after** freezing the calls. It runs locally with the Python standard library. It compares two JSON files and prints a report to stdout. It cannot verify that the reviewer was blind or that the labels are reliable.

## Before the reveal

1. Have a curator assign one neutral ID to each attempt. Keep a roster that includes every planned attempt. Give the reviewer only the allowed evidence under these IDs. A fresh conversation alone does not remove identifying metadata.
2. Define what `on` means. A setting enabled for a play and an event actually observed in that play answer different questions. Verify the exact attempt independently. Use `unknown` for missing or conflicting evidence.
3. If testing timing, freeze the common clock, review interval, event definition, rounding rule and tolerance before reading the reference. Use one anchor per episode, such as its onset. Choose the tolerance from independent timing uncertainty. Never shift clocks to improve the match count.
4. Save the original calls and marks, including mistakes and abstentions. Keep the dated copy separate from the reveal. Keep participant files, linkage keys and reports private.

## Small synthetic example

Save this as `predictions.json`.

```json
[
  {"id":"A", "prediction":"on", "marks_ms":[100, 102, 452]},
  {"id":"B", "prediction":"on"},
  {"id":"C", "prediction":"uncertain"},
  {"id":"D", "prediction":"off"}
]
```

Save the curator's roster as `labels.json`.

```json
[
  {"id":"A", "label":"on", "start_ms":0, "end_ms":1000, "events":[
    {"time_ms":101, "sampled":true},
    {"time_ms":450, "sampled":false},
    {"time_ms":800, "sampled":true}
  ]},
  {"id":"B", "label":"off"},
  {"id":"C", "label":"on"},
  {"id":"D", "label":"unknown"},
  {"id":"E", "label":"off"}
]
```

Run from the skill directory. The 5 ms tolerance here is illustrative.

```sh
python scripts/evaluate.py --predictions predictions.json --labels labels.json --tolerance-ms 5
```

Two of four verified plays received a decision (`coverage` 0.5). A was a true positive and B a false positive. C was uncertain, D had no verified label and E had no prediction. Only A had timing data. Two of three events matched, including one of the two sampled events. The first pair was ambiguous because both 100 and 102 ms fit. The 102 ms mark remained extra.

## Reading the report

- **Attempts.** Each JSON array contains unique, case-sensitive IDs of 1–48 ASCII letters, digits, underscores or hyphens. Every prediction requires a roster entry. Predictions are `on`, `off`, `uncertain` or `missing`. An absent prediction row counts as missing. Labels are `on`, `off` or `unknown`. Extra fields and duplicate keys are rejected.
- **Coverage.** The numerator is `tp + tn + fp + fn`. The denominator includes every verified attempt, including `verified_uncertain` and `verified_missing`. With no verified labels the ratio is `null`. Overall `uncertain` and `missing` counts may overlap `unknown`. A false positive is an on call against off. A false negative is an off call against on.
- **Optional timing.** Omit all timing fields and the tolerance for attempt-only scoring. Per timed attempt, supply both `marks_ms` and the three roster fields `start_ms`, `end_ms`, `events`. Empty arrays mean reviewed with zero marks or verified with zero events. Omit timing on both sides when the review or reference is unavailable. One-sided timing is rejected. A missing attempt call can still have a separate timing review via an explicit `missing` row.
- **Time base.** Use integer milliseconds in the same clock, including the start and excluding the end. Include only events with independently established sample coverage. Set `sampled` to true when an actual replay sample occurred during the episode and false when the episode fell between samples. Interpolated frames do not count. If coverage is unknown, leave that attempt out of timing and document why.
- **Matching.** Within each ID, pair the earliest compatible mark and event, using the inclusive, non-negative tolerance. Each point is used once. Ties preserve file order. This maximizes the count without minimizing time error. A pair is ambiguous if either point had several eligible partners before matching. Inspect `trials[].timing.pairs` when alternative pairings could change the sampled breakdown.
- **Denominators.** Compare `matched` with `events` and `matched_sampled` with `sampled_events`. Both use the same assignment. Report `matched_between_samples`, `extra_marks` and `ambiguous_matches` alongside them. A zero denominator means no comparison is available. A coincident timestamp can occur by chance, even between samples. An extra mark is not an attempt-level false positive. These counts alone cannot establish intent or identify assistance.
