import hashlib
import json

import pytest

from reelly import cli, hydrogen as h, visual

URL = "https://www.youtube.com/watch?v=s1KUeBbf9SU"


def result():
    return {"duration_s": 26, "highlights": [{
        "start_s": 19.8, "end_s": 25.5, "peak_s": 23,
        "label": "Finish", "description": "The board shatters, then the visitor reacts.",
        "why": "The edit shows the setup and the payoff.",
        "short_score": 9, "trailer_score": 10, "strong_hook": True,
    }]}


def settings(monkeypatch):
    monkeypatch.setenv(h.KEY_ENV, "mock-key-only")
    monkeypatch.setenv(h.UNBILLED_ENV, "1")
    monkeypatch.setenv("REELLY_LOCAL_ONLY", "0")


def test_url_cli_request_and_cache(tmp_path, monkeypatch, capsys):
    settings(monkeypatch)
    recorded = []
    def mocked(key, input_, duration):
        assert key == "mock-key-only"
        recorded.append((input_, duration))
        return result()
    monkeypatch.setattr(h, "_request", mocked)
    path = tmp_path / "analysis" / "visual_review.json"
    args = ["hydrogen", "https://youtu.be/s1KUeBbf9SU?si=tracking", "--confirm-public",
            "--start", "38", "--duration", "26", "--out", str(path)]
    cli.main(args)
    assert recorded == [({"type": "video", "uri": URL, "processing": {
        "type": "static", "fps": 1, "start_offset": "38s", "end_offset": "64s"}}, 26)]
    data = json.loads(path.read_text())
    assert data["engine"] == "gemini-hydrogen"
    assert data["recipe"]["model"] == "gemini-4-hydrogen"
    assert data["recipe"]["public_youtube_url"] == URL
    assert visual.sequences(data)[0]["start_s"] == 19.8
    assert visual.sequences(data)[0]["source_peak_s"] == 61
    monkeypatch.delenv(h.KEY_ENV)
    monkeypatch.setenv("REELLY_LOCAL_ONLY", "1")
    cli.main(args)
    assert "reused 1 candidate" in capsys.readouterr().out
    assert len(recorded) == 1


@pytest.mark.parametrize("url", [
    "http://youtube.com/watch?v=s1KUeBbf9SU",
    "https://youtube.com.invalid/watch?v=s1KUeBbf9SU",
    "https://youtube.com@other.invalid/watch?v=s1KUeBbf9SU",
    "https://youtube.com:443/watch?v=s1KUeBbf9SU",
    "https://youtube.com/watch?v=s1KUeBbf9SU&v=",
    "https://youtube.com/channel/s1KUeBbf9SU",
    "/tmp/private.mp4",
])
def test_refuses_non_video_and_non_https_urls(url, tmp_path, monkeypatch):
    settings(monkeypatch)
    monkeypatch.setattr(h, "_request", lambda *_: pytest.fail("must not send"))
    with pytest.raises(h.ReviewError, match="YouTube"):
        h.review(url, 26, tmp_path/"review.json", confirm_public=True)


def test_guards_do_not_fall_back_to_shared_gemini_key(tmp_path, monkeypatch):
    monkeypatch.delenv(h.UNBILLED_ENV, raising=False)
    monkeypatch.delenv(h.KEY_ENV, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "shared-not-for-hydrogen")
    monkeypatch.setenv("REELLY_LOCAL_ONLY", "0")
    monkeypatch.setenv("REELLY_ALLOW_PAID", "1")
    monkeypatch.setattr(h, "_request", lambda *_: pytest.fail("must not send"))
    path = tmp_path/"review.json"
    with pytest.raises(h.ReviewError, match="confirm-public"):
        h.review(URL, 26, path)
    with pytest.raises(h.ReviewError, match="no billing attached"):
        h.review(URL, 26, path, confirm_public=True)
    monkeypatch.setenv(h.UNBILLED_ENV, "1")
    with pytest.raises(h.ReviewError, match=h.KEY_ENV):
        h.review(URL, 26, path, confirm_public=True)
    monkeypatch.setenv(h.KEY_ENV, "do-not-send")
    monkeypatch.setenv("REELLY_LOCAL_ONLY", "1")
    with pytest.raises(h.ReviewError, match="local-only"):
        h.review(URL, 26, path, confirm_public=True)


