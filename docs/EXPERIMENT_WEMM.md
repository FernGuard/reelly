# Experimental local WeMM video review

This is an opt-in review of one local MP4 with an audio track. It does not
change `analyze`, `cut`, other providers, project files, or paid-call settings.
Nothing is installed or downloaded by Reelly. There is no hosted fallback.

## Preview and native test

Run from the Reelly checkout with FFmpeg and FFprobe on PATH:

```sh
python -m reelly wemm clip.mp4 --preview
```

The preview reports duration and requested sampling, not a model score. Build
the [official Tencent Linux native runner](https://github.com/Tencent/WeMM-Video/blob/main/native/README.md)
separately, then use its trusted binary with the three GGUF files from one
pinned official checkpoint. This low-resource starting point works as a
command template, not a hardware or latency guarantee:

```sh
python -m reelly wemm clip.mp4 \
  --runner /path/to/wemm-native --model /path/to/pinned-gguf-snapshot \
  --fps 1 --max-frames 16 --total-pixels 262144 --context 8192 --timeout 600
```

The native backend receives the original MP4 via `--video-audio`. The Reelly
JSON only accepts a finished result when the runtime also reports actual
sampled frames and decoded audio. CPU is the default; `--gpu-layers` is
separately opt-in. Native `--revision` is a report label, not a verification
of files in the caller-supplied model directory. See Tencent's documentation
for prerequisites and separately verify the download's provenance.

## Optional Transformers runtime

Alternatively install Tencent's [BF16 Transformers example](https://github.com/Tencent/WeMM-Video#load-from-hugging-face-with-transformers)
in its own environment, review and pin its custom model code, and pre-cache
the approved model separately. Tencent documents a Linux/CUDA setup. Pass
`--runtime-root /path/to/WeMM-Video --runtime-python /path/to/venv/bin/python
--model tencent/WeMM-Video-2B --revision EXACT_40_CHAR_COMMIT` instead of the
native options. A trusted local BF16 directory can be passed without a
revision. This route passes the original MP4 to Tencent's `video_audio`
example, which does not expose actual decoded frame or audio counters in
its CLI output. Hugging Face offline and telemetry flags are forced in the
child, but they are not an operating-system sandbox for third-party code.

## What the JSON proves

A valid result is a model score (0–10) and one or two timestamped evidence
ranges bounded by the clip, not an objective measurement or a transcript.
Timings are model estimates, never cuts to frame. The default is 2 fps, at
most 128 samples and Tencent's default pixel budget. The actual samples
depend on frame count, runtime, duration, pair alignment, and the cap; a
brief cut or cue can be missed. Native reserves temporary local evidence
files, which are removed when done. Timeout, decode errors, unsupported
content, or malformed responses produce a nonzero exit, not a fake score.

For an A/B trial, time two approved clips and verify every range against
the original, including a known audio cue. Keep results separate from
Hydrogen and do not promote WeMM unless the observations prove useful.
