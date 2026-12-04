# Patolli content evaluation: discover → predict → publish → learn

## 1. Reference research (outside Patolli)
Pull public post links, native dates and visible counts where available. Record
platform, author, title, format, duration, age, observation time, counter
definition, source, and any known campaign/distribution event. Start with 3–5
peers: a close creative peer, a close genre peer, and a larger publisher.
For each peer, inspect ordinary posts as well as apparent breakouts from the
same format and period on the same account. An outlier needs comparable posts,
not a large absolute number. Start with at least three controls per candidate;
compare close age windows or label as a qualitative lead. Never infer retention,
organic distribution, or wishlists from public views.

Watch on the native page (no scraping or unauthorized audiovisual downloads).
Use an authorized file supplied by the owner when local review is necessary,
and only a provider approved for that material. In particular, see [YouTube API
Developer Policies](https://developers.google.com/youtube/terms/developer-policies)
before connecting or storing API data for derived comparisons. This workflow
does not ingest or rank across creators via that API.

For each reference, save timestamp evidence and these fields:
- What promise arrives in the first 1–2 seconds? Record the first-frame device.
- When can the viewer tell what the player is doing? Note crop, text and cues.
- What beat resets attention? Note timing/edits, not vague energy.
- What payoff is earned, what leads into it, and where's the CTA?
- Which part transfers to Toxtli/Curses without copying their art or footage?
- What other plausible explanation exists (launch slot, paid push, audience,
  external traffic)? What does an ordinary control do differently?

Turn an observed pattern into one testable editing rule with a control.
Example **hypothesis**, not a competitive result: open on a readable board
shatter before the caption for Curses. Keep the caption and CTA steady.
Compare the result against a matched cut. No claims about the cause of a past
view spike from a public chart.

## 2. Freeze a prediction before each public post
Use one card per exact export, channel/format and evaluation window. Keep the
card and exports under `benchmarks-private/` or another private store.

Internal creative score (0–100) is weighted: hook 30, phone readability 25,
payoff 20, audio/captions 15, CTA 10. Rate each 0 missing, 1 weak, 2 clear only
with effort, 3 clearly works, 4 immediately clear and strongly supported by
specific evidence. Keep WeMM's independent local score beside the human score.
Do not send unpublished videos to Hydrogen; a post-release public URL review is
retrospective and can never count as a pre-release forecast.

**Score is not probability.** Separately forecast a chance (0–1) of beating the
median of the last 10 distinct eligible Patolli clips in the matching channel,
format/duration band, organic distribution, source/definition, and age window.
Freeze the baseline observations too. Insufficient history means cold start:
record a real creative score and hypothesis, but don't grade a made-up target.
Save alternate edits separately; a post with a different export never inherits
the forecast. Do not retrospectively tweak a forecast or its hypothesis.

Example plan (fictitious IDs and values):
```json
{
  "clip_id": "curses-c17-v2",
  "platform": "youtube",
  "account": "patollistudio",
  "format": "Shorts 10-20s",
  "metric_source": "YouTube Studio average percentage viewed, organic only",
  "metric": "avg_percent_viewed",
  "age_hours": 72,
  "dimensions": {"hook": 3, "readability": 4, "payoff": 3, "audio_captions": 3, "cta": 2},
  "chance_to_beat_baseline": 0.65,
  "hypothesis": "Seeing the shatter before reading the caption keeps viewers watching",
  "context": {"game":"Curses Cleared","campaign":"demo","hypothesis_id":"shatter-first-v1","caption_version":"1"}
}
```

```sh
reelly content-forecast lock plan.json final-cut.mp4 sealed.json --own-history history.json
```

It hashes the export, rubric record and local lock time and refuses an overwrite.
Keep the original as a timestamped private receipt outside the workstation as
well. Local hashes catch ordinary changes; they are not an independent
timestamp or a defense against malicious rewriting. Record model version,
settings, timestamped evidence and human reviewer in the private review notes.

## 3. Capture performance at 24h, 72h, and 7d
Default decision KPI: native retention at **72 hours**. Record 24h early signal
and 7d durability, reach, shares and tracked Steam visits/wishlists separately.
Do not mix platform counts or denominator definitions. YouTube public play
starts are not engaged views; YouTube Studio's retention measures have distinct
denominators. See [YouTube Analytics definitions](https://support.google.com/youtube/answer/12220281).
Track account/format, exact URL, actual UTC publication time, distribution if
known, metric source and UTC observation time. Save actual ages. Do not replace
missing with zero, or unknown distribution with organic.

A baseline/outcome row includes the six plan grouping fields above plus
`scope: "owned"`, `distribution: "organic"` only when verified,
`asset_sha256`, `post_url`, `published_at`, `observed_at`, and
`value`. Use percent points for average percentage viewed, seconds for
average watch, and a 0–1 fraction for completion rate. Replicated posts of the
same cut on the same channel are not independent. Both the comparison history
and new posts use the first eligible publication and its snapshot nearest the
target. Keep the latest ten distinct cuts after deduplication. Keep paid/unknown rows in an
unranked ops receipt. The caller can obtain metrics from authorized exports;
this command never contacts a platform.

```sh
reelly content-forecast grade outcomes.json calibration-report.json sealed*.json
```

## 4. Weekly creative decision
Read predictions vs outcomes, Brier error (lower; a constant 50% is 0.25),
forecast buckets, and score versus actual lift within each cohort. Below 30,
treat calibration as exploratory, not a promotion gate; do not force a
correlation from tied scores. In the postmortem separate **observed** events,
**likely explanation**, and **next test**, including misses/high scores that
flopped. Check distribution and launch context first; one win doesn't establish
causation. Change one creative variable at a time, spread paired tests across
comparable slots where possible, and evaluate any revised rubric on a later
holdout cohort before replacing it. Keep clicks and attributed wishlists as
business outcomes, not a substitute for diagnosing creative retention.
