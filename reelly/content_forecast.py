"""Lock own-clip creative hypotheses and grade only prospectively matched posts."""

import hashlib
import json
import math
import os
from pathlib import Path
import re
from statistics import mean, median, correlation
from tempfile import NamedTemporaryFile
from urllib.parse import urlparse

from .social_benchmark import _digest, _now, _ranks, _utc

WEIGHTS = {"hook": 30, "readability": 25, "payoff": 20, "audio_captions": 15, "cta": 10}
RUBRIC = "patolli-creative-v1"
METRICS = {"avg_percent_viewed", "avg_watch_seconds", "completion_rate"}
WINDOWS = {24: 2, 72: 3, 168: 6}
MIN_HISTORY = 10


def _canonical(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _seal(data):
    return hashlib.sha256(_canonical(data)).hexdigest()


def _json(path):
    return json.loads(path.read_text())


def _new(path, data):
    """Atomic exclusive creation. A local seal detects edits, not a hostile clock."""
    with NamedTemporaryFile(dir=path.parent, prefix=".reelly-forecast-", mode="wb", delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(_canonical(data) + b"\n")
            f.flush()
            f.close()
            os.link(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def _word(value):
    return isinstance(value, str) and bool(value.strip())


def _number(n):
    return type(n) in (float, int) and math.isfinite(n)


def _url(value):
    u = urlparse(value)
    return u.scheme == "https" and bool(u.hostname) and not (u.username or u.password)


def _hash(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[a-f0-9]{64}", value))


def _metric(m, value):
    return (_number(value) and value >= 0 and (m != "completion_rate" or value <= 1))


def _keys(row):
    return tuple(row[k] for k in ("platform", "account", "format", "metric_source", "metric", "age_hours"))


def _match(row, keys):
    "Check native own-channel facts against the precommitted metric definition."
    if _keys(row) != keys or row.get("distribution") != "organic" or row.get("scope") != "owned":
        return None
    url, sha = row.get("post_url"), row.get("asset_sha256")
    start, captured = _utc(row["published_at"]), _utc(row["observed_at"])
    explicit_coverage = row.get("metric_through_at")
    coverage = _utc(explicit_coverage) if explicit_coverage else captured
    age = (coverage - start).total_seconds() / 3600
    value = row["value"]
    if (not _url(url or "") or not _hash(sha) or not _metric(keys[4], value)
            or coverage > captured or abs(age - keys[5]) > WINDOWS[keys[5]]):
        return None
    return (start, captured, age, value, url, sha, coverage.isoformat() if explicit_coverage else None)


def lock(plan, clip_path, baseline, out):
    # Whitelist exportable fields; never preserve arbitrary API credentials/metadata.
    if not _word(plan["hypothesis"]) or not _word(plan["clip_id"]):
        raise ValueError("hypothesis and clip ID required")
    context_fields = {"game", "campaign", "hypothesis_id", "planned_slot", "caption_version", "control_cut"}
    context = plan.get("context", {})
    if not isinstance(context, dict) or set(context) - context_fields or any(not _word(v) for v in context.values()):
        raise ValueError("invalid forecast context")
    dims = plan["dimensions"]
    if set(dims) != set(WEIGHTS) or any(type(v) is not int or not 0 <= v <= 4 for v in dims.values()):
        raise ValueError("all rubric dimensions must be integers 0–4")
    keys = _keys(plan)
    if not all(_word(x) for x in keys[:4]) or keys[4] not in METRICS or keys[5] not in WINDOWS:
        raise ValueError("invalid forecast definition")
    p = plan.get("chance_to_beat_baseline")
    if p is not None and (not _number(p) or not 0 <= p <= 1):
        raise ValueError("probability is a fraction")
    at = _now()
    locked = _utc(at)
    if not clip_path.is_file() or clip_path.suffix.lower() != ".mp4":
        raise ValueError("a local MP4 final export is required")
    sha = _digest(clip_path)
    # Use the nearest eligible snapshot for each URL, the first eligible
    # publication for each asset, and finally the latest 10 distinct cuts.
    by_url = {}
    for row in baseline:
        obs = _match(row, keys)
        if not obs or obs[1] > locked or obs[5] == sha:
            continue
        offset = abs(obs[2] - keys[5])
        if obs[4] not in by_url or offset < abs(by_url[obs[4]][2] - keys[5]):
            by_url[obs[4]] = obs
    by_asset = {}
    for obs in sorted(by_url.values(), key=lambda o: (o[0], o[4])):
        by_asset.setdefault(obs[5], obs)
    recent = sorted(by_asset.values(), key=lambda o: (o[0], o[4]), reverse=True)
    cohort = [dict(published_at=obs[0].isoformat(), observed_at=obs[1].isoformat(),
                   metric_through_at=obs[6], metric_age_hours=round(obs[2], 4),
                   value=obs[3], post_url=obs[4], asset_sha256=obs[5])
              for obs in recent[:MIN_HISTORY]]
    target = median(o["value"] for o in cohort) if len(cohort) == MIN_HISTORY else None
    recipe = dict(zip(("platform", "account", "format", "metric_source", "metric", "age_hours"), keys))
    entry = dict(schema_version=1, rubric=RUBRIC, clip_id=plan["clip_id"], asset_sha256=sha,
                 locked_at=at, hypothesis=plan["hypothesis"], context=context, dimensions=dims,
                 content_score=sum(dims[k] * WEIGHTS[k] for k in WEIGHTS)/4,
                 forecast=recipe, baseline=cohort, median_to_beat=target,
                 chance_to_beat_baseline=p if target is not None else None,
                 status="locked" if target is not None else "cold_start")
    if target is not None and p is None:
        raise ValueError("prospective probability required after cold start")
    _new(out, {"entry": entry, "sha256": _seal(entry)})


def grade(cards, outcomes):
    groups, skipped, seen = {}, {}, set()
    for card in cards:
        c = card["entry"]
        if card["sha256"] != _seal(c) or c["rubric"] != RUBRIC:
            raise ValueError("invalid or edited forecast")
        k = _keys(c["forecast"])
        identity = (k, c["asset_sha256"])
        if identity in seen:
            raise ValueError("ambiguous revisions; supply one sealed card per delivered cut/channel/window")
        seen.add(identity)
        eligible = []
        locked = _utc(c["locked_at"])
        late = False
        for o in outcomes:
            if o.get("asset_sha256") != c["asset_sha256"]:
                continue
            if (o.get("platform") == k[0] and o.get("account") == k[1]
                    and o.get("scope") == "owned" and _url(o.get("post_url") or "")
                    and _utc(o["published_at"]) <= locked):
                late = True
            m = _match(o, k)
            if m and m[0] > locked:
                eligible.append(m)
        status = None
        if late:
            status = "already_published_when_locked"
        elif c["status"] == "cold_start":
            status = "cold_start"
        elif not eligible:
            status = "no_matching_verified_snapshot"
        if status:
            skipped[status] = skipped.get(status, 0) + 1
            continue
        m = min(eligible, key=lambda o: (o[0],o[4],abs(o[2]-k[5]),o[1]))
        actual = int(m[3] > c["median_to_beat"])
        groups.setdefault(k, []).append(dict(
            clip_id=c["clip_id"], asset_sha256=c["asset_sha256"], post_url=m[4],
            published_at=m[0].isoformat(), observed_at=m[1].isoformat(),
            observed_age_hours=round((m[1]-m[0]).total_seconds()/3600, 4),
            metric_through_at=m[6], metric_age_hours=round(m[2], 4), content_score=c["content_score"],
            probability=c["chance_to_beat_baseline"], threshold=c["median_to_beat"], observed=m[3],
            beat_baseline=actual, hypothesis=c["hypothesis"],
            squared_probability_error=(c["chance_to_beat_baseline"]-actual)**2))
    result = []
    for k, cohort in sorted(groups.items()):
        ps, ys = [r["probability"] for r in cohort], [r["beat_baseline"] for r in cohort]
        bounds = ((0,.25),(.25,.5),(.5,.75),(.75,1.01))
        bins = []
        for lo, hi in bounds:
            ids = [i for i,p in enumerate(ps) if lo <= p < hi]
            if ids:
                bins.append({"n":len(ids), "mean_prediction":mean(ps[i] for i in ids),
                             "observed_rate":mean(ys[i] for i in ids),
                             "interval_low":lo, "interval_high":min(hi,1)})
        scores = [r["content_score"] for r in cohort]
        actual_lift = [r["observed"] - r["threshold"] for r in cohort]
        rho = (correlation(_ranks(scores),_ranks(actual_lift))
               if len(cohort) >= MIN_HISTORY and len(set(scores)) > 1 and len(set(actual_lift)) > 1
               else None)
        result.append({"platform":k[0],"account":k[1],"format":k[2],"metric_source":k[3],
                       "metric":k[4],"age_hours":k[5],"n":len(cohort),
                       "status":"exploratory" if len(cohort)<30 else "ready_for_review_not_causal",
                       "brier":mean(r["squared_probability_error"] for r in cohort),
                       "constant_50_brier":0.25,"calibration":bins,
                       "content_score_vs_actual_lift_spearman":rho,"rows":cohort})
    return {"schema_version":1,"groups":result,"skipped":skipped}


def add_parser(sub):
    p = sub.add_parser("content-forecast", help="seal pre-post clip scores and grade against own native data")
    mode = p.add_subparsers(dest="forecast_command", required=True)
    cmd = mode.add_parser("lock")
    for name in ("plan", "video", "output"):
        cmd.add_argument(name,type=Path)
    cmd.add_argument("--own-history",type=Path,help="recorded prior outcomes; optional during cold start")
    cmd = mode.add_parser("grade")
    cmd.add_argument("outcomes",type=Path)
    cmd.add_argument("output",type=Path)
    cmd.add_argument("cards",type=Path,nargs="+")
    return p


def cli(args):
    try:
        if args.forecast_command == "lock":
            lock(_json(args.plan),args.video,_json(args.own_history) if args.own_history else [],args.output)
        else:
            _new(args.output,grade([_json(p) for p in args.cards],_json(args.outcomes)))
    except (KeyError, OSError, TypeError, ValueError):
        import sys
        print("Forecast not written: verify input, evidence, timestamp, and new output path.",file=sys.stderr)
        return 2
    return 0
