# Hydrogen public-footage pilot

Reelly’s existing Sight and paid-provider behavior is unchanged. An explicit
`reelly hydrogen` review returns up to four edit candidates from a short span
of already-public gameplay, favoring a readable setup and payoff. This command
never publishes, downloads a video, performs web search, or falls back to a
different backend. The model can misidentify characters or game mechanics:
verify its suggestions against the original footage before using them in copy.

## One-time worker setup

1. Use a dedicated [Google AI Studio](https://aistudio.google.com/api-keys)
   project with **no linked Cloud Billing account** and confirm that project has
   Hydrogen free-tier capacity. Create a key restricted to Gemini. Do not reuse
   keys from billed projects or enable billing on this project.
2. Store the key in the worker's secret store and provide it as
   `REELLY_HYDROGEN_FREE_API_KEY` only when running the worker. After verifying
   that key belongs to the unbilled project, set
   `REELLY_HYDROGEN_BILLING_DISABLED=1` for the worker. That flag records the
   operator's check; Reelly cannot itself query Cloud Billing with an inference
   key. It never reads a general Gemini key on this path. Do not print the key,
   put it in shell history, or commit it.
3. Use a Google GenAI SDK with the Interactions API and structured outputs
   (tested with `google-genai` 2.33). The dedicated command does not need
   `--allow-paid`. No new Hydrogen request can run under `--local-only`.

Use only previously public material you are authorized to process with unpaid
Google services. Unlisted, private, unreleased and confidential media are out
of scope. A YouTube URL alone does not prove its privacy status: the operator
must check it before passing `--confirm-public`.
[Video guide](https://aistudio.google.com/docs/video-understanding) ·
[API pricing and quotas](https://aistudio.google.com/docs/rate-limits) ·
[Unpaid data terms](https://aistudio.google.com/docs/terms#data-use-unpaid).
The request disables server-side conversation storage, but that does not
override Google’s separate data-use terms.

## Run a review

For the public Curses Cleared benchmark, review the 26-second window at 38
seconds into the published clip:

```sh
reelly hydrogen 'https://www.youtube.com/watch?v=s1KUeBbf9SU' \
  --start 38 --duration 26 --fps 1 --confirm-public \
  --out scan.curses-finish.hydrogen-fps1.v1.json
```

Only public YouTube URLs are sent. Local and private MP4 uploads are not
implemented. The highlight command analyzes at most 120 seconds, at 0.5–4 FPS
and no more than 240 estimated video frames per call. For full-clip scores and
social analytics, use the separate [benchmark command](SOCIAL_BENCHMARK.md).

## Reuse and store the report

The report is compatible with Reelly’s visual-review sequence reader.
`start_s`, `end_s` and `peak_s` are local to the submitted window; use
`source_start_s`, `source_end_s` and `source_peak_s` when consulting the full
YouTube source. Use a separate output path for each window and recipe;
archive that artifact and its source reference beside existing review records.
A matching verified result is reused, even offline. Cache identity includes the
model, source, duration, start, FPS and prompt/schema. YouTube uses its video ID, which does not detect edits made under the
same ID. If a published video was edited, choose a fresh output name or pass
`--force` to refresh a matching report. Other providers’ reports are not
overwritten, even with `--force`.

On a quota error, the command fails without switching provider or writing a
successful report. A submitted segment is not a guarantee that every frame or
event was recognized.
