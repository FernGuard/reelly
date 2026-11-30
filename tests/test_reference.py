"""Synthetic reference, owned gameplay and slate through the public CLI."""
import json
from pathlib import Path
import shutil
import subprocess
import sys

from PIL import Image
import pytest

from reelly import config, reference


def _clip(path, color, size="96x64"):
    subprocess.run([
        config.FFMPEG, "-v", "error", "-f", "lavfi",
        "-i", f"color={color}:s={size}:rate=30:duration=1",
        *config.final_encode_args(), str(path),
    ], check=True)


def _cli(*args, ok=True):
    process = subprocess.run([sys.executable, "-m", "reelly.cli", "--local-only",
                              "reference", *map(str, args)], text=True, capture_output=True)
    if ok:
        assert process.returncode == 0, process.stderr
    return process


requires_ffmpeg = pytest.mark.skipif(
    not shutil.which(config.FFMPEG) or not shutil.which(config.FFPROBE),
    reason="ffmpeg and ffprobe required",
)


@requires_ffmpeg
def test_analyze_render_and_measure(tmp_path, monkeypatch):
    blue = tmp_path / "blue.mp4"
    _clip(blue, "blue")
    reference_video = tmp_path / "reference clip.mp4"
    subprocess.run([
        config.FFMPEG, "-v", "error", "-f", "lavfi", "-i", "color=black:s=64x64:r=30:d=1",
        "-f", "lavfi", "-i", "color=white:s=64x64:r=30:d=1",
        "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]",
        *config.final_encode_args(), str(reference_video),
    ], check=True)
    profile = tmp_path / "profile.json"
    _cli("analyze", reference_video, "--out", profile)
    measured = json.loads(profile.read_text())
    assert measured["cuts"] == [30]
    assert measured["frames"] == 60
    assert measured["audio"] is None

    brand_outros = tmp_path / "kit" / "outros"
    brand_outros.mkdir(parents=True)
    Image.new("RGB", (64, 64), "white").save(brand_outros / "studio-64x64.png")
    monkeypatch.setenv("REELLY_BRANDKIT", str(brand_outros.parent))
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"schema": 1, "shots": [
        {"path": blue.name, "crop": {"size": [64, 64], "keys": [[0, 0, 0], [10, 20, 0]]}},
        {"type": "brand_slate", "studio": "studio"},
    ]}))
    destination = tmp_path / "bundle"
    result = _cli("render", profile, plan, "--out", destination)
    review = Path(result.stdout.strip()).read_text()
    assert "Play both" in review and "reference%20clip.mp4" in review
    verification = json.loads((destination / "verification.json").read_text())
    assert verification["canvas"] == [64, 64]
    assert verification["frames"] == 60
    assert verification["planned_cuts"] == [30]
    assert verification["cuts_without_visual_detection"] == []
    data = subprocess.check_output([
        config.FFMPEG, "-v", "error", "-ss", "1", "-i", str(destination / "edit.mp4"),
        "-frames:v", "1", "-vf", "scale=1:1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
    ])
    assert all(channel > 245 for channel in data)
    assert _cli("render", profile, plan, "--out", destination, ok=False).returncode == 2


@requires_ffmpeg
def test_full_width_fit_refusal_and_widescreen_render(tmp_path):
    target = tmp_path / "square.mp4"
    source = tmp_path / "owned.mp4"
    _clip(target, "green", "64x64")
    _clip(source, "blue")
    profile = tmp_path / "profile.json"
    _cli("analyze", target, "--out", profile)
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"schema": 1, "shots": [{"path": source.name}]}))
    out = tmp_path / "review"
    fail = _cli("render", profile, plan, "--out", out, ok=False)
    assert fail.returncode == 2 and "96x64 cannot fill 64x64" in fail.stderr
    assert not out.exists()

    wide = tmp_path / "wide.mp4"
    _clip(wide, "gray")
    profile.unlink()
    _cli("analyze", wide, "--out", profile)
    _cli("render", profile, plan, "--out", out)
    assert json.loads((out / "verification.json").read_text())["planned_cuts"] == []


def test_scene_candidate_deduplication_keeps_full_precision_frame():
    assert reference._hard_cuts([
        {"frame": 26, "score": .16}, {"frame": 170, "score": .84},
        {"frame": 171, "score": .31}, {"frame": 299, "score": .60},
    ]) == [170, 299]


def test_moving_crop_rejects_out_of_bounds_key():
    with pytest.raises(ValueError, match="within the shot and source"):
        reference._crop({"size": [64, 64], "keys": [[0, 0, 0], [8, 35, 0]]},
                        (96, 64), [64, 64], 30)


