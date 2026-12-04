"""Blind content scoring followed by age-matched, platform-specific evaluation."""

import argparse
import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path
import re
import statistics
import tempfile
from urllib.parse import urlparse

from . import wemm

MODELS = ("hydrogen", "wemm")
RUBRIC = hashlib.sha256(wemm.PROMPT.encode()).hexdigest()
METRICS = ("views", "avg_watch_seconds", "completion_rate", "shares", "wishlist_clicks")


def add_parser(sub):
    p = sub.add_parser("social-benchmark", help="score published cuts, then join performance")
    commands = p.add_subparsers(dest="benchmark_command", required=True)
    score = commands.add_parser("score", help="give both models the same rubric, no analytics")
    score.add_argument("clips", type=Path, help="published clip manifest JSON")
    score.add_argument("output", type=Path)
    score.add_argument("--wemm-runner", type=Path)
    score.add_argument("--wemm-model", type=Path)
    score.add_argument("--wemm-revision")
    score.add_argument("--wemm-threads", type=int, default=4)
    score.add_argument("--hydrogen", choices=("off", "public-url"), default="off",
                       help="explicit opt-in to a verified unbilled Hydrogen setup")
    report = commands.add_parser("report", help="join existing scores with analytics; no model calls")
    report.add_argument("scores", type=Path)
    report.add_argument("analytics", type=Path)
    report.add_argument("output", type=Path)
    report.add_argument("--age-hours", type=float, required=True)
    report.add_argument("--tolerance-hours", type=float, default=2)
    report.add_argument("--metric", choices=METRICS, required=True)
    report.add_argument("--hydrogen-scorecards", type=Path, help="blind public URL scores with provenance")


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _save(path, data):
    # Preserve the last completed checkpoint if interrupted; avoid partial JSON.
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8",
                                     prefix=".reelly-benchmark-", delete=False) as handle:
        temp = Path(handle.name)
        try:
            json.dump(data, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            handle.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def _utc(value):
    date = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if date.tzinfo is None:
        raise ValueError("timestamps must include a time zone")
    return date.astimezone(timezone.utc)


def _now():
    return datetime.now(timezone.utc).isoformat()


def _digest(path):
    h = hashlib.sha256()
    with path.open("rb") as src:
        for chunk in iter(lambda: src.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _youtube(url):
    u = urlparse(url)
    if (u.scheme != "https" or u.netloc not in ("www.youtube.com", "youtube.com", "youtu.be")
            or u.fragment):
        return False
    return bool(
        (u.netloc == "youtu.be" and re.fullmatch(r"/[\w-]{11}", u.path) and not u.query)
        or (u.netloc != "youtu.be" and re.fullmatch(r"/shorts/[\w-]{11}", u.path) and not u.query)
        or (u.netloc != "youtu.be" and u.path == "/watch" and re.fullmatch(r"v=[\w-]{11}", u.query))
    )


def _full_hex(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[0-9a-f]{64}", value))


def _manifest(path):
    seen = set()
    for c in _read(path):
        clip = c["clip_id"]
        if not isinstance(clip, str) or not clip or clip in seen or not _full_hex(c["sha256"]):
            raise ValueError("each exact cut needs a unique clip_id and SHA-256")
        seen.add(clip)
        if "youtube_url" in c and (not _youtube(c["youtube_url"]) or c.get("cut_match_verified") is not True):
            raise ValueError(f"{clip}: expected a clean YouTube URL with verified edit match")
        yield c


def _local(c, args):
    if not args.wemm_runner or not args.wemm_model:
        return {"status": "unavailable", "reason": "local WeMM runtime or weights not configured"}
    if not re.fullmatch(r"[0-9a-f]{40}", args.wemm_revision or ""):
        raise ValueError("benchmark requires a pinned WeMM revision")
    path = (args.clips.parent / c["file"]).resolve()
    if _digest(path) != c["sha256"]:
        raise ValueError("MP4 fingerprint does not match the published-cut manifest")
    flags = argparse.Namespace(video=path, runner=args.wemm_runner, model=str(args.wemm_model),
                               threads=args.wemm_threads, context=8192, gpu_layers=0,
                               revision=args.wemm_revision, fps=2, max_frames=60,
                               total_pixels=1048576, timeout=600, preview=False)
    result = wemm.review(flags)
    return {key: result[key] for key in ("status", "score", "evidence", "elapsed_seconds",
                                         "declared_model_revision", "sampling",
                                         "audio_samples_decoded", "duration_seconds")}


def _remote(c, args, duration):
    if args.hydrogen == "off" or not c.get("youtube_url"):
        return {"status": "unavailable", "reason": "no opted-in verified public Hydrogen input"}
    from . import hydrogen_benchmark
    verdict = hydrogen_benchmark.review(c["youtube_url"], duration)
    return {"status": "reviewed", **verdict}


def score(args):
    output = {"schema_version": 1, "rubric_sha256": RUBRIC, "clips": []}
    if args.output.resolve() == args.clips.resolve() or args.output.exists():
        raise ValueError("score output must be a new file; do not overwrite source or prior scores")
    cohort = list(_manifest(args.clips))
    if not cohort:
        raise ValueError("clip manifest is empty")
    for c in cohort:
        row = {k: c[k] for k in ("clip_id", "sha256")}
        row["youtube_url"] = c.get("youtube_url")
        if c.get("youtube_url"):
            row["public_input"] = "same verified edit; YouTube transcoding may change audio/video"
        try:
            row["wemm"] = _local(c, args)
        except (OSError, ValueError):
            row["wemm"] = {"status": "failed", "reason": "local media, digest or runtime validation failed"}
        try:
            if args.hydrogen == "public-url" and c.get("youtube_url"):
                path = (args.clips.parent / c["file"]).resolve()
                if _digest(path) != c["sha256"]:
                    raise ValueError("MP4 fingerprint mismatch")
                duration = wemm._probe(path)
            else:
                duration = None
            row["hydrogen"] = _remote(c, args, duration)
        except (OSError, ValueError):
            row["hydrogen"] = {"status": "unavailable",
                               "reason": "unbilled Hydrogen or verified result unavailable"}
        row["scored_at"] = _now()
        output["clips"].append(row)
        _save(args.output, output)


def _ranks(values):
    indexes = sorted(range(len(values)), key=values.__getitem__)
    ranks = [0.] * len(values)
    i = 0
    while i < len(indexes):
        j = i + 1
        while j < len(indexes) and values[indexes[j]] == values[indexes[i]]:
            j += 1
        for k in indexes[i:j]:
            ranks[k] = (i + 1 + j) / 2
        i = j
    return ranks


def _rho(rows, model):
    if len(rows) < 5:
        return None
    x, y = _ranks([r[model] for r in rows]), _ranks([r["metric_value"] for r in rows])
    if len(set(x)) == 1 or len(set(y)) == 1:
        return None
    return round(statistics.correlation(x, y), 4)


def _score_value(x):
    return type(x) is int and 0 <= x <= 10


def _merge_cards(clip_scores, cards):
    seen = set()
    for c in cards:
        key = (c["clip_id"], c["sha256"])
        row = clip_scores.get(key)
        if (key in seen or not row or row["hydrogen"]["status"] == "reviewed"
                or not row.get("youtube_url") or c["youtube_url"] != row["youtube_url"]
                or c["rubric_sha256"] != RUBRIC or c.get("metrics_blind") is not True
                or not c.get("model_id") or not c.get("source") or not _score_value(c["score"])):
            raise ValueError("manual Hydrogen scorecard lacks matching blind provenance")
        _utc(c["scored_at"])
        duration = c["duration_seconds"]
        known = row["wemm"].get("duration_seconds")
        if (type(duration) not in (int, float) or not math.isfinite(duration)
                or duration <= 0 or (known is not None and abs(known - duration) > 0.25)):
            raise ValueError("manual scorecard duration does not match the clip")
        verdict = wemm._validated_response(json.dumps({"score": c["score"],
                                                        "evidence": c["evidence"]}), duration)
        row["hydrogen"] = {"status": "reviewed", "input_mode": "ai_studio_public_url",
                           "model": c["model_id"], "source": c["source"], **verdict}
        seen.add(key)


def report(args):
    inputs = [args.scores, args.analytics, args.hydrogen_scorecards]
    if any(p is not None and p.resolve() == args.output.resolve() for p in inputs):
        raise ValueError("choose an output path different from the inputs")
    target, tolerance = args.age_hours, args.tolerance_hours
    if not (math.isfinite(target) and 0 < target and math.isfinite(tolerance)
            and 0 <= tolerance <= min(6, target / 4)):
        raise ValueError("invalid age window (tolerance capped at 6 hours and 25% of target)")
    scores = _read(args.scores)
    if scores["rubric_sha256"] != RUBRIC:
        raise ValueError("score file uses a different rubric")
    rows = scores["clips"]
    keyed = {(c["clip_id"], c["sha256"]): c for c in rows}
    if len(keyed) != len(rows) or any(not _full_hex(k[1]) for k in keyed):
        raise ValueError("scores must uniquely identify exact cuts")
    if args.hydrogen_scorecards:
        _merge_cards(keyed, _read(args.hydrogen_scorecards))
    groups, exclusions, contextual = {}, {}, []
    for m in _read(args.analytics):
        c = keyed.get((m["clip_id"], m["sha256"]))
        v = m["metrics"].get(args.metric)
        age = (_utc(m["observed_at"]) - _utc(m["published_at"])).total_seconds() / 3600
        code = None
        if not c:
            code = "no_exact_cut_score_record"
        elif abs(age - target) > tolerance:
            code = "outside_age_window"
        elif (type(v) not in (int, float) or not math.isfinite(v) or v < 0
              or (args.metric == "completion_rate" and v > 1)):
            code = "metric_missing_or_invalid"
        elif m.get("distribution") != "organic":
            code = "paid_or_unknown_distribution"
        elif not m.get("post_url"):
            code = "exact_post_url_unverified"
        if code:
            if c and type(v) in (int, float) and math.isfinite(v):
                contextual.append({"clip_id": m["clip_id"], "platform": m["platform"],
                                  "metric_source": m["metric_source"], "post_url": m["post_url"],
                                  "exclusion": code, "age_hours": round(age, 3), "metric_value": v,
                                  "distribution": m.get("distribution", "unknown"),
                                  **{model: c[model].get("score") if c[model]["status"] == "reviewed"
                                     else None for model in MODELS}})
            exclusions[code] = exclusions.get(code, 0) + 1
            continue
        cut = (m["clip_id"], m["sha256"])
        platform = (m["platform"], m["metric_source"], m["account"])
        if not all(isinstance(value, str) and value.strip() for value in (*platform, m["post_url"])):
            raise ValueError("metrics require a source, account and exact post URL")
        seen = groups.setdefault(platform, {})
        entry = {"clip_id": cut[0], "sha256": cut[1], "post_url": m["post_url"],
                 "age_hours": round(age, 3), "metric_value": v,
                 "observed_at": m["observed_at"]}
        for model in MODELS:
            item = c[model]
            value = item.get("score")
            entry[model] = (value if item["status"] == "reviewed" and _score_value(value) else None)
        # Same cut repeated on a channel: keep its first publication so no post is
        # selected for performing better. For that post use snapshot closest to target.
        tie = (_utc(m["published_at"]), m["post_url"], abs(age - target), _utc(m["observed_at"]))
        if cut not in seen or tie < seen[cut][0]:
            seen[cut] = (tie, entry)
    result = []
    for (platform, source, account), group in sorted(groups.items()):
        cohort = [entry for _, entry in group.values()]
        paired = [r for r in cohort if all(r[model] is not None for model in MODELS)]
        result.append({"platform": platform, "metric_source": source, "account": account,
                       "matched_cuts": len(cohort), "paired_cuts": len(paired),
                       "per_model_counts": {model: sum(r[model] is not None for r in cohort)
                                            for model in MODELS},
                       "paired_spearman": {model: _rho(paired, model) for model in MODELS},
                       "rows": cohort})
    _save(args.output, {"schema_version": 1, "metric": args.metric,
                        "target_age_hours": target, "tolerance_hours": tolerance,
                        "scope": "descriptive only; no causal claims; fewer than five paired cuts is insufficient",
                        "groups": result, "excluded_observations": exclusions,
                        "context_only_observations_no_ranking": contextual})


def cli(args):
    try:
        (score if args.benchmark_command == "score" else report)(args)
    except (KeyError, TypeError, OSError, ValueError) as exc:
        # Never print remote payloads or credentials; cap input validation errors.
        import sys
        print(f"Benchmark failed: {type(exc).__name__}; verify manifest, runtime and output inputs.",
              file=sys.stderr)
        return 2
    return 0
