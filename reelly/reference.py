"""Conform an owned edit to a measured reference timeline, entirely locally."""
from dataclasses import dataclass
from fractions import Fraction
from html import escape
import json
import math
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import quote

from . import brandkit, config, media, scenes

SCHEMA = 1
SAMPLE_RATE = 48_000
CUT_SCORE = 0.30
MAX_CUT_GAP = 2
VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v"}


@dataclass(frozen=True)
class Shot:
    path: Path
    start: float
    frames: int
    has_audio: bool
    image: bool = False
    crop: str = ""
    sdr: str = ""


def _run(*args):
    return subprocess.run([config.FFMPEG, *args], check=True, capture_output=True, text=True)


def _input_args(path, image=False):
    if image and path.suffix.lower() == ".png":
        return ["-protocol_whitelist", "file", "-f", "image2", "-pattern_type", "none"]
    if not image and path.suffix.lower() in VIDEO_SUFFIXES:
        return ["-protocol_whitelist", "file", "-f", "mov", "-enable_drefs", "0"]
    raise ValueError("use a local MP4, MOV or M4V video, or a PNG for a final slate")


def _stream(path, *, image=False):
    if not path.is_file():
        raise ValueError(f"no local media file at {path}")
    result = subprocess.run(
        [config.FFPROBE, "-v", "error", *_input_args(path, image),
         "-show_streams", "-of", "json", "-i", str(path)],
        check=True, capture_output=True, text=True,
    )
    streams = json.loads(result.stdout).get("streams", [])
    pictures = [s for s in streams if s.get("codec_type") == "video"]
    if len(pictures) != 1 or pictures[0].get("disposition", {}).get("attached_pic"):
        raise ValueError(f"{path.name} needs exactly one picture stream and no attached artwork")
    video = pictures[0]
    if video.get("sample_aspect_ratio", "1:1") not in ("1:1", "0:1", "N/A"):
        raise ValueError(f"use square-pixel media for {path.name}")
    if any(float(d.get("rotation", 0)) % 360 for d in video.get("side_data_list", [])):
        raise ValueError(f"apply the display rotation before using {path.name}")
    audio = any(s.get("codec_type") == "audio" for s in streams)
    duration = video.get("duration")
    duration = float(duration) if duration not in (None, "N/A") else 0.0
    if not image and (not math.isfinite(duration) or duration <= 0):
        raise ValueError(f"{path.name} needs a positive picture duration; export a self-contained video")
    return video, audio, duration


def _fps(video):
    for field in ("r_frame_rate", "avg_frame_rate"):
        value = video.get(field)
        if value in (None, "0/0", "N/A"):
            continue
        rate = Fraction(value)
        if rate > 0:
            return min(config.OUTPUT_FPS_ALLOWED, key=lambda fps: abs(fps - rate))
    return config.output_fps()


def _audio_stats(path, target=None, *, duration=None):
    limit = f"atrim=end={duration}," if duration is not None else ""
    result = _run("-hide_banner", "-nostats", *_input_args(path), "-i", str(path),
                  "-map", "0:a:0",
                  "-af", limit + (f"{target}:print_format=json" if target else "loudnorm=print_format=json"),
                  "-f", "null", "-")
    return json.loads(re.findall(r"\{[^{}]+\}", result.stderr)[-1])


def _audio(path, *, duration=None):
    """Loudness statistics. Silence has no finite LUFS or true-peak value."""
    payload = _audio_stats(path, duration=duration)
    measures = {}
    for name, key in (("lufs", "input_i"), ("range_lu", "input_lra"), ("true_peak_db", "input_tp")):
        value = float(payload[key])
        measures[name] = value if math.isfinite(value) else None
    return measures


def _cut_candidates(path, fps, frames):
    result = []
    for cut in scenes.scene_cuts(str(path), precision=6, strict=True,
                               input_args=_input_args(path)):
        frame = round(cut["t"] * fps)
        if 0 < frame < frames:
            result.append({"frame": frame, "seconds": cut["t"], "score": cut["score"]})
    return result