@requires_ffmpeg
def test_reference_level_uses_owned_audio(tmp_path):
    def tone(path, freq, gain):
        subprocess.run([
            config.FFMPEG, "-v", "error", "-f", "lavfi", "-i", "color=gray:s=64x64:r=30:d=2",
            "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000:duration=2",
            "-af", f"volume={gain}dB", *config.final_encode_args(),
            "-c:a", "aac", str(path),
        ], check=True)

    ref, source = tmp_path / "reference.mp4", tmp_path / "owned.mp4"
    tone(ref, 440, -8)
    tone(source, 880, 4)
    profile, plan = tmp_path / "profile.json", tmp_path / "plan.json"
    _cli("analyze", ref, "--out", profile)
    plan.write_text(json.dumps({"schema": 1, "shots": [{"path": source.name}]}))
    out = tmp_path / "review"
    _cli("render", profile, plan, "--out", out)
    result = json.loads((out / "verification.json").read_text())
    assert abs(result["reference_audio"]["lufs"] - result["rendered_audio"]["lufs"]) < 1.0
    assert result["frames"] == 60
    waveform = subprocess.check_output([
        config.FFMPEG, "-v", "error", "-ss", "0.5", "-i", str(out / "edit.mp4"),
        "-t", "0.5", "-map", "0:a:0", "-ac", "1", "-f", "s16le", "-",
    ])
    import array
    values = array.array("h", waveform)
    rising_zero_crossings = sum(a < 0 <= b for a, b in zip(values, values[1:]))
    assert 435 <= rising_zero_crossings <= 445


@requires_ffmpeg
def test_picture_timeline_does_not_inherit_audio_tail(tmp_path):
    target = tmp_path / "reference.mp4"
    subprocess.run([
        config.FFMPEG, "-v", "error", "-f", "lavfi", "-i", "color=gray:s=64x64:r=30:d=1",
        "-f", "lavfi", "-i", "sine=duration=2:sample_rate=48000",
        *config.final_encode_args(), "-c:a", "aac", str(target),
    ], check=True)
    source = tmp_path / "owned.mp4"
    _clip(source, "blue", "64x64")
    profile, plan = tmp_path / "profile.json", tmp_path / "plan.json"
    _cli("analyze", target, "--out", profile)
    data = json.loads(profile.read_text())
    assert data["duration_s"] == data["picture_duration_s"] == 1
    assert data["frames"] == 30
    assert data["audio"]["lufs"] is not None
    plan.write_text(json.dumps({"schema": 1, "shots": [{"path": source.name}]}))
    out = tmp_path / "review"
    _cli("render", profile, plan, "--out", out)
    assert json.loads((out / "verification.json").read_text())["frames"] == 30


@requires_ffmpeg
@pytest.mark.parametrize("attached", [False, True])
def test_analysis_rejects_extra_picture_streams(tmp_path, attached):
    first, second = tmp_path / "gameplay.mp4", tmp_path / "extra.mp4"
    _clip(first, "blue", "64x64")
    if attached:
        second = tmp_path / "cover.jpg"
        Image.new("RGB", (32, 32), "white").save(second)
    else:
        _clip(second, "black", "96x64")
    target = tmp_path / "reference.mp4"
    subprocess.run([
        config.FFMPEG, "-v", "error", "-i", str(first), "-i", str(second),
        "-map", "0:v", "-map", "1:v", "-c", "copy",
        *(["-disposition:v:1", "attached_pic"] if attached else []), str(target),
    ], check=True)
    profile = tmp_path / "profile.json"
    result = _cli("analyze", target, "--out", profile, ok=False)
    assert result.returncode == 2 and "exactly one picture stream" in result.stderr
    assert not profile.exists()


@requires_ffmpeg
def test_analysis_rejects_odd_reference_canvas(tmp_path):
    target = tmp_path / "odd.mp4"
    subprocess.run([
        config.FFMPEG, "-v", "error", "-f", "lavfi",
        "-i", "testsrc=size=65x64:rate=30:duration=1",
        "-c:v", "libx264", "-pix_fmt", "yuv444p", str(target),
    ], check=True)
    profile = tmp_path / "profile.json"
    result = _cli("analyze", target, "--out", profile, ok=False)
    assert result.returncode == 2 and "two positive, even pixel dimensions" in result.stderr
    assert not profile.exists()


def test_owned_hdr_requires_tonemap_capability(tmp_path, monkeypatch):
    target = tmp_path / "reference.mp4"
    target.touch()
    monkeypatch.setattr(reference, "_stream", lambda *args, **kwargs: (
        {"color_transfer": "smpte2084", "width": 64, "height": 64}, False, 1,
    ))
    monkeypatch.setattr(reference.media, "has_filter", lambda name: name != "zscale")
    with pytest.raises(ValueError, match="convert it to SDR or use FFmpeg"):
        reference._shot({"path": "owned.mp4"}, tmp_path, 1, 30, 30, [64, 64], True, target)


@requires_ffmpeg
def test_analysis_rejects_unsupported_container(tmp_path):
    target = tmp_path / "capture.mkv"
    _clip(target, "black")
    result = _cli("analyze", target, "--out", tmp_path / "profile.json", ok=False)
    assert result.returncode == 2 and "use a local MP4, MOV or M4V" in result.stderr