@pytest.mark.parametrize("patch", [
    {"start_s": -1}, {"end_s": 38}, {"peak_s": 18}, {"short_score": 11},
    {"trailer_score": True}, {"peak_s": float("nan")}, {"strong_hook": 1},
])
def test_invalid_reply_is_not_cached(tmp_path, monkeypatch, patch):
    settings(monkeypatch)
    def bad(*_):
        r = result()
        r["highlights"][0].update(patch)
        return r
    monkeypatch.setattr(h, "_request", bad)
    path = tmp_path/"review.json"
    with pytest.raises(h.ReviewError, match="invalid|timestamps"):
        h.review(URL, 26, path, confirm_public=True)
    assert not path.exists()


def test_wrong_recipe_or_corrupt_cache_preserves_existing_file(tmp_path, monkeypatch):
    settings(monkeypatch)
    monkeypatch.setattr(h, "_request", lambda *_: result())
    path = tmp_path/"review.json"
    h.review(URL, 26, path, confirm_public=True)
    old = path.read_bytes()
    monkeypatch.setattr(h, "_request", lambda *_: pytest.fail("must not send"))
    with pytest.raises(h.ReviewError, match="recipe"):
        h.review(URL, 26, path, fps=2, confirm_public=True, force=True)
    assert path.read_bytes() == old
    d = json.loads(old)
    d["sequences"][0]["label"] = "corrupted"
    path.write_text(json.dumps(d))
    with pytest.raises(h.ReviewError, match="recipe"):
        h.review(URL, 26, path, confirm_public=True)
    assert json.loads(path.read_bytes())["sequences"][0]["label"] == "corrupted"


@pytest.mark.parametrize("error", [False, True])
def test_installed_sdk_payload_and_quota_without_network(monkeypatch, error):
    try:
        import httpx
    except ImportError:
        import httpx2 as httpx
    from google import genai
    seen = []
    def server(req):
        seen.append(req)
        assert str(req.url) == "https://generativelanguage.googleapis.com/v1beta/interactions"
        assert req.headers["x-goog-api-key"] == "mock-key-only"
        payload = json.loads(req.content)
        assert payload["model"] == h.MODEL and payload["store"] is False and "tools" not in payload
        video = payload["input"][0]["content"][0]
        assert video["uri"] == URL
        assert video["processing"] == {"type": "static", "fps": 1.0,
                                       "start_offset": "38s", "end_offset": "64s"}
        assert payload["response_format"]["mime_type"] == "application/json"
        if error:
            return httpx.Response(429, json={"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                                                       "message": "untrusted body containing mock-key-only"}})
        return httpx.Response(200, json={"id": "mock-response", "status": "completed", "steps": [
            {"type": "model_output", "content": [{"type": "text", "text": json.dumps(result())}]}]})
    ctor = genai.Client
    def use_mock(**kwargs):
        kwargs["http_options"].httpx_client = httpx.Client(transport=httpx.MockTransport(server), trust_env=False)
        return ctor(**kwargs)
    for variable in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(genai, "Client", use_mock)
    content = {"type": "video", "uri": URL, "processing": {"type": "static", "fps": 1.0,
                                                          "start_offset": "38s", "end_offset": "64s"}}
    if error:
        with pytest.raises(h.ReviewError, match="no fallback") as caught:
            h._request("mock-key-only", content, 26)
        assert "mock-key-only" not in str(caught.value)
    else:
        assert h._request("mock-key-only", content, 26) == result()
    assert len(seen) == 1

def test_config_masks_dedicated_key(monkeypatch, capsys):
    monkeypatch.setenv(h.KEY_ENV, "do-not-print-me")
    from reelly import settings
    settings.report(show_all=True)
    report = capsys.readouterr().out
    assert h.KEY_ENV in report and "<set; redacted>" in report
    assert "do-not-print-me" not in report

def test_failed_refresh_keeps_previous_valid_review(tmp_path, monkeypatch):
    settings(monkeypatch)
    path = tmp_path/"review.json"
    monkeypatch.setattr(h, "_request", lambda *_: result())
    h.review(URL, 26, path, confirm_public=True)
    before = path.read_bytes()
    def failed(*_):
        raise h.ReviewError("No result after quota error.")
    monkeypatch.setattr(h, "_request", failed)
    with pytest.raises(h.ReviewError, match="quota"):
        h.review(URL, 26, path, confirm_public=True, force=True)
    assert path.read_bytes() == before
