"""Fixture-based data, risk checks, stale-data behavior, and refresh flow."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import httpx

from growthdesk_advisor.analysis import analyze, daily_review_due
from growthdesk_advisor.app import create_app
from growthdesk_advisor.market import MarketDataError, NasdaqWithYahooFallback, trailing_distribution_yield
from growthdesk_advisor.refresh import refresh_due


NOW = datetime(2026, 12, 8, 17, 0, tzinfo=timezone.utc)


def quote(ticker: str, price: str, sector: str = "Technology", *, as_of: datetime = NOW) -> dict:
    first = datetime(2026, 7, 1, tzinfo=timezone.utc)
    bars = [{"date": (first + timedelta(days=day)).date().isoformat(),
             "close": str(90 + day / 10)} for day in range(80)]
    return {"ticker": ticker, "provider": "fixture", "asset_type": "stock", "price": price,
            "previous_close": "100", "as_of": as_of.isoformat(), "is_real_time": True,
            "sector": sector, "dividend_yield_pct": "1.2", "analyst_target": None,
            "earnings_date": None, "headlines": [], "bars": bars}


def cache(payload: dict, *, fetched: datetime = NOW, error: str | None = None) -> dict:
    return {"payload": payload, "fetched_at": fetched.isoformat(), "last_error": error, "error_at": None}


PROFILE = {"risk_comfort": "medium", "horizon_years": 10, "growth_goal": "Long-term growth",
           "max_position_pct": "60", "max_sector_pct": "75"}
HOLDINGS = [{"ticker": "AAPL", "shares": "2", "cost_basis": "80"},
            {"ticker": "MSFT", "shares": "1", "cost_basis": None}]


class AnalysisTests(unittest.TestCase):
    def test_trailing_distribution_is_labeled_history_not_forward_yield(self):
        events = {"dividends": {"a": {"date": int((NOW - timedelta(days=200)).timestamp()), "amount": 0.25},
                                "b": {"date": int((NOW - timedelta(days=20)).timestamp()), "amount": 0.25},
                                "old": {"date": int((NOW - timedelta(days=400)).timestamp()), "amount": 9}}}
        self.assertEqual(trailing_distribution_yield(events, "25", NOW.date()), "2.00")

    def test_value_weights_cost_gain_and_concentration_with_evidence(self):
        market = {"AAPL": cache(quote("AAPL", "120")),
                  "MSFT": cache(quote("MSFT", "60"))}
        result = analyze(HOLDINGS, market, PROFILE, NOW)
        self.assertEqual(result["portfolio_value"], "300")
        self.assertEqual(result["positions"][0]["weight_pct"], "80.00")
        self.assertEqual(result["positions"][0]["gain_dollars"], "80")
        self.assertEqual(result["positions"][0]["gain_pct"], "50.00")
        self.assertIsNone(result["positions"][1]["gain_dollars"])
        self.assertEqual(result["sector_weights_pct"], {"Technology": "100.00"})
        self.assertIsNone(result["top_pick"])
        self.assertEqual({s["kind"] for s in result["signals"]},
                         {"large_price_move", "position_concentration", "sector_concentration"})
        self.assertEqual(result["lookback"]["trading_days"], 80)
        self.assertIn("excludes trades", result["lookback"]["label"])

    def test_missing_quote_blocks_full_value_weights_and_sector_checks(self):
        result = analyze(HOLDINGS, {"AAPL": cache(quote("AAPL", "120"))}, PROFILE, NOW)
        self.assertIsNone(result["portfolio_value"])
        self.assertEqual(result["priced_subtotal"], "240")
        self.assertIsNone(result["positions"][0]["weight_pct"])
        self.assertFalse(result["sector_complete"])
        self.assertEqual(result["unavailable_tickers"], ["MSFT"])
        self.assertEqual(result["signals"][0]["kind"], "large_price_move")
        self.assertIsNone(result["lookback"])

    def test_stale_or_failed_data_cannot_create_price_move_trigger(self):
        market = {"AAPL": cache(quote("AAPL", "120"), error="Source unavailable")}
        result = analyze(HOLDINGS[:1], market, PROFILE, NOW)
        self.assertEqual(result["delayed_tickers"], ["AAPL"])
        self.assertNotIn("large_price_move", [s["kind"] for s in result["signals"]])

    def test_etf_without_a_single_sector_does_not_block_stock_sector_checks(self):
        etf = {**quote("SCHD", "80", sector=None), "asset_type": "etf"}
        market = {"AAPL": cache(quote("AAPL", "120")), "SCHD": cache(etf)}
        holdings = [{"ticker": "AAPL", "shares": "1", "cost_basis": None},
                    {"ticker": "SCHD", "shares": "1", "cost_basis": None}]
        result = analyze(holdings, market, PROFILE, NOW)
        self.assertTrue(result["sector_complete"])
        self.assertEqual(result["sector_weights_pct"], {"Technology": "60.00"})
        self.assertEqual(result["positions"][1]["asset_type"], "etf")
        self.assertIn("ETF constituent exposure is not measured", result["sector_scope_note"])

    def test_upcoming_earnings_and_recent_headline_are_facts_not_trades(self):
        payload = quote("AAPL", "100")
        payload["earnings_date"] = "2026-12-10"
        payload["headlines"] = [{"title": "Company announces product", "published_at": NOW.isoformat()}]
        result = analyze(HOLDINGS[:1], {"AAPL": cache(payload)}, None, NOW)
        self.assertEqual({item["kind"] for item in result["signals"]},
                         {"earnings_soon", "recent_headline"})
        self.assertIsNone(result["top_pick"])

    def test_daily_review_due_uses_last_refresh_day(self):
        self.assertTrue(daily_review_due(None, NOW))
        self.assertTrue(daily_review_due(NOW - timedelta(days=1), NOW))
        self.assertFalse(daily_review_due(NOW - timedelta(minutes=5), NOW))


class FixtureProvider:
    name = "fixture"

    def __init__(self):
        self.fail = False
        self.calls = []

    async def fetch(self, ticker: str) -> dict:
        self.calls.append(ticker)
        if self.fail:
            raise MarketDataError("Source temporarily unavailable")
        return quote(ticker, "120")


class RefreshTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.provider = FixtureProvider()
        self.app = create_app(Path(self.temp.name) / "portfolio.sqlite",
                              allowed_hosts={"testserver"}, provider=self.provider)
        self.headers = {"X-CSRF-Token": self.app.state.csrf}

    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),
                                        base_url="http://testserver")

    async def asyncTearDown(self):
        await self.client.aclose()

    def tearDown(self):
        self.app.state.store.close()
        self.temp.cleanup()

    async def test_explicit_refresh_rechecks_while_background_refresh_reuses_cache(self):
        await self.client.post("/api/holdings", json={"ticker": "AAPL", "shares": "1.2"},
                               headers=self.headers)
        before = (await self.client.get("/api/state")).json()
        self.assertIsNone(before["analysis"]["portfolio_value"])
        self.assertEqual((await self.client.post("/api/market/refresh")).status_code, 403)
        response = await self.client.post("/api/market/refresh", headers=self.headers)
        self.assertEqual(response.json()["refreshed"], 1)
        self.assertEqual((await self.client.get("/api/state")).json()["analysis"]["portfolio_value"], "144.0")
        self.assertEqual((await self.client.post("/api/market/refresh", headers=self.headers)).json()["refreshed"], 1)
        self.assertEqual(self.provider.calls, ["AAPL", "AAPL"])
        self.assertEqual((await refresh_due(self.app.state.store, self.provider))["already_cached"], 1)
        self.assertEqual(self.provider.calls, ["AAPL", "AAPL"])

    async def test_failed_refresh_keeps_dated_quote_and_reports_failure(self):
        await self.client.post("/api/holdings", json={"ticker": "AAPL", "shares": "1"},
                               headers=self.headers)
        await self.client.post("/api/market/refresh", headers=self.headers)
        old = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        with self.app.state.store.db:
            self.app.state.store.db.execute("UPDATE market_cache SET fetched_at=?", (old,))
        self.provider.fail = True
        response = await self.client.post("/api/market/refresh", headers=self.headers)
        self.assertEqual(response.json()["failed"], 1)
        state = (await self.client.get("/api/state")).json()["analysis"]
        self.assertEqual(state["portfolio_value"], "120")
        self.assertEqual(state["delayed_tickers"], ["AAPL"])
        self.assertEqual(state["positions"][0]["last_error"], "Source temporarily unavailable")

    async def test_nasdaq_failure_uses_dated_yahoo_fallback(self):
        class BrokenNasdaq:
            name = "nasdaq"

            async def fetch(self, ticker):
                raise MarketDataError("Nasdaq blocked this request")

        class YahooBackup:
            name = "yahoo"

            async def fetch(self, ticker):
                return {**quote(ticker, "120", as_of=datetime.now(timezone.utc)),
                        "provider": "yahoo", "is_real_time": False}

        provider = NasdaqWithYahooFallback(BrokenNasdaq(), YahooBackup())
        self.app.state.provider = provider
        await self.client.post("/api/holdings", json={"ticker": "AAPL", "shares": "1"},
                               headers=self.headers)
        result = (await self.client.post("/api/market/refresh", headers=self.headers)).json()
        self.assertEqual(result["fallback_tickers"], ["AAPL"])
        self.assertEqual(result["failed_tickers"], [])
        state = (await self.client.get("/api/state")).json()["analysis"]
        self.assertEqual(state["positions"][0]["provider"], "yahoo")
        self.assertIn("Yahoo daily data", state["positions"][0]["fallback_reason"])

    async def test_both_sources_unavailable_show_ticker_error(self):
        class BrokenSource:
            name = "nasdaq"

            async def fetch(self, ticker):
                raise MarketDataError("Provider unavailable")

        self.app.state.provider = NasdaqWithYahooFallback(BrokenSource(), BrokenSource())
        await self.client.post("/api/holdings", json={"ticker": "AAPL", "shares": "1"},
                               headers=self.headers)
        result = (await self.client.post("/api/market/refresh", headers=self.headers)).json()
        self.assertEqual(result["failed_tickers"], ["AAPL"])
        state = (await self.client.get("/api/state")).json()["analysis"]
        self.assertIsNone(state["portfolio_value"])
        self.assertIn("Nasdaq and Yahoo were unavailable", state["positions"][0]["last_error"])
        self.assertIsNotNone(state["last_attempt"])
        self.assertIsNone(state["last_refresh"])

    async def test_stale_nasdaq_quote_uses_yahoo_and_valid_primary_survives_yahoo_outage(self):
        class Primary:
            name = "nasdaq"
            timestamp = datetime.now(timezone.utc) - timedelta(days=8)

            async def fetch(self, ticker):
                return {**quote(ticker, "125", as_of=self.timestamp), "provider": self.name}

        class Fallback:
            name = "yahoo"
            calls = 0

            async def fetch(self, ticker):
                self.calls += 1
                if self.calls > 1:
                    raise MarketDataError("Yahoo is down")
                return {**quote(ticker, "120", as_of=datetime.now(timezone.utc)),
                        "provider": self.name, "is_real_time": False}

        primary, fallback = Primary(), Fallback()
        provider = NasdaqWithYahooFallback(primary, fallback)
        result = await provider.fetch("AAPL")
        self.assertEqual(result["provider"], "yahoo")
        self.assertFalse(result["is_real_time"])
        primary.timestamp = datetime.now(timezone.utc)
        self.assertEqual((await provider.fetch("AAPL"))["provider"], "nasdaq")
        self.assertEqual(fallback.calls, 1)


if __name__ == "__main__":
    unittest.main()
