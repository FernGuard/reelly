from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from reelly.content_forecast import grade, lock, _digest


class ForecastTest(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.clip = self.root / "cut.mp4"
        self.clip.write_bytes(b"approved export")
        self.card = self.root / "forecast.json"
        self.at = datetime(2026, 11, 25, tzinfo=timezone.utc)
        self.k = {"platform":"youtube", "account":"owned-1", "format":"Shorts 10-20s",
                  "metric_source":"Studio organic average percentage viewed", "metric":"avg_percent_viewed",
                  "age_hours":24}
        self.plan = dict(self.k, clip_id="v1", hypothesis="Larger action improves retention",
                         dimensions={"hook":4, "readability":3, "payoff":3, "audio_captions":4, "cta":2},
                         chance_to_beat_baseline=.7)
        self.baseline = [self.obs(30+i, self.at-timedelta(days=i+2), f"{i:064x}", str(i))
                         for i in range(10)]

    def obs(self, value, published, sha, url):
        return dict(self.k, scope="owned", distribution="organic", value=value,
                    published_at=published.isoformat(), observed_at=(published+timedelta(days=1)).isoformat(),
                    post_url=f"https://example.org/{url}", asset_sha256=sha)

    def runlock(self, baseline):
        with patch("reelly.content_forecast._now", return_value=self.at.isoformat()):
            lock(self.plan, self.clip, baseline, self.card)
        return json.loads(self.card.read_text())

    def test_lock_forecast_and_grade_only_exact_asset(self):
        c = self.runlock(self.baseline)
        self.assertEqual(c["entry"]["content_score"],83.75)
        self.assertEqual(c["entry"]["median_to_beat"],34.5)
        t = self.at+timedelta(hours=1)
        output = grade([c], [self.obs(70,t,"f"*64,"bad"), self.obs(45,t,_digest(self.clip),"ok")])
        r = output["groups"][0]
        self.assertEqual(r["n"],1)
        self.assertAlmostEqual(r["brier"],.09)
        self.assertEqual(r["status"],"exploratory")
        with self.assertRaises(FileExistsError):
            self.runlock(self.baseline)

    def test_cold_start_and_duplicate_baseline(self):
        dups = self.baseline[:9] + [dict(self.baseline[0], post_url="https://example.org/dupe")]
        c = self.runlock(dups)
        self.assertIsNone(c["entry"]["median_to_beat"])
        self.assertEqual(grade([c], [])["skipped"], {"cold_start": 1})

    def test_reject_tampering_and_late_forecast(self):
        c = self.runlock(self.baseline)
        o = self.obs(45,self.at,_digest(self.clip),"late")
        self.assertEqual(grade([c],[dict(o,observed_at=self.at.isoformat())])["skipped"], {"already_published_when_locked": 1})
        c["entry"]["chance_to_beat_baseline"] = 1.
        with self.assertRaises(ValueError):
            grade([c],[o])

    def test_skip_paid_wrong_age_or_source(self):
        c = self.runlock(self.baseline)
        o = self.obs(45,self.at+timedelta(hours=1),_digest(self.clip),"example")
        cases = [dict(o,distribution="unknown"),dict(o,observed_at=self.at.isoformat()),
                 dict(o,metric_source="different denominator")]
        self.assertEqual(grade([c],cases)["skipped"], {"no_matching_verified_snapshot": 1})


    def test_first_eligible_repost_and_nearest_snapshot_set_baseline(self):
        first = self.baseline[0]
        newer = self.obs(80, self.at-timedelta(hours=40), first["asset_sha256"], "repost")
        less_exact = dict(first, value=90,
                          observed_at=(datetime.fromisoformat(first["observed_at"])+timedelta(hours=1)).isoformat())
        c = self.runlock([newer, less_exact, *self.baseline])
        rows = [o for o in c["entry"]["baseline"] if o["asset_sha256"] == first["asset_sha256"]]
        self.assertEqual([(x["value"],x["post_url"]) for x in rows], [(30,first["post_url"])])
        self.assertEqual(c["entry"]["median_to_beat"], 34.5)

    def test_grade_uses_coverage_when_platform_data_lags(self):
        c = self.runlock(self.baseline)
        start = self.at + timedelta(hours=1)
        early = dict(self.obs(40, start, _digest(self.clip), "cut"),
                     metric_through_at=(start+timedelta(hours=10)).isoformat())
        self.assertEqual(grade([c],[early])["skipped"], {"no_matching_verified_snapshot":1})
        late_read = dict(early, observed_at=(start+timedelta(days=3)).isoformat(),
                         metric_through_at=(start+timedelta(hours=24)).isoformat())
        matched = grade([c], [late_read])["groups"][0]["rows"][0]
        self.assertEqual((matched["observed_age_hours"], matched["metric_age_hours"]), (72.,24.))
