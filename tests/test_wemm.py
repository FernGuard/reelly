"""Exercises the explicit WeMM adapter without model downloads or a GPU."""
import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from reelly import cli, wemm


REVIEW = {"score": 8, "evidence": [{"start": 0.1, "end": 0.9, "modality": "both", "note": "Jump with a cue."}]}


class WemmTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="test-reelly-wemm-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.video = self.root / "clip with spaces.mp4"
        self.video.touch()
        self.args = [str(self.video)]

    def invoke(self, *args):
        output, error = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
            with self.assertRaises(SystemExit) as finished:
                cli.main(["wemm", *self.args, *args])
        return finished.exception.code, output.getvalue(), error.getvalue()

    def test_preview_never_launches_runtime(self):
        with patch.object(wemm, "_probe", return_value=100), patch.object(wemm, "_run") as run:
            status, output, _ = self.invoke("--preview")
        self.assertEqual(status, 0)
        run.assert_not_called()
        preview = json.loads(output)
        self.assertEqual(preview["status"], "preview")
        self.assertTrue(preview["sampling"]["frame_cap_may_reduce_sampling"])
        self.assertIsNone(preview["sampling"]["actual_frames_observed"])
        self.assertNotIn("score", preview)

    def test_native_original_mp4_audio_and_response(self):
        runner = Path(sys.executable)
        for name in ["language.gguf", "mmproj.gguf", "audio.gguf"]:
            (self.root / name).touch()

        def run(command, cwd, timeout):
            self.assertEqual(command[command.index("--video-audio") + 1], str(self.video.resolve()))
            self.assertEqual(command[command.index("--gpu-layers") + 1], "0")
            p = Path(command[command.index("--output") + 1])
            self.assertEqual(p.parent, Path(cwd))
            p.write_text(json.dumps({
                "status": "completed", "text": json.dumps(REVIEW), "has_audio": True,
                "input_protocol": "hf_complete_audio_video_v1",
                "audio_info": [{"decoded_samples": 16000}],
                "video_info": [{"sampled_frames": 4}],
            }))
        with patch.object(wemm, "_probe", return_value=1.0), patch.object(wemm, "_run", side_effect=run):
            status, output, error = self.invoke("--runner", str(runner), "--model", str(self.root))
        self.assertEqual((status, error), (0, ""))
        result = json.loads(output)
        self.assertEqual(result["sampling"]["actual_frames_observed"], 4)
        self.assertEqual(result["audio_samples_decoded"], 16000)
        self.assertEqual(result["evidence"], REVIEW["evidence"])
        self.assertEqual(result["score"], 8)

    def test_transformers_explicit_local_runtime_and_pinned_revision(self):
        (self.root / "examples").mkdir()
        script = self.root / "examples" / "transformers_video.py"
        script.write_text(
            'import os, sys\n'
            'assert sys.argv[sys.argv.index("--video") + 1].endswith("clip with spaces.mp4")\n'
            'assert os.environ["HF_HUB_OFFLINE"] == os.environ["TRANSFORMERS_OFFLINE"] == "1"\n'
            f'print({json.dumps(json.dumps(REVIEW))})\n'
        )
        with patch.object(wemm, "_probe", return_value=1.0):
            status, output, error = self.invoke("--runtime-root", str(self.root), "--revision", "1" * 40)
        self.assertEqual((status, error), (0, ""))
        self.assertEqual(json.loads(output)["backend"], "transformers")

    def test_missing_runner_and_invalid_evidence_rejected(self):
        with patch.object(wemm, "_probe", return_value=1.0):
            status, output, error = self.invoke("--runner", str(self.root / "missing"))
        self.assertEqual((status, output), (2, ""))
        self.assertIn("--runner", error)
        for completion in ["not json", '{"score":true,"evidence":[]}', json.dumps(REVIEW).replace("0.9", "9")]:
            with self.subTest(completion=completion), self.assertRaises(ValueError):
                wemm._validated_response(completion, 1)

    def test_runtime_timeout_clean_failure(self):
        with self.assertRaisesRegex(ValueError, "exceeded"):
            wemm._run([sys.executable, "-c", "import time; time.sleep(10)"], self.root, 0.05)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_real_mp4_preflight_and_silent_rejection(self):
        command = ["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "lavfi",
                   "-i", "color=c=blue:s=64x64:r=10:d=1"]
        subprocess.run([*command, "-f", "lavfi", "-i", "sine=d=1", "-c:v", "mpeg4",
                        "-c:a", "aac", str(self.video)], check=True, timeout=15)
        status, output, error = self.invoke("--preview")
        self.assertEqual((status, error), (0, ""))
        self.assertEqual(json.loads(output)["duration_seconds"], 1.0)
        subprocess.run([*command, "-c:v", "mpeg4", str(self.video)], check=True, timeout=15)
        status, output, error = self.invoke("--preview")
        self.assertEqual((status, output), (2, ""))
        self.assertIn("video and audio streams", error)
