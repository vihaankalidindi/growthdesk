"""Monitor calendar, quiet hours, privacy, cooldowns and failure behavior."""
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import asyncio

import httpx

from growthdesk_advisor.app import create_app
from growthdesk_advisor.market import MarketDataError
from growthdesk_advisor.monitor import Monitor, in_quiet_hours, is_nyse_holiday, market_gate
from growthdesk_advisor.notify import ConfiguredNotifier, NotificationError, MESSAGE
from growthdesk_advisor.store import PortfolioStore


NOW = datetime(2026, 12, 8, 17, 0, tzinfo=timezone.utc)  # Tuesday noon Eastern
PROFILE = {"risk_comfort": "medium", "horizon_years": 10, "growth_goal": "Grow over time",
           "max_position_pct": "100", "max_sector_pct": "100"}


class FixtureMarket:
    name = "fixture"

    def __init__(self, fail=False):
        self.calls = 0
        self.fail = fail

    async def fetch(self, ticker):
        self.calls += 1
        if self.fail:
            raise MarketDataError("Provider unavailable")
        return {"ticker": ticker, "provider": self.name, "price": "100",
                "previous_close": "90", "as_of": NOW.isoformat(), "is_real_time": True,
                "sector": "Technology", "bars": [], "headlines": [], "earnings_date": None}


class FixtureNotifier:
    def __init__(self):
        self.calls = []

    async def send(self, channel):
        self.calls.append(channel)
        return channel


class CalendarTests(unittest.TestCase):
    def test_market_holidays_and_early_close(self):
        self.assertIsNone(market_gate(NOW))
        self.assertIn("weekend", market_gate(datetime(2026, 12, 12, 17, tzinfo=timezone.utc)))
        self.assertTrue(is_nyse_holiday(date(2026, 4, 3)))  # Good Friday
        self.assertIn("holiday", market_gate(datetime(2026, 12, 25, 17, tzinfo=timezone.utc)))
        self.assertIn("closed", market_gate(datetime(2026, 11, 27, 19, tzinfo=timezone.utc)))

    def test_quiet_hours_use_selected_timezone_and_wrap_midnight(self):
        settings = {"timezone": "America/Chicago", "quiet_start": "22:00", "quiet_end": "08:00"}
        self.assertFalse(in_quiet_hours(NOW, settings))
        self.assertTrue(in_quiet_hours(datetime(2026, 12, 8, 5, tzinfo=timezone.utc), settings))


class MonitorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.db = PortfolioStore(Path(self.temp.name) / "portfolio.sqlite")
        self.market = FixtureMarket()
        self.notifier = FixtureNotifier()
        self.monitor = Monitor(self.db, self.market, self.notifier)

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def enable(self, **changes):
        value = {**self.db.monitor_settings(), "enabled": True, **changes}
        self.db.save_monitor_settings(value)

    def portfolio(self, tickers=("AAPL",)):
        self.db.save_profile(PROFILE)
        for ticker in tickers:
            self.db.add_holding({"ticker": ticker, "shares": "1", "cost_basis": None})
        self.db.save_portfolio_meta("0", True)

    async def test_default_off_makes_no_market_request_or_notification(self):
        result = await self.monitor.run_once(now=NOW)
        self.assertEqual(result["outcome"], "Monitoring is off")
        self.assertEqual(self.market.calls, 0)
        self.assertEqual(self.notifier.calls, [])

    async def test_quiet_hours_and_closed_market_block_before_refresh(self):
        self.portfolio()
        self.enable(quiet_start="10:00", quiet_end="12:00")
        self.assertIn("Quiet", (await self.monitor.run_once(now=NOW))["outcome"])
        self.assertIn("weekend", (await self.monitor.run_once(
            now=datetime(2026, 12, 12, 17, tzinfo=timezone.utc)))["outcome"])
        self.assertEqual(self.market.calls, 0)

    async def test_same_event_is_sent_once_and_daily_cap_holds(self):
        self.portfolio(("AAPL", "MSFT"))
        self.enable(max_per_day=1)
        first = await self.monitor.run_once(now=NOW)
        self.assertTrue(first["sent"])
        second = await self.monitor.run_once(now=NOW)
        self.assertFalse(second["sent"])
        self.assertIn("limit", second["outcome"])
        self.assertEqual(self.notifier.calls, ["local"])
        self.assertEqual(len(self.db.recent_alerts("2026-12-08T00:00:00+00:00")), 1)

    async def test_one_holding_does_not_send_separate_sector_and_position_reminders(self):
        self.portfolio()
        self.db.save_profile({**PROFILE, "max_position_pct": "10", "max_sector_pct": "25"})
        self.enable(max_per_day=2)
        self.assertTrue((await self.monitor.run_once(now=NOW))["sent"])
        self.assertFalse((await self.monitor.run_once(now=NOW))["sent"])
        self.assertEqual(self.notifier.calls, ["local"])

    async def test_dedup_across_new_monitor_instance_and_resolved_episode(self):
        self.portfolio()
        self.enable()
        self.assertTrue((await self.monitor.run_once(now=NOW))["sent"])
        restarted = Monitor(self.db, self.market, self.notifier)
        self.assertFalse((await restarted.run_once(now=NOW))["sent"])
        self.assertEqual(self.notifier.calls, ["local"])
        self.assertEqual(self.db.sync_active_signals({"key"})["key"], 1)
        self.db.sync_active_signals(set())
        self.assertEqual(self.db.sync_active_signals({"key"})["key"], 2)

    async def test_provider_failure_is_visible_and_does_not_notify(self):
        self.portfolio()
        self.enable()
        self.market.fail = True
        result = await self.monitor.run_once(now=NOW)
        self.assertFalse(result["sent"])
        self.assertEqual(self.notifier.calls, [])
        self.assertIn("delayed", result["outcome"])
        self.assertEqual(self.db.monitor_status()["last_error"], "Market data provider failed")

    async def test_unexpected_notification_failure_is_visible(self):
        class BrokenNotifier:
            async def send(self, channel):
                raise RuntimeError("Secret or portfolio text must not be logged")

        self.portfolio()
        self.enable()
        broken = Monitor(self.db, self.market, BrokenNotifier())
        result = await broken.run_once(now=NOW)
        self.assertFalse(result["sent"])
        self.assertEqual(self.db.monitor_status()["last_error"], "RuntimeError")


