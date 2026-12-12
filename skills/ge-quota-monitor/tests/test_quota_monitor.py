"""Offline unit tests for ge-quota-monitor."""

from __future__ import annotations

import pathlib
import sys
import unittest

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import quota_monitor  # noqa: E402


class QuotaMonitorTests(unittest.TestCase):
    def test_status_ok_warning_exhausted(self) -> None:
        base_now = 1_700_000_000
        wstart = base_now - 3600

        def _series(val: int, is_usage: bool = False) -> dict:
            labels = {"regional_location": "global", "limit_name": "WeeklyPool"}
            if is_usage:
                labels["window_start_time"] = str(wstart)
            return {
                "timeSeries": [
                    {
                        "metric": {"labels": labels},
                        "points": [{"value": {"int64Value": str(val)}, "interval": {"endTime": "2026-12-12T00:00:00Z"}}],
                    }
                ]
            }

        ok = quota_monitor.evaluate_quota_series("p1", "global", "enterprise_standard", _series(500, True), _series(1000), now_epoch=base_now)
        self.assertEqual(ok["status"], "OK")
        self.assertEqual(ok["utilization_pct"], 50.0)
        self.assertEqual(ok["remaining_wtus"], 500)

        warn = quota_monitor.evaluate_quota_series("p1", "global", "enterprise_standard", _series(850, True), _series(1000), now_epoch=base_now)
        self.assertEqual(warn["status"], "WARNING")

        exh = quota_monitor.evaluate_quota_series("p1", "global", "enterprise_standard", _series(1000, True), _series(1000), now_epoch=base_now)
        self.assertEqual(exh["status"], "EXHAUSTED")
        self.assertEqual(exh["remaining_wtus"], 0)

    def test_status_expired_unlimited_no_data(self) -> None:
        base_now = 1_700_700_000
        old_start = base_now - 700_000
        expired = quota_monitor.evaluate_quota_series(
            "p1",
            "global",
            "enterprise_standard",
            {"timeSeries": [{"metric": {"labels": {"window_start_time": str(old_start)}}, "points": [{"value": {"int64Value": "400"}}]}]},
            {"timeSeries": [{"metric": {"labels": {}}, "points": [{"value": {"int64Value": "1000"}}]}]},
            now_epoch=base_now,
        )
        self.assertEqual(expired["status"], "RESET / IDLE")
        self.assertTrue(expired["window_expired"])
        self.assertEqual(expired["used_wtus"], 0)

        unlim = quota_monitor.evaluate_quota_series(
            "p1",
            "global",
            "consumption_only",
            {},
            {"timeSeries": [{"metric": {"labels": {}}, "points": [{"value": {"int64Value": "-1"}}]}]},
            now_epoch=base_now,
        )
        self.assertEqual(unlim["status"], "UNLIMITED")

        nodata = quota_monitor.evaluate_quota_series("p1", "global", "business", {}, {}, now_epoch=base_now)
        self.assertEqual(nodata["status"], "NO LIMIT DATA")


if __name__ == "__main__":
    unittest.main()