def _hard_cuts(candidates):
    # Collapse neighboring detections around the same transition. Lower
    # scores remain visible in the profile for action and reveal inspection.
    best = []
    for cut in (c for c in candidates if c["score"] >= CUT_SCORE):
        if best and cut["frame"] - best[-1]["frame"] <= MAX_CUT_GAP:
            if cut["score"] > best[-1]["score"]:
                best[-1] = cut
        else:
            best.append(cut)
    return [cut["frame"] for cut in best]


def analyze(path, fps=None):
    path = path.resolve()
    video, audio, duration = _stream(path)
    if fps is None:
        fps = _fps(video)
    if fps not in config.OUTPUT_FPS_ALLOWED:
        raise ValueError("reference needs a supported frame rate")
    canvas = _canvas([video["width"], video["height"]])
    frames = max(1, round(duration * fps))
    candidates = _cut_candidates(path, fps, frames)
    return {
        "schema": SCHEMA, "reference": str(path),
        "canvas": canvas, "fps": fps,
        "frames": frames, "duration_s": duration, "picture_duration_s": duration,
        "cuts": _hard_cuts(candidates), "cut_candidates": candidates,
        "audio": _audio(path, duration=duration) if audio else None,
    }


def _object(value, label):
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return value


def _read(path):
    value = _object(json.loads(path.read_text(encoding="utf-8")), path.name)
    if value.get("schema") != SCHEMA:
        raise ValueError(f"{path.name} needs schema {SCHEMA}")
    return value


def _canvas(canvas):
    if (not isinstance(canvas, list) or len(canvas) != 2
            or any(type(n) is not int or n <= 0 or n % 2 for n in canvas)):
        raise ValueError("canvas needs two positive, even pixel dimensions")
    return canvas


def _geometry(profile):
    canvas = _canvas(profile.get("canvas"))
    fps, frames, cuts = (profile.get(key) for key in ("fps", "frames", "cuts"))
    if type(fps) is not int or fps not in config.OUTPUT_FPS_ALLOWED:
        raise ValueError("fps must be a supported integer")
    if (type(frames) is not int or frames < 1 or not isinstance(cuts, list)
            or any(type(cut) is not int or not 0 < cut < frames for cut in cuts)
            or cuts != sorted(set(cuts))):
        raise ValueError("cuts must be unique ascending frame numbers inside the timeline")
    return canvas, fps, [b - a for a, b in zip([0, *cuts], [*cuts, frames])]


def _path(value, directory, label):
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} needs a local path")
    return (directory / value).resolve()


def _axis(keys, coord):
    """Interpolate a crop axis from output-frame keyframes."""
    expression = str(keys[-1][coord])
    for left, right in reversed(list(zip(keys, keys[1:]))):
        start, end = left[0], right[0]
        origin, change = left[coord], right[coord] - left[coord]
        expression = f"if(lt(n,{end}),{origin}+({change})*(n-{start})/{end-start},{expression})"
    return expression


def _crop(data, source, canvas, frames):
    if data is None:
        if source[0] * canvas[1] != source[1] * canvas[0]:
            raise ValueError(f"full-width {source[0]}x{source[1]} cannot fill "
                             f"{canvas[0]}x{canvas[1]}. Recapture at the target aspect ratio "
                             "or explicitly plan a crop if appropriate")
        return ""
    data = _object(data, "crop")
    size, keys = data.get("size"), data.get("keys")
    if (not isinstance(size, list) or len(size) != 2
            or any(type(n) is not int or n <= 0 or n % 2 for n in size)
            or size[0] * canvas[1] != size[1] * canvas[0]
            or any(n > maximum for n, maximum in zip(size, source))):
        raise ValueError("crop size must fit the source, have even dimensions and match the canvas aspect ratio")
    if (not isinstance(keys, list) or not keys
            or any(not isinstance(k, list) or len(k) != 3 or any(type(n) is not int for n in k)
                   for k in keys)
            or keys[0][0] != 0 or keys[-1][0] >= frames
            or any(a[0] >= b[0] for a, b in zip(keys, keys[1:]))
            or any(not 0 <= x <= source[0] - size[0] or not 0 <= y <= source[1] - size[1]
                   for _, x, y in keys)):
        raise ValueError("crop keys must be ascending [frame, x, y] values within the shot and source")
    return f"crop={size[0]}:{size[1]}:x='{_axis(keys, 1)}':y='{_axis(keys, 2)}',"


