import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from growthdesk.settings import SettingsStore


class SettingsTests(unittest.TestCase):
    def test_every_change_or_block_is_logged_and_live_starts_locked(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SettingsStore(Path(directory) / "settings.sqlite", risk_tests_passed=True)
            applied, _, config = store.update("paper_approval.etfs", "auto")
            self.assertTrue(applied)
            self.assertEqual(config["paper_approval"]["etfs"], "auto")
            applied, _, config = store.update("assets.etfs", False)
            self.assertTrue(applied)
            self.assertFalse(config["risk"]["etfs_enabled"])
            applied, _, config = store.update("direction", "long_short")
            self.assertTrue(applied)
            self.assertTrue(config["risk"]["shorts_enabled"])
            blocked, reason, _ = store.update("mode", "live")
            self.assertFalse(blocked)
            self.assertIn("60 distinct", reason)
            blocked, _, config = store.update("strategies.quality_profitability", True)
            self.assertFalse(blocked)
            self.assertFalse(config["strategies"]["quality_profitability"])
            blocked, _, _ = store.update("risk.risk_per_trade", 0.02)
            self.assertFalse(blocked)
            csv = store.export_events()
            self.assertIn("toggle_change", csv)
            self.assertEqual(csv.count("toggle_block"), 3)
            store.close()

    def test_forward_marks_and_fills_are_distinct_and_historical_replay_excluded(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SettingsStore(Path(directory) / "settings.sqlite", risk_tests_passed=True)
            store.record_forward_mark("2026-11-26", 100_000, 500)
            store.record_forward_mark("2026-11-27", 100_100, 501)
            now = datetime.now(timezone.utc)
            store.put_proposal("broker-1", now.isoformat(),
                               (now + timedelta(minutes=10)).isoformat(), "paper", {"symbol": "SPY"})
            store.claim_proposal("broker-1")
            store.finish_proposal("broker-1", "submitted", {"approval": "manual"})
            store.record_forward_fill("broker-1", "2026-11-27", "etfs")
            store.record_forward_fill("broker-1", "2026-11-27", "etfs")
            store.record_forward_fill("external-order", "2026-11-27", "etfs")
            status = store.gate_status()
            self.assertEqual(status["paper_days"], 2)
            self.assertEqual(status["paper_trades"], 1)
            self.assertFalse(status["live_allowed"])
            summary = store.forward_summary()
            self.assertEqual(summary["date"], "2026-11-27")
            self.assertEqual(summary["week_fills"], 1)
            store.close()

    def test_live_manual_days_require_a_confirmed_manual_fill(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SettingsStore(Path(directory) / "settings.sqlite", risk_tests_passed=True)
            now = datetime.now(timezone.utc)
            store.put_proposal("growthdesk-test", now.isoformat(),
                               (now + timedelta(minutes=10)).isoformat(), "live", {"symbol": "SPY"})
            store.claim_proposal("growthdesk-test")
            store.finish_proposal("growthdesk-test", "submitted", {"approval": "manual"})
            store.record_live_manual_fill("growthdesk-test", "2026-11-27", "etfs")
            store.record_live_manual_fill("growthdesk-test", "2026-11-27", "etfs")
            store.record_live_manual_fill("someone-else", "2026-11-28", "etfs")
            self.assertEqual(store.evidence().manual_live_days["etfs"], 1)
            store.close()

    def test_performance_override_requires_a_current_report_view(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SettingsStore(Path(directory) / "settings.sqlite", risk_tests_passed=True)
            store.record_forward_mark("2026-11-26", 100_000, 500)
            applied, _, _ = store.update("paper_report_seen", True)
            self.assertFalse(applied)
            report = store.forward_report(mark_viewed=True)
            self.assertEqual(len(report["marks"]), 1)
            applied, _, _ = store.update("paper_report_seen", True)
            self.assertTrue(applied)
            applied, _, _ = store.update("performance_override", True)
            self.assertTrue(applied)
            store.record_forward_mark("2026-11-27", 99_000, 501)
            self.assertFalse(store.evidence().paper_report_seen)
            self.assertIn("performance", " ".join(store.gate_status()["reasons"]).lower())
            store.close()


if __name__ == "__main__":
    unittest.main()
