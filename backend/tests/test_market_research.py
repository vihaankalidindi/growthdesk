"""Provider timestamps, portfolio consent, and non-executable action reviews."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from growthdesk.market_research import MarketResearch, _annual_eps, _parse_chart
from growthdesk.server import Service


NOW = datetime(2026, 12, 2, 19, 30, tzinfo=timezone.utc)


def chart(symbol="SCHD", price=35.0, minutes_old=2):
    stamp = int((NOW - timedelta(minutes=minutes_old)).timestamp())
    return {"chart": {"result": [{
        "meta": {"symbol": symbol, "currency": "USD", "instrumentType": "ETF",
                 "regularMarketPrice": price, "regularMarketTime": stamp},
        "events": {"dividends": {
            "a": {"date": int((NOW - timedelta(days=90)).timestamp()), "amount": 0.3},
            "b": {"date": int((NOW - timedelta(days=180)).timestamp()), "amount": 0.3},
            "old": {"date": int((NOW - timedelta(days=500)).timestamp()), "amount": 2.0}}}
    }]}}


class MarketResearchTests(unittest.TestCase):
    def test_dated_raw_quote_and_real_distributions(self):
        item = _parse_chart("SCHD", chart(), NOW)
        self.assertEqual(item["price"], 35.0)
        self.assertTrue(item["quote_fresh"])
        self.assertEqual(item["distribution_12m_per_share"], 0.6)
        self.assertAlmostEqual(item["distribution_yield_12m"], 0.6 / 35, places=5)
        self.assertNotIn("payout_ratio", item)
        self.assertFalse(_parse_chart("SCHD", chart(minutes_old=30), NOW)["quote_fresh"])

    def test_sec_filed_fiscal_eps_is_labeled_not_forecast(self):
        facts = {"facts": {"us-gaap": {"EarningsPerShareDiluted": {"units": {
            "USD/shares": [
                {"start": "2025-10-01", "end": "2026-09-30", "filed": "2026-11-02",
                 "form": "10-K", "fp": "FY", "val": 8.5},
                {"start": "2026-10-01", "end": "2027-09-30", "filed": "2027-11-02",
                 "form": "10-K", "fp": "FY", "val": 99.0},
            ]}}}}}
        eps = _annual_eps(facts, NOW)
        self.assertEqual(eps["diluted_eps_fiscal_year"], 8.5)
        self.assertEqual(eps["eps_period_end"], "2026-09-30")

    def test_failed_quote_is_a_real_issue_not_a_fabricated_number(self):
        def unavailable(*args, **kwargs):
            raise ValueError("provider down")

        item = MarketResearch(fetch_json=unavailable).one("AAPL", now=NOW)
        self.assertIsNone(item["price"])
        self.assertFalse(item["quote_fresh"])
        self.assertIn("provider down", item["issue"])

    def test_private_portfolio_requires_preview_and_blocks_unvalidated_buys(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            service = Service(root / "data", root / "reports", Path(__file__).parent)

            class FakeResearch:
                def one(self, symbol):
                    return {"symbol": symbol, "security_type": "EQUITY", "price": 100.0,
                            "quote_as_of": datetime.now(timezone.utc).isoformat(),
                            "quote_provider": "test quote", "quote_fresh": True}

            service.market_research_provider = FakeResearch()
            try:
                service.settings.add_manual_holding("AAPL", "1", "01.01.2026")
                service.settings.update("manual_cash", 100.0)
                service.settings.update("manual_portfolio_complete", True)
                public = service.refresh_market_research()
                self.assertEqual(public["actions"][0]["status"], "Review trim")
                self.assertEqual(public["actions"][0]["suggested_shares"], "0.8")
                self.assertNotIn("manual_lots", str(public))
                with self.assertRaisesRegex(ValueError, "valid"):
                    service.prepare_ollama_share(["account_password"])
                service.settings.update("stock_watchlist", ["MSFT"])
                public_only = service.prepare_ollama_share(["market"])["preview"]["market"]
                self.assertEqual(list(public_only["facts"]), ["MSFT"])
                self.assertNotIn("AAPL", str(public_only))
                private = service.prepare_ollama_share(["portfolio"])["preview"]["portfolio"]
                self.assertEqual(private["manual_lots"][0]["quantity"], "1")
                self.assertEqual(private["available_cash"], 100.0)
                self.assertEqual(private["deterministic_action_review"][0]["status"], "Review trim")
                self.assertNotIn("account_id", str(private).lower())
                self.assertNotIn("secret", str(private).lower())
            finally:
                service.close()


if __name__ == "__main__":
    unittest.main()