def _shot(row, directory, index, n, fps, canvas, last, reference):
    row = _object(row, f"shot {index}")
    kind = row.get("type", "video")
    if kind not in ("video", "slate", "brand_slate") or (kind != "video" and not last):
        raise ValueError("use video shots and an optional final slate")
    if kind == "brand_slate":
        studio = row.get("studio")
        if not isinstance(studio, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", studio):
            raise ValueError("brand_slate needs a studio identifier")
        asset = Path(brandkit.kit_dir()) / "outros" / f"{studio}-{canvas[0]}x{canvas[1]}.png"
        path = asset.resolve()
    else:
        path = _path(row.get("path"), directory, f"shot {index}")
    if path == reference or (path.is_file() and path.samefile(reference)):
        raise ValueError("use owned media for the edit; the reference is for comparison")
    video, audio, duration = _stream(path, image=kind != "video")
    sdr = ""
    if video.get("color_transfer") in media.HDR_TRANSFERS:
        if not all(media.has_filter(name) for name in ("zscale", "tonemap")):
            raise ValueError(f"{path.name} is HDR; convert it to SDR or use FFmpeg with zscale and tonemap")
        sdr = media.TONEMAP
    start = row.get("start_s", 0)
    if type(start) not in (int, float) or not math.isfinite(start) or start < 0:
        raise ValueError("start_s must be a finite non-negative number")
    if kind == "video" and start + (n - 1) / fps >= duration:
        raise ValueError(f"{path.name} is too short for {n} frames from {start:g}s")
    if kind != "video" and (path.suffix.lower() != ".png" or start or "crop" in row):
        raise ValueError("a slate must be a PNG with no crop or source start time")
    crop = _crop(row.get("crop"), (video["width"], video["height"]), canvas, n)
    return Shot(path, float(start), n, audio, kind != "video", crop, sdr)


def _write_video(shots, canvas, fps, out, *, lossless_audio=False):
    width, height = canvas
    args = ["-y", "-v", "error", "-filter_complex_threads", "2"]
    filters = []
    for i, shot in enumerate(shots):
        span = shot.frames / fps
        samples = shot.frames * (SAMPLE_RATE // fps)
        if shot.image:
            args.extend(["-loop", "1", "-framerate", str(fps)])
        args.extend(["-threads", "2", "-ss", f"{shot.start:.9f}", "-t", f"{span + 1/fps:.9f}",
                     *_input_args(shot.path, shot.image), "-i", str(shot.path)])
        picture = (f"fps={fps}:start_time=0,trim=end_frame={shot.frames},"
                   f"{shot.crop}scale={width}:{height}:flags=lanczos,setsar=1,format=yuv420p")
        if shot.sdr:
            picture = shot.sdr + "," + picture
        filters.append(f"[{i}:v:0]{picture},setpts=PTS-STARTPTS[v{i}]")
        if shot.has_audio:
            sound = (f"[{i}:a:0]aresample={SAMPLE_RATE}:first_pts=0,"
                     "aformat=channel_layouts=stereo,"
                     f"apad=whole_len={samples}")
        else:
            sound = f"anullsrc=r={SAMPLE_RATE}:cl=stereo"
        filters.append(f"{sound},atrim=end_sample={samples},asetpts=N/SR/TB[a{i}]")
    video = "".join(f"[v{i}]" for i in range(len(shots)))
    audio = "".join(f"[a{i}]" for i in range(len(shots)))
    filters.extend([
        f"{video}concat=n={len(shots)}:v=1:a=0,settb=1/{fps},setpts=N[v]",
        f"{audio}concat=n={len(shots)}:v=0:a=1,asetpts=N/SR/TB[a]",
    ])
    codec = ["-c:a", "alac"] if lossless_audio else ["-c:a", "aac", "-b:a", "192k"]
    _run(*args, "-filter_complex", ";".join(filters), "-map", "[v]", "-map", "[a]",
         *config.final_encode_args(), "-threads", "4", *codec,
         "-movflags", "+faststart", str(out))


def _loudness_target(profile, plan):
    mode = plan.get("audio", "reference")
    if mode not in ("reference", "source"):
        raise ValueError("audio must be 'reference' or 'source'")
    if mode == "source" or not profile.get("audio"):
        return None
    measured = _object(profile["audio"], "reference audio")
    values = [measured.get(key) for key in ("lufs", "range_lu", "true_peak_db")]
    if any(v is None for v in values):
        return None
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in values):
        raise ValueError("reference audio measurements must be finite numbers or null")
    loudness, spread, peak = values
    return (f"loudnorm=I={max(-70, min(-5, loudness)):.2f}:"
            f"TP={max(-9, min(-1, peak)):.2f}:LRA={max(1, min(50, spread)):.2f}")


def _normalize(base, target, out):
    measured = _audio_stats(base, target)
    # A silent source has no gain to apply. Preserve its samples and still
    # produce the usual browser-compatible AAC stream.
    audio = []
    if math.isfinite(float(measured["input_i"])):
        keys = {"measured_I": "input_i", "measured_LRA": "input_lra",
                "measured_TP": "input_tp", "measured_thresh": "input_thresh",
                "offset": "target_offset"}
        second_pass = target + "".join(f":{option}={measured[key]}" for option, key in keys.items())
        audio = ["-af", second_pass]
    _run("-y", "-v", "error", "-i", str(base), "-c:v", "copy", *audio,
         "-c:a", "aac", "-b:a", "192k", "-ar", str(SAMPLE_RATE),
         "-movflags", "+faststart", str(out))



def _verify(video, profile, fps):
    _run("-v", "error", "-xerror", "-i", str(video), "-map", "0:v:0",
         "-map", "0:a:0", "-f", "null", "-")
    count = subprocess.run(
        [config.FFPROBE, "-v", "error", "-count_frames", "-select_streams", "v:0",
         "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(video)],
        check=True, capture_output=True, text=True,
    )
    frames = int(count.stdout.strip())
    if frames != profile["frames"]:
        raise ValueError(f"render has {frames} frames; expected {profile['frames']}. Check shot source lengths")
    stream, _, _ = _stream(video)
    canvas = [stream["width"], stream["height"]]
    if canvas != profile["canvas"] or Fraction(stream["avg_frame_rate"]) != fps:
        raise ValueError("rendered dimensions or frame rate differ from the profile")
    observed = _cut_candidates(video, fps, frames)
    return {
        "canvas": canvas, "fps": fps, "frames": frames, "decoded": True,
        "planned_cuts": profile["cuts"],
        "cuts_without_visual_detection": [
            frame for frame in profile["cuts"]
            if not any(cut["frame"] == frame for cut in observed)
        ],
        "reference_audio": profile.get("audio"), "rendered_audio": _audio(video),
        "creative_review": "pending",
    }


def _review(reference, out, profile, receipt):
    try:
        url = quote(Path(os.path.relpath(reference, out)).as_posix(), safe="/")
    except ValueError:  # Windows paths on different drives
        url = reference.as_uri()
    fps = profile["fps"]
    jumps = " ".join(f'<button data-frame="{frame}">{frame/fps:.2f}s</button>'
                     for frame in [0, *profile["cuts"]])
    missing = receipt["cuts_without_visual_detection"]
    measured = " ".join(f"{frame/fps:.3f}s" for frame in missing) if missing else "None"
    ref_audio = receipt["reference_audio"] or {}
    render_audio = receipt["rendered_audio"]
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Reelly reference review</title>
<style>
body{{background:#18171a;color:#faf7f4;font:1rem/1.5 system-ui;margin:24px auto;padding:0 12px;max-width:1040px}}
.pair{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}}
video{{display:block;width:100%;aspect-ratio:{profile['canvas'][0]}/{profile['canvas'][1]};background:#000}}
button,select{{margin:4px 2px;padding:6px;font:inherit}}
</style></head><body>
<h1>Reelly reference review</h1>
<p>{profile['canvas'][0]} × {profile['canvas'][1]} · {fps} fps · {profile['frames']/fps:.2f}s</p>
<button id="play">Play both</button><button id="pause">Pause both</button>
<label>Audio <select id="audio"><option value="-1">Muted</option><option value="0">Edit</option>
<option value="1">Reference</option></select></label>
<div>{jumps}</div>
<div class="pair">
<section><h2>Reelly edit</h2><video controls muted playsinline preload="metadata" src="edit.mp4"></video></section>
<section><h2>Reference</h2><video controls muted playsinline preload="metadata" src="{escape(url)}"></video></section>
</div>
<p>Planned cuts without a detected visual transition at the same frame. {measured}</p>
<p>Integrated loudness in LUFS. Edit {render_audio['lufs']}, reference {ref_audio.get('lufs', 'unavailable')}.</p>
<p>Review subject framing, action timing and energy before approving.</p>
<script>
const videos = [...document.querySelectorAll('video')];
const seek = (v, t) => {{
  if (v.readyState) v.currentTime = t;
  else v.addEventListener('loadedmetadata', () => {{ v.currentTime = t; }}, {{once:true}});
}};
document.querySelector('#play').onclick = () => videos.forEach(v => {{seek(v, 0); v.play().catch(console.error);}});
document.querySelector('#pause').onclick = () => videos.forEach(v => v.pause());
document.querySelector('#audio').onchange = e => videos.forEach((v,i) => {{v.muted = i !== +e.target.value;}});
document.querySelectorAll('[data-frame]').forEach(b => b.onclick = () => {{
  videos.forEach(v => {{v.pause(); seek(v, +b.dataset.frame / {fps});}});
}});
</script></body></html>
"""


def render(profile_path, plan_path, out):
    profile, plan = _read(profile_path), _read(plan_path)
    canvas, fps, lengths = _geometry(profile)
    target = _loudness_target(profile, plan)
    reference = _path(profile.get("reference"), profile_path.parent, "profile")
    _stream(reference)
    rows = plan.get("shots")
    if not isinstance(rows, list) or len(rows) != len(lengths):
        raise ValueError(f"plan needs {len(lengths)} shots to fill the reference timeline")
    shots = []
    for index, (row, duration) in enumerate(zip(rows, lengths), start=1):
        try:
            shots.append(_shot(row, plan_path.parent, index, duration, fps, canvas,
                               index == len(lengths), reference))
        except ValueError as exc:
            raise ValueError(f"shot {index}: {exc}") from exc
    out = out.resolve()
    if out.exists():
        raise ValueError(f"choose a new output directory; {out} already exists")
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent, prefix=".reelly-reference-") as work:
        bundle = Path(work) / "bundle"
        bundle.mkdir()
        video = bundle / "edit.mp4"
        if target:
            base = Path(work) / "source-mix.mp4"
            _write_video(shots, canvas, fps, base, lossless_audio=True)
            _normalize(base, target, video)
        else:
            _write_video(shots, canvas, fps, video)
        receipt = _verify(video, profile, fps)
        receipt["audio_normalization"] = target
        (bundle / "verification.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        (bundle / "REVIEW.html").write_text(_review(reference, out, profile, receipt), encoding="utf-8")
        bundle.rename(out)
    return out / "REVIEW.html"
