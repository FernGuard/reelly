# Did the better-scoring clips actually perform better?

Use **one benchmark**. It scores the same published edit with both reviewers,
then joins the frozen scores to actual post data. It does not average the
reviewers or silently swap one in for the other. The stand-alone `wemm` and
`hydrogen` review commands are still available for editing, but Hydrogen's
highlight scores are **not** comparable to whole-cut scores.

## 1. Score without social metrics

Use an already published cut. Keep this manifest and all footage, results and
audience analytics outside Git, for example under `benchmarks-private/`.
The fingerprint is for the **exact local final edit**, not its platform
transcode. Verify the public YouTube link actually uses that edit, not a cut
with a different crop, text, duration, or audio. Do not use private or unlisted
videos; only provide a URL that can be processed by Google's free service.

```json
[
  {
    "clip_id": "clip-a",
    "file": "exports/clip-a.mp4",
    "sha256": "<64 lowercase hex digits computed from the source MP4>",
    "youtube_url": "https://www.youtube.com/shorts/EXAMPLE1234",
    "cut_match_verified": true
  }
]
```

The file path is relative to the manifest. Omit both YouTube fields if there
is no verified corresponding public YouTube cut. See the [local WeMM setup](EXPERIMENT_WEMM.md)
and [unbilled Hydrogen setup](HYDROGEN.md). Add `--hydrogen public-url` only
after verifying the dedicated project's billing and model access. Without
that flag, no request is made to Google and Hydrogen is marked unavailable.
Use `--local-only` for runs where cloud use must be forbidden.

```sh
reelly social-benchmark score clips.json scores.json \
  --wemm-runner /path/to/wemm-native \
  --wemm-model /path/to/pinned-gguf-snapshot \
  --wemm-revision EXACT_40_CHAR_CHECKPOINT_REVISION \
  --hydrogen public-url
```

This runs the two reviews side by side in one output, sequentially per
cut. WeMM gets the local MP4 with audio, Hydrogen gets only the verified
public YouTube URL. Platform transcoding and different model sampling pipelines
are limitations, not evidence that outputs are byte-matched. Both get the
same 0–10 rubric: opening hook, readability, payoff, timestamped evidence.
Model failures and quota gaps stay missing. A completed clip checkpoints
atomically; an existing score file is not overwritten on a new run. To add
a manually obtained **blind** Hydrogen AI Studio scorecard, record clip ID,
SHA-256, YouTube URL, rubric SHA, model ID, duration, UTC scoring time,
source, `metrics_blind: true`, score and evidence; feed that array to
`report --hydrogen-scorecards ...`. Use the exact prompt in `reelly/wemm.py`.
Older highlight-finding reviews or scores generated with performance visible
are not valid scorecards.

## 2. Join actual performance

Use one row per exact public post and observed snapshot, e.g.
```json
[
  {
    "clip_id": "clip-a",
    "sha256": "<same exact-cut SHA-256>",
    "platform": "youtube",
    "account": "studio",
    "metric_source": "YouTube Studio organic views",
    "post_url": "https://www.youtube.com/shorts/EXAMPLE1234",
    "published_at": "2026-11-01T16:00:00Z",
    "observed_at": "2026-11-02T16:05:00Z",
    "distribution": "organic",
    "metrics": {"views": 1400, "avg_watch_seconds": 8.2}
  }
]
```

```sh
reelly social-benchmark report scores.json analytics.json yt-24h.json \
  --age-hours 24 --tolerance-hours 2 --metric avg_watch_seconds
```

Run at 24h, 72h, or 7d. Keep platforms, accounts and metric definitions
separate. Use a controlled duration band for watch seconds, or use
`completion_rate` (fraction 0–1) where available. Read views as distribution,
not as a substitute for retention or Steam conversion. Missing counts are not
zero. Unknown/paid distribution is not in the organic rank. Unequal-age
archive observations can be inspected, but don't participate in ranking.
Spearman rank agreement is shown for each model on the **same** paired cohort
with at least five independent cuts and nonconstant scores/outcomes; five
is an exploratory floor, not a reliability threshold. Check audience,
posting slot, position of the hook, duration, and traffic source before
attributing anything to the edit. Prefer a later, held-out cohort to check any
new rule before making it the default. Retain disagreements with timestamped
evidence, test a specific cut change, and log its next matched-age result.
