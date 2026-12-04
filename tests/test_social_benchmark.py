from hashlib import sha256
import json

import pytest

from reelly import cli, hydrogen, social_benchmark as b, wemm

URL = "https://www.youtube.com/shorts/0mxHkgiAqn8"
EVIDENCE = [{"start": 0, "end": 2, "modality": "video", "note": "Clear action."}]


def write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


def read(path):
    return json.loads(path.read_text())


def manifest(tmp_path):
    (tmp_path / "clip.mp4").write_bytes(b"exact approved published export")
    return [{"clip_id": "a", "file": "clip.mp4",
             "sha256": sha256((tmp_path / "clip.mp4").read_bytes()).hexdigest(),
             "youtube_url": URL, "cut_match_verified": True}]


def run(*args, status=0):
    with pytest.raises(SystemExit) as out:
        cli.main(["social-benchmark", *args])
    assert out.value.code == status


def test_benchmark_calls_each_with_same_cut_and_never_sends_mp4(tmp_path, monkeypatch):
    clips, out = tmp_path / "clips.json", tmp_path / "scores.json"
    calls = []
    def local(args):
        assert args.video == tmp_path / "clip.mp4"
        return {"status": "reviewed", "score": 6, "evidence": EVIDENCE,
                "elapsed_seconds": 1, "declared_model_revision": args.revision,
                "sampling": {}, "audio_samples_decoded": 100, "duration_seconds": 4}
    def remote(key, payload, duration, **kwargs):
        calls.append((payload, kwargs))
        assert key == "runtime-only-mock"
        assert duration == 4
        return {"score": 8, "evidence": EVIDENCE}
    monkeypatch.setattr(wemm, "review", local)
    monkeypatch.setattr(wemm, "_probe", lambda path: 4)
    monkeypatch.setattr(hydrogen, "_request", remote)
    monkeypatch.setenv(hydrogen.KEY_ENV, "runtime-only-mock")
    monkeypatch.setenv(hydrogen.UNBILLED_ENV, "1")
    run("score", write(clips, manifest(tmp_path)), str(out),
        "--wemm-runner", "/dummy", "--wemm-model", "/dummy",
        "--wemm-revision", "a"*40, "--hydrogen", "public-url")
    assert calls[0][0] == {"type": "video",
                           "uri": "https://www.youtube.com/watch?v=0mxHkgiAqn8",
                           "processing": {"type": "static", "fps": 2}}
    assert calls[0][1]["prompt"] == wemm.PROMPT
    assert read(out)["clips"][0]["hydrogen"]["score"] == 8
    assert read(out)["clips"][0]["wemm"]["score"] == 6
    assert "runtime-only-mock" not in out.read_text()


def test_no_remote_without_opt_in_or_billing_confirmation(tmp_path, monkeypatch):
    path, out = tmp_path / "clips.json", tmp_path / "out.json"
    monkeypatch.setenv("GEMINI_API_KEY", "general-test-key")
    monkeypatch.delenv(hydrogen.UNBILLED_ENV, raising=False)
    monkeypatch.setattr(wemm, "_probe", lambda path: 4)
    monkeypatch.setattr(hydrogen, "_request", lambda *a, **k: pytest.fail("network forbidden"))
    write(path, manifest(tmp_path))
    run("score", str(path), str(out))
    assert read(out)["clips"][0]["hydrogen"]["status"] == "unavailable"
    out.unlink()
    run("score", str(path), str(out), "--hydrogen", "public-url")
    assert read(out)["clips"][0]["hydrogen"]["status"] == "unavailable"


def test_refuses_unverified_edit_and_wont_overwrite(tmp_path):
    clips, out = tmp_path / "clips.json", tmp_path / "out.json"
    d = manifest(tmp_path)
    d[0]["cut_match_verified"] = "false"
    run("score", write(clips, d), str(out), status=2)
    assert not out.exists()
    d[0]["cut_match_verified"] = True
    d[0]["youtube_url"] = "https://www.youtube.com/shorts/0mxHkgiAqn8?secret"
    run("score", write(clips, d), str(out), status=2)
    run("score", str(clips), str(clips), status=2)


def test_same_pairing_mature_only_and_missing_is_not_zero(tmp_path):
    scores, metrics, out = (tmp_path / name for name in ("s", "m", "o"))
    cuts = [{"clip_id": str(i), "sha256": f"{i:064x}",
             "wemm": {"status": "reviewed", "score": i},
             "hydrogen": {"status": "reviewed", "score": 10-i}} for i in range(7)]
    cuts[5]["hydrogen"] = {"status": "unavailable"}
    rows = [{"clip_id": c["clip_id"], "sha256": c["sha256"], "account": "studio",
             "platform": "youtube", "metric_source": "native organic views",
             "post_url": f"https://example.com/{i}", "published_at": "2026-12-01T00:00:00Z",
             "observed_at": "2026-12-02T00:00:00Z", "distribution": "organic",
             "metrics": {"views": 20*i}} for i, c in enumerate(cuts)]
    rows[-1]["observed_at"] = "2026-12-05T02:00:00+02:00"
    rows += [dict(rows[0], platform="bilibili", distribution="unknown"),
             dict(rows[1], sha256="d"*64), dict(rows[0], observed_at="2026-12-02T01:00:00Z",
                                               metrics={"views": 999})]
    run("report", write(scores, {"rubric_sha256": b.RUBRIC, "clips": cuts}),
        write(metrics, rows), str(out), "--age-hours", "24", "--metric", "views")
    r = read(out)
    group, = r["groups"]
    assert group["paired_cuts"] == 5 and group["matched_cuts"] == 6
    assert group["paired_spearman"] == {"wemm": 1.0, "hydrogen": -1.0}
    assert group["rows"][0]["metric_value"] == 0
    assert group["rows"][5]["hydrogen"] is None
    assert r["excluded_observations"] == {"outside_age_window": 1,
                                         "paid_or_unknown_distribution": 1,
                                         "no_exact_cut_score_record": 1}
    assert r["context_only_observations_no_ranking"][0]["age_hours"] == 96


def test_manual_requires_blind_same_prompt_same_cut_and_valid_evidence():
    key = ("a", "a"*64)
    scores = {key: {"youtube_url": URL, "wemm": {"duration_seconds": 3},
                    "hydrogen": {"status": "unavailable"}}}
    card = dict(clip_id=key[0], sha256=key[1], youtube_url=URL, rubric_sha256=b.RUBRIC,
                metrics_blind=True, model_id="gemini-4-hydrogen", source="AI Studio public URL",
                score=6, duration_seconds=3, evidence=EVIDENCE, scored_at="2026-12-04T16:50:00Z")
    for mistake in ({"metrics_blind": False}, {"rubric_sha256": "old"},
                    {"evidence": [dict(EVIDENCE[0], end=4)]}):
        with pytest.raises(ValueError):
            b._merge_cards(scores, [dict(card, **mistake)])
    b._merge_cards(scores, [card])
    assert scores[key]["hydrogen"]["score"] == 6


def test_local_media_children_do_not_inherit_provider_credentials(monkeypatch):
    monkeypatch.setenv(hydrogen.KEY_ENV, "runtime-only-mock")
    monkeypatch.setenv("GOOGLE_API_KEY", "runtime-only-mock")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "/private/mock")
    monkeypatch.setenv("PATH", "/opt/local/bin")
    assert wemm._media_env()["PATH"] == "/opt/local/bin"
    assert not {hydrogen.KEY_ENV, "GOOGLE_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS"} & wemm._media_env().keys()