class SettingsAPITests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.app = create_app(Path(self.temp.name) / "portfolio.sqlite", allowed_hosts={"testserver"},
                              provider=FixtureMarket(), notifier=FixtureNotifier())
        self.headers = {"X-CSRF-Token": self.app.state.csrf}

    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),
                                        base_url="http://testserver")

    async def asyncTearDown(self):
        await self.client.aclose()

    def tearDown(self):
        self.app.state.store.close()
        self.temp.cleanup()

    async def test_monitor_settings_persist_and_validate_timezone(self):
        value = {"enabled": True, "channel": "local", "timezone": "America/Chicago",
                 "quiet_start": "22:00", "quiet_end": "08:00", "max_per_day": 2,
                 "cooldown_hours": 24}
        self.assertEqual((await self.client.put("/api/monitor/settings", json=value)).status_code, 403)
        self.assertEqual((await self.client.put("/api/monitor/settings", json=value,
                                                headers=self.headers)).status_code, 200)
        state = (await self.client.get("/api/state")).json()
        self.assertTrue(state["monitor_settings"]["enabled"])
        self.assertFalse(state["monitor_process_running"])
        self.assertEqual((await self.client.put("/api/monitor/settings",
                                                json={**value, "timezone": "Made/Up"},
                                                headers=self.headers)).status_code, 422)

    async def test_scheduler_starts_without_monitoring_until_enabled(self):
        scheduled = create_app(Path(self.temp.name) / "scheduled.sqlite", allowed_hosts={"testserver"},
                               provider=FixtureMarket(), notifier=FixtureNotifier(), background_scheduler=True)
        try:
            async with scheduled.router.lifespan_context(scheduled):
                self.assertTrue(scheduled.state.scheduler_running)
                self.assertFalse(scheduled.state.store.monitor_settings()["enabled"])
                await asyncio.sleep(0.05)
            self.assertFalse(scheduled.state.scheduler_running)
        finally:
            scheduled.state.store.close()


class NotificationTests(unittest.IsolatedAsyncioTestCase):
    async def test_ntfy_message_contains_no_portfolio_details(self):
        requests = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(200, json={"id": "ok"})

        original = httpx.AsyncClient

        def client_factory(**kwargs):
            return original(transport=httpx.MockTransport(handler), **kwargs)

        notifier = ConfiguredNotifier({"GROWTHDESK_NTFY_TOPIC": "longrandomtopic123"})
        with patch("growthdesk_advisor.notify.httpx.AsyncClient", side_effect=client_factory):
            self.assertEqual(await notifier.send("ntfy"), "ntfy")
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].content.decode(), MESSAGE)
        self.assertNotIn("AAPL", requests[0].content.decode())
        self.assertNotIn("$", requests[0].content.decode())

    async def test_email_fallback_when_local_delivery_fails(self):
        class FailingLocal(ConfiguredNotifier):
            sent_email = False

            async def _local(self):
                raise NotificationError("Local unavailable")

            async def _email(self):
                self.sent_email = True

        env = {"GROWTHDESK_SMTP_HOST": "smtp.example.com", "GROWTHDESK_SMTP_USER": "me@example.com",
               "GROWTHDESK_SMTP_PASSWORD": "test", "GROWTHDESK_SMTP_TO": "me@example.com"}
        notifier = FailingLocal(env)
        self.assertEqual(await notifier.send("local"), "email fallback")
        self.assertTrue(notifier.sent_email)


if __name__ == "__main__":
    unittest.main()
