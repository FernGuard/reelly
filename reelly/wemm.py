"""Explicit, offline WeMM experiment; not a Reelly pipeline provider."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time

from . import config

MODEL = "tencent/WeMM-Video-2B"
PROMPT = (
    "Review this gameplay clip for a short social video. Judge the opening hook, "
    "visual readability and payoff together on a 0–10 integer scale. Return ONLY "
    'compact JSON: {"score":7,"evidence":[{"start":1.0,"end":2.0,'
    '"modality":"video","note":"brief concrete observation"}]}. Give one or two '
    "short concrete observations near the reported offsets. Modality must be "
    "video, audio or both. Report seconds relative to the clip start, not frames. "
    "If timing is uncertain, give an approximate range. Do not invent evidence."
)


def add_parser(sub):
    p = sub.add_parser("wemm", help="experimental local video+audio review (opt-in)")
    p.add_argument("video", type=Path, help="local MP4 with an original audio stream")
    p.add_argument("--runtime-python", default=sys.executable,
                   help="Python executable in the separately installed Tencent environment")
    backend = p.add_mutually_exclusive_group()
    backend.add_argument("--runner", type=Path, help="trusted local wemm-native executable")
    backend.add_argument("--runtime-root", type=Path,
                   help="path to a trusted local Tencent/WeMM-Video checkout")
    p.add_argument("--model", help="local GGUF bundle for --runner; cached BF16 Hub ID or folder otherwise")
    p.add_argument("--threads", type=int, default=4, help="native CPU threads")
    p.add_argument("--context", type=int, default=8192, help="native context tokens")
    p.add_argument("--gpu-layers", type=int, default=0, help="native GPU layers (default CPU only)")
    p.add_argument("--revision", help="pinned 40-character SHA for a cached Hub ID; optional provenance label for native")
    p.add_argument("--fps", type=float, default=2.0)
    p.add_argument("--max-frames", type=int, default=128)
    p.add_argument("--total-pixels", type=int, default=25165824)
    p.add_argument("--timeout", type=float, default=300, help="inference timeout, seconds")
    p.add_argument("--preview", action="store_true",
                   help="validate/probe and show sampling settings without starting WeMM")


def _finite(x):
    return type(x) in (int, float) and math.isfinite(x)


def _media_env():
    # The benchmark may run local and cloud reviewers in one parent process.
    # Pass only runtime configuration; never hand cloud keys to child tools.
    allowed = {
        "PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "WINDIR", "TEMP", "TMP",
        "TMPDIR", "LANG", "LC_ALL", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH",
        "CUDA_VISIBLE_DEVICES", "HF_HOME", "HF_HUB_CACHE", "TRANSFORMERS_CACHE",
        "XDG_CACHE_HOME", "OMP_NUM_THREADS",
    }
    return {k: v for k, v in os.environ.items() if k.upper() in allowed}


def _probe(path):
    try:
        result = subprocess.run(
            [config.FFPROBE, "-v", "error", "-show_format", "-show_streams",
             "-of", "json", str(path)],
            check=True, capture_output=True, encoding="utf-8", timeout=20, env=_media_env(),
        )
        data = json.loads(result.stdout)
        duration = float(data["format"]["duration"])
        streams = {
            s.get("codec_type") for s in data["streams"]
            if not s.get("disposition", {}).get("attached_pic")
        }
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        raise ValueError("ffprobe could not read this MP4 with video and audio") from exc
    if not _finite(duration) or duration <= 0 or not {"audio", "video"} <= streams:
        raise ValueError("MP4 must have a positive duration and both video and audio streams")
    return duration


def _validated_response(stdout, duration):
    raw = stdout.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", raw, re.DOTALL)
    if fenced:
        raw = fenced.group(1)
    try:
        result = json.loads(raw)
    except ValueError as exc:
        raise ValueError("WeMM did not return valid review JSON; no score accepted") from exc
    if not isinstance(result, dict) or set(result) != {"score", "evidence"}:
        raise ValueError("WeMM response must contain only score and evidence")
    score, evidence = result["score"], result["evidence"]
    if type(score) is not int or not 0 <= score <= 10:
        raise ValueError("WeMM score must be an integer from 0 through 10")
    if not isinstance(evidence, list) or not 1 <= len(evidence) <= 2:
        raise ValueError("WeMM must supply one or two evidence ranges")
    for item in evidence:
        if not isinstance(item, dict) or set(item) != {"start", "end", "modality", "note"}:
            raise ValueError("WeMM returned an invalid evidence record")
        start, end = item["start"], item["end"]
        if not (_finite(start) and _finite(end) and 0 <= start < end <= duration):
            raise ValueError("WeMM returned evidence outside the clip or an invalid range")
        if item["modality"] not in ("video", "audio", "both"):
            raise ValueError("WeMM returned an unsupported evidence modality")
        if not isinstance(item["note"], str) or not 1 <= len(item["note"].strip()) <= 200:
            raise ValueError("WeMM returned an empty or oversized evidence note")
    return result


def _run(command, root, timeout):
    # Honor offline modes even when a caller's environment set these to 0.
    env = dict(_media_env(), HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
               HF_HUB_DISABLE_TELEMETRY="1", HF_HUB_DISABLE_IMPLICIT_TOKEN="1")
    try:
        with subprocess.Popen(
            command, cwd=root, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8",
            errors="replace", start_new_session=os.name == "posix",
        ) as child:
            try:
                stdout, _ = child.communicate(timeout=timeout)
            except (subprocess.TimeoutExpired, KeyboardInterrupt):
                if os.name == "posix":
                    # The native runner launches FFmpeg/FFprobe helpers.
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                else:
                    child.kill()
                child.wait()
                raise
            if child.returncode:
                raise ValueError(
                    f"WeMM runtime exited {child.returncode}; check the trusted Tencent "
                    "environment, pinned local weights, context, and device memory"
                )
            return stdout
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"WeMM exceeded {timeout:g}s; no score accepted") from exc
    except OSError as exc:
        raise ValueError("Could not start the local Tencent runtime") from exc


def _native(args, source, sampling):
    runner = args.runner.resolve()
    if not runner.is_file() or not os.access(runner, os.X_OK):
        raise ValueError("--runner must be the executable local wemm-native binary")
    if not args.model or not Path(args.model).is_dir():
        raise ValueError("--runner requires --model pointing to a local GGUF bundle directory")
    if not 1 <= args.threads <= 128 or not 512 <= args.context <= 73728 or not 0 <= args.gpu_layers <= 999:
        raise ValueError("native threads must be 1–128, context 512–73728, and GPU layers 0–999")
    if args.revision and not re.fullmatch(r"[a-fA-F0-9]{40}", args.revision):
        raise ValueError("native --revision must be a 40-character checkpoint SHA if supplied")
    model = Path(args.model).resolve()
    if not all((model / filename).is_file() for filename in ("language.gguf", "mmproj.gguf", "audio.gguf")):
        raise ValueError("GGUF bundle must contain language.gguf, mmproj.gguf and audio.gguf")

    try:
        with tempfile.TemporaryDirectory(prefix="reelly-wemm-") as temp:
            target = Path(temp) / "result.json"
            cmd = [
                str(runner), "--model", str(model / "language.gguf"),
                "--mmproj", str(model / "mmproj.gguf"), "--audio-proj", str(model / "audio.gguf"),
                "--audio-compute", "bf16", "--prompt", PROMPT, "--output", str(target),
                "--video-audio", str(source), "--gpu-layers", str(args.gpu_layers),
                "--context", str(args.context), "--batch", "512", "--threads", str(args.threads),
                "--max-new-tokens", "128", *sampling,
            ]
            _run(cmd, temp, args.timeout)
            data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("WeMM did not create a readable native result") from exc
    if not isinstance(data, dict) or data.get("status") != "completed":
        raise ValueError("WeMM did not complete native inference")
    audio, videos, completion = data.get("audio_info"), data.get("video_info"), data.get("text")
    if (
        data.get("has_audio") is not True or data.get("input_protocol") != "hf_complete_audio_video_v1"
        or not isinstance(audio, list) or len(audio) != 1
        or not isinstance(audio[0], dict) or type(audio[0].get("decoded_samples")) is not int
        or audio[0]["decoded_samples"] <= 0 or not isinstance(videos, list) or len(videos) != 1
    ):
        raise ValueError("WeMM native result has no audio/video decode evidence")
    if not isinstance(videos[0], dict) or not isinstance(completion, str):
        raise ValueError("WeMM native result has no valid completion metadata")
    frames = videos[0].get("sampled_frames")
    if type(frames) is not int or not 0 < frames <= args.max_frames:
        raise ValueError("WeMM native result did not report a valid decoded frame count")
    return model, completion, frames, audio[0]["decoded_samples"]


def review(args):
    source = args.video.resolve()
    if source.suffix.lower() != ".mp4" or not source.is_file():
        raise ValueError("provide an existing local MP4")
    if not _finite(args.fps) or not 0 < args.fps <= 2:
        raise ValueError("--fps must be greater than 0 and at most 2")
    if not 4 <= args.max_frames <= 128 or not 4096 <= args.total_pixels <= 25165824:
        raise ValueError("frame cap must be 4–128 and pixel budget 4096–25165824")
    if not _finite(args.timeout) or not 0 < args.timeout <= 3600:
        raise ValueError("--timeout must be greater than 0 and at most 3600 seconds")

    duration = _probe(source)
    requested_frames = math.ceil(duration * args.fps)
    report = {
        "schema_version": 1,
        "provider": "wemm-video",
        "input_mode": "video_audio",
        "source": str(source),
        "duration_seconds": duration,
        "sampling": {
            "requested_fps": args.fps,
            "max_frames": args.max_frames,
            "total_pixels": args.total_pixels,
            "requested_frames_estimate": requested_frames,
            "frame_cap_may_reduce_sampling": requested_frames > args.max_frames,
            "actual_frames_observed": None,
        },
        "evidence_accuracy": "model estimates; not verified or frame-accurate",
    }
    if args.preview:
        report["status"] = "preview"
        return report

    sampling = ["--fps", str(args.fps), "--max-frames", str(args.max_frames),
                "--total-pixels", str(args.total_pixels)]
    started = time.monotonic()
    if args.runner:
        model, completion, frames, audio_samples = _native(args, source, sampling)
        report.update(_validated_response(completion, duration))
        report.update(status="reviewed", backend="native", model=str(model),
                      declared_model_revision=args.revision)
        report["sampling"]["actual_frames_observed"] = frames
        report["audio_samples_decoded"] = audio_samples
        report["elapsed_seconds"] = round(time.monotonic() - started, 3)
        return report
    if not args.runtime_root:
        raise ValueError("select a local backend with --runner or --runtime-root")
    root = args.runtime_root.resolve()
    script = root / "examples" / "transformers_video.py"
    if not script.is_file():
        raise ValueError("--runtime-root must contain Tencent examples/transformers_video.py")
    args_model = args.model or MODEL
    if Path(args_model).is_dir():
        if args.revision:
            raise ValueError("use --revision for a Hub checkpoint, not a local model folder")
        model = str(Path(args_model).resolve())
    else:
        if not re.fullmatch(r"tencent/WeMM-Video-\d+B", args_model):
            raise ValueError("--model must be a Tencent BF16 WeMM Hub ID or trusted local model folder")
        if not re.fullmatch(r"[a-fA-F0-9]{40}", args.revision or ""):
            raise ValueError("a cached Hub model requires an exact 40-character --revision")
        model = args_model
    python = args.runtime_python
    if Path(python).is_file():
        # Do not resolve symlinks: a virtualenv's Python may link to system Python.
        python = os.path.abspath(python)
    command = [python, str(script), "--model", model, "--video", str(source),
               *sampling, "--prompt", PROMPT]
    if args.revision:
        command.extend(["--revision", args.revision])
    report.update(_validated_response(_run(command, root, args.timeout), duration))
    report.update(status="reviewed", backend="transformers", model=model, model_revision=args.revision,
                  elapsed_seconds=round(time.monotonic() - started, 3))
    return report


def cli(args):
    try:
        report = review(args)
    except ValueError as exc:
        print(f"reelly wemm: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0
