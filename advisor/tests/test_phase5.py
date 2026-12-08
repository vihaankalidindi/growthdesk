"""Decision reports, bounded learning, honest comparison, and weekly notes."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import httpx

from growthdesk_advisor.app import create_app
from growthdesk_advisor.benchmark import compare_static
from growthdesk_advisor.digest import build_digest, generate_digest_if_due
from growthdesk_advisor.learning import learned_profile
from growthdesk_advisor.monitor import Monitor
from growthdesk_advisor.store import PortfolioStore


PROFILE = {"risk_comfort": "medium", "horizon_years": 10, "growth_goal": "Grow over time",
           "max_position_pct": "10", "max_sector_pct": "25"}


def quote(ticker: str, prices: list[int] | None = None) -> dict:
    now = datetime.now(timezone.utc)
    prices = prices or [100] * 8
    bars = [{"date": (now - timedelta(days=len(prices) - index - 1)).date().isoformat(),
             "close": str(price)} for index, price in enumerate(prices)]
    return {"ticker": ticker, "provider": "fixture", "price": str(prices[-1]),
            "previous_close": str(prices[-2]), "as_of": now.isoformat(),
            "is_real_time": True, "sector": "Technology", "bars": bars,
            "headlines": [], "earnings_date": None}


class FixtureMarket:
    name = "fixture"

    async def fetch(self, ticker: str) -> dict:
        return quote(ticker)


class FixtureNotifier:
    def __init__(self):
        self.calls = []

    async def send(self, channel):
        self.calls.append(channel)
        return channel


class BenchmarkTests(unittest.TestCase):
    def test_static_basket_underperformance_is_labeled_and_aligned(self):
        now = datetime.now(timezone.utc)
        market = {ticker: {"payload": payload, "fetched_at": now.isoformat()}
                  for ticker, payload in (("AAPL", quote("AAPL")),
                                          ("SPY", quote("SPY", [100, 101, 102, 103, 104, 105, 106, 107])))}
        result = compare_static([{"ticker": "AAPL", "shares": "1"}], "100", market, now)
        self.assertTrue(result["available"])
        self.assertTrue(result["windows"]["1w"]["underperformed_spy"])
        self.assertEqual(result["windows"]["1w"]["portfolio_price_return_pct"], "0.00")
        self.assertIn("not measure actual portfolio returns", result["label"])

    def test_missing_or_old_history_disables_comparison(self):
        now = datetime.now(timezone.utc)
        holdings = [{"ticker": "AAPL", "shares": "1"}]
        market = {"AAPL": {"payload": quote("AAPL"), "fetched_at": now.isoformat()},
                  "SPY": {"payload": quote("SPY"), "fetched_at": now.isoformat()}}
        self.assertFalse(compare_static(holdings, "0", {"AAPL": market["AAPL"]}, now)["available"])
        market["SPY"]["payload"]["bars"] = [
            {"date": "2020-01-01", "close": "100"} for _ in range(8)]
        result = compare_static(holdings, "0", market, now)
        self.assertFalse(result["available"])
        self.assertIn("old", result["reason"])


class LearningTests(unittest.TestCase):
    def test_only_repeated_explicit_choices_nudge_ordering(self):
        rows = [{"response": "done", "choice_kind": "position", "choice_action": "trim",
                 "sector": "Technology", "reason": None, "suggested_value": "25"} for _ in range(3)]
        first = learned_profile(rows[:2], "low")
        self.assertEqual(first["score_factors"]["position"], "1.00")
        third = learned_profile(rows, "low")
        self.assertEqual(third["score_factors"]["position"], "1.10")
        self.assertEqual(third["declared_risk"], "low")
        self.assertEqual(third["typical_suggested_trim_value"], "25.00")
        self.assertEqual(third["preferred_sectors"], [])


class Phase5APITests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.app = create_app(Path(self.temp.name) / "portfolio.sqlite",
                              allowed_hosts={"testserver"}, provider=FixtureMarket(),
                              notifier=FixtureNotifier())
        self.db = self.app.state.store
        self.headers = {"X-CSRF-Token": self.app.state.csrf}
        self.db.save_profile(PROFILE)
        self.db.add_holding({"ticker": "AAPL", "shares": "2", "cost_basis": "80"})
        self.db.save_portfolio_meta("0", True)
        self.db.save_market("AAPL", quote("AAPL"))

    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),
                                        base_url="http://testserver")

    async def asyncTearDown(self):
        await self.client.aclose()

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    async def test_decision_api_records_one_report_per_pick_and_reset_clears_it(self):
        self.assertEqual((await self.client.post("/api/advisor/generate", headers=self.headers)).status_code, 200)
        state = (await self.client.get("/api/state")).json()
        run = state["advisor_run_id"]
        self.assertIsNotNone(run)
        body = {"run_id": run, "response": "done", "reason": "taxes"}
        self.assertEqual((await self.client.post("/api/advisor/decision", json=body)).status_code, 403)
        recorded = await self.client.post("/api/advisor/decision", json=body, headers=self.headers)
        self.assertEqual(recorded.status_code, 200)
        self.assertIn("not a verified trade", recorded.json()["message"])
        self.assertEqual((await self.client.get("/api/state")).json()["learning"]["counted_decisions"], 1)
        body["response"] = "dismiss"
        self.assertEqual((await self.client.post("/api/advisor/decision", json=body,
                                                 headers=self.headers)).status_code, 200)
        self.assertEqual(len(self.db.decisions()), 1)
        self.assertEqual(self.db.decisions()[0]["response"], "dismiss")
        self.assertEqual((await self.client.post("/api/learning/reset", json={"confirm": True},
                                                 headers=self.headers)).status_code, 200)
        self.assertEqual(self.db.decisions(), [])

    async def test_changed_pick_rejects_old_decision(self):
        await self.client.post("/api/advisor/generate", headers=self.headers)
        run = (await self.client.get("/api/state")).json()["advisor_run_id"]
        self.db.save_profile({**PROFILE, "max_position_pct": "20"})
        response = await self.client.post("/api/advisor/decision", json={
            "run_id": run, "response": "done"}, headers=self.headers)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.db.decisions(), [])

    async def test_digest_generation_from_cache_and_background_opt_in(self):
        before = (await self.client.get("/api/state")).json()
        self.assertIsNone(before["weekly_digest"])
        await generate_digest_if_due(self.db)
        self.assertIsNone(self.db.weekly_digest())
        self.db.save_market("SPY", quote("SPY", [100, 101, 102, 103, 104, 105, 106, 107]))
        result = await self.client.post("/api/digest/generate", headers=self.headers)
        self.assertEqual(result.status_code, 200)
        text = result.json()["digest"]["payload"]["text"]
        self.assertLess(len(text.split()), 200)
        self.assertIn("not your actual return", text)
        self.assertIn("Upcoming earnings dates are unavailable", text)
        self.assertIn("No verified news headlines", text)
        saved = self.db.weekly_digest()["created_at"]
        self.db.save_monitor_settings({**self.db.monitor_settings(), "enabled": True})
        await generate_digest_if_due(self.db)
        self.assertEqual(self.db.weekly_digest()["created_at"], saved)


class ReminderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.db = PortfolioStore(Path(self.temp.name) / "portfolio.sqlite")
        self.notifier = FixtureNotifier()
        self.monitor = Monitor(self.db, FixtureMarket(), self.notifier)
        self.market_hour = datetime(2026, 12, 8, 17, tzinfo=timezone.utc)
        self.db.save_decision({"run_id": "a" * 64, "choice_action": "hold",
                               "choice_kind": "hold", "ticker": None, "sector": None,
                               "suggested_value": None, "response": "remind", "reason": None,
                               "recorded_at": (self.market_hour - timedelta(days=1)).isoformat(),
                               "remind_at": (self.market_hour - timedelta(minutes=1)).isoformat()})

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    async def test_reminder_is_opt_in_generic_and_sent_only_once(self):
        self.assertFalse((await self.monitor.run_once(now=self.market_hour))["sent"])
        self.assertEqual(self.notifier.calls, [])
        self.db.save_monitor_settings({**self.db.monitor_settings(), "enabled": True})
        first = await self.monitor.run_once(now=self.market_hour)
        self.assertTrue(first["sent"])
        self.assertEqual(first["outcome"], "One review reminder sent")
        self.assertEqual(self.notifier.calls, ["local"])
        self.assertEqual(self.db.due_reminders(self.market_hour.isoformat()), [])
        await self.monitor.run_once(now=self.market_hour)
        self.assertEqual(self.notifier.calls, ["local"])


class DigestTests(unittest.TestCase):
    def test_old_quote_is_not_described_as_a_current_day_move(self):
        now = datetime.now(timezone.utc)
        analysis = {"positions": [{"ticker": "AAPL", "day_change_pct": "5",
                                    "data_status": "delayed", "as_of": now.isoformat()}],
                    "signals": [], "last_refresh": None}
        result = build_digest(analysis, {"windows": {}}, [], now)
        self.assertIn("No current one-day move", result["text"])
        self.assertNotIn("largest currently fetched", result["text"])


if __name__ == "__main__":
    unittest.main()
