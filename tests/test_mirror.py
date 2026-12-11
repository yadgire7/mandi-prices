"""Tests for the cloud mirror fallback (mandi/mirror.py, pipeline sources).

No network: the mirror client takes a fake fetch, like mandi.api.Client.
"""
import datetime as dt
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mandi import mirror, pipeline  # noqa: E402
from mandi.api import ApiError  # noqa: E402
from mandi.config import load_config  # noqa: E402

CFG = load_config(ROOT / "config.yaml")
TODAY = dt.date(2026, 12, 11)


def mirror_row(day="2026-12-10", commodity="Onion", modal=2400):
    return {"id": 1, "state": "Maharashtra", "district": "Nashik",
            "market": "Lasalgaon(Vinchur)", "commodity": commodity,
            "variety": "Red", "grade": "Local", "arrival_date": day,
            "min_price": 900, "max_price": 3000, "modal_price": modal,
            "fetched_at": "2026-12-10T17:45:38+00:00"}


def fake_fetch(rows_by_commodity, calls=None):
    def fetch(url):
        if calls is not None:
            calls.append(url)
        for commodity, rows in rows_by_commodity.items():
            if f"commodity={commodity.replace(' ', '+')}" in url or \
                    f"commodity={commodity}" in url:
                return 200, json.dumps({"success": True, "data": rows}).encode()
        return 200, json.dumps({"success": True, "data": []}).encode()
    return fetch


class MirrorClientTests(unittest.TestCase):
    def test_normalizes_rows_to_pipeline_shape(self):
        client = mirror.MirrorClient(fetch=fake_fetch({"Onion": [mirror_row()]}),
                                     sleep=lambda s: None, pause=0)
        rows = client.records("Maharashtra", ["Onion"], [dt.date(2026, 12, 10)])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["arrival_date"], "10/12/2026")
        self.assertEqual(rows[0]["modal_price"], "2400")
        self.assertEqual(rows[0]["market"], "Lasalgaon(Vinchur)")

    def test_one_request_per_commodity_per_day(self):
        calls = []
        client = mirror.MirrorClient(fetch=fake_fetch({}, calls),
                                     sleep=lambda s: None, pause=0)
        client.records("Maharashtra", ["Onion", "Cotton"],
                       [TODAY, TODAY - dt.timedelta(days=1)])
        self.assertEqual(len(calls), 4)
        self.assertTrue(all("state=Maharashtra" in u for u in calls))
        self.assertTrue(any("date=2026-12-11" in u for u in calls))

    def test_cap_hit_is_recorded_as_truncation(self):
        rows = [mirror_row() for _ in range(mirror.CAP)]
        client = mirror.MirrorClient(fetch=fake_fetch({"Onion": rows}),
                                     sleep=lambda s: None, pause=0)
        client.records("Maharashtra", ["Onion"], [TODAY])
        self.assertEqual(client.truncated, ["Onion 2026-12-11"])

    def test_http_error_raises_api_error_after_retries(self):
        client = mirror.MirrorClient(fetch=lambda url: (503, b"down"),
                                     sleep=lambda s: None, pause=0)
        with self.assertRaises(ApiError):
            client.records("Maharashtra", ["Onion"], [TODAY])
        self.assertEqual(client.requests, mirror.RETRIES + 1)


class MirrorSourceTests(unittest.TestCase):
    def source(self, rows, truncated=()):
        class FakeClient:
            def __init__(self):
                self.truncated = list(truncated)

            def records(self, state, commodities, days):
                return rows
        return pipeline.mirror_source(FakeClient(), CFG)

    def test_thin_answer_fails(self):
        with self.assertRaises(ApiError) as ctx:
            self.source([mirror.normalize(mirror_row())])(TODAY)
        self.assertIn("thin", str(ctx.exception))

    def test_truncated_answer_fails(self):
        rows = [mirror.normalize(mirror_row()) for _ in range(60)]
        with self.assertRaises(ApiError) as ctx:
            self.source(rows, truncated=["Onion 2026-12-11"])(TODAY)
        self.assertIn("truncated", str(ctx.exception))

    def test_healthy_answer_passes(self):
        rows = [mirror.normalize(mirror_row()) for _ in range(60)]
        self.assertEqual(len(self.source(rows)(TODAY)), 60)


class ChainedSourceTests(unittest.TestCase):
    def test_primary_success_never_touches_fallback(self):
        notes = []
        src = pipeline.chained_source(lambda today: ["official"],
                                      lambda today: self.fail("fallback called"),
                                      notes)
        self.assertEqual(src(TODAY), ["official"])
        self.assertEqual(notes, [])

    def test_fallback_is_used_and_announced(self):
        notes = []

        def primary(today):
            raise ApiError("network error: connection refused", None)

        src = pipeline.chained_source(primary, lambda today: ["mirror"], notes)
        self.assertEqual(src(TODAY), ["mirror"])
        self.assertEqual(len(notes), 1)
        self.assertIn("mirror", notes[0])

    def test_both_failing_reports_both_reasons(self):
        def primary(today):
            raise ApiError("official down", None)

        def fallback(today):
            raise ApiError("mirror down", None)

        with self.assertRaises(ApiError) as ctx:
            pipeline.chained_source(primary, fallback, [])(TODAY)
        self.assertIn("official down", str(ctx.exception))
        self.assertIn("mirror down", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()


class ConciseSummaryTests(unittest.TestCase):
    def test_short_dated_headline_only(self):
        from mandi import summary
        records = [
            {"state": "Maharashtra", "district": "Akola", "market": "APMC Akola",
             "commodity": "Cotton", "variety": "Desi", "grade": "Local",
             "arrival_date": "10/12/2026", "min_price": "9179",
             "max_price": "9550", "modal_price": "9425"},
            {"state": "Maharashtra", "district": "Akola", "market": "APMC Akola",
             "commodity": "Garlic", "variety": "Other", "grade": "Local",
             "arrival_date": "10/12/2026", "min_price": "1",
             "max_price": "2", "modal_price": "2"},
            {"state": "Maharashtra", "district": "Nashik", "market": "APMC Lasalgaon",
             "commodity": "Onion", "variety": "Red", "grade": "Local",
             "arrival_date": "01/12/2026", "min_price": "1",
             "max_price": "2", "modal_price": "2"},
        ]
        text = summary.concise_summary(records, CFG, TODAY)
        self.assertIn("10/12/2026", text)
        self.assertIn("9425", text)
        self.assertNotIn("Garlic", text)       # not a headline crop
        self.assertNotIn("01/12/2026", text)   # stale never shown
        self.assertLessEqual(len(text.splitlines()), summary.MAX_LINES + 3)
