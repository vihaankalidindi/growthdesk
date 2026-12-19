import json
import tempfile
import threading
import unittest
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from unittest.mock import patch
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from http.server import HTTPServer
from growthdesk.server import Handler, Service
from growthdesk.data import Bar
from growthdesk.brokers import BrokerError
from growthdesk.risk import RiskDecision


class ServerTests(unittest.TestCase):
    def test_order_page_check_is_read_only_and_explains_missing_history(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            service = Service(root / "data", root / "reports", Path(__file__).parent)
            try:
                with patch("growthdesk.server.AlpacaAdapter") as broker:
                    result = service.order_check()
                    broker.assert_not_called()
                self.assertFalse(result["can_request_proposal"])
                self.assertIn("Generate fetches it", " ".join(result["reasons"]))
                self.assertEqual(service.settings.proposals(), [])
            finally:
                service.close()

    def test_stock_comparison_uses_common_paths_and_keeps_holdings_out_of_model(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            service = Service(root / "data", root / "reports", Path(__file__).parent)
            try:
                start = datetime.now(ZoneInfo("America/New_York")).date() - timedelta(days=449)
                bars = [Bar((start + timedelta(days=index)).isoformat(),
                            100 + index * 0.02, 101 + index * 0.02,
                            99 + index * 0.02, 100 + index * 0.02,
                            2_000_000) for index in range(450)]
                for symbol in ("SPY", "QQQ", "AAPL", "MSFT"):
                    service.market.put(symbol, bars, "local test history")
                service.settings.update("stock_watchlist", ["AAPL", "MSFT"])
                service.settings.add_manual_holding("AAPL", "1.234567", "03.01.2020")
                service.settings.update("manual_cash", 321.45)
                service.settings.update("manual_portfolio_complete", True)
                with patch("growthdesk.server.fetch_yahoo") as yahoo, \
                     patch("growthdesk.server.AlpacaAdapter") as alpaca:
                    comparison = service.compare_stock_watchlist()["comparison"]
                    yahoo.assert_not_called()
                    alpaca.assert_not_called()
                self.assertEqual(comparison["paths"], 500)
                self.assertEqual(comparison["options"]["AAPL"], comparison["options"]["MSFT"])
                self.assertEqual(set(comparison["risk_first_ranking"]), {"AAPL", "MSFT"})
                self.assertIn(comparison["risk_first_choice"], {"cash", "AAPL", "MSFT"})
                risk = service.manual_holdings_risk()
                self.assertTrue(risk["complete_estimate"])
                self.assertTrue(risk["positions"][0]["over_position_limit"])
                preview = service.prepare_ollama_share(["stocks", "results"])["preview"]
                encoded = json.dumps(preview)
                self.assertNotIn("1.234567", encoded)
                self.assertNotIn("321.45", encoded)
                self.assertNotIn("2020-03-01", encoded)
                self.assertNotIn("forward_paper", encoded)
                self.assertNotIn("live_gate", encoded)
                self.assertNotIn("manual_holdings", encoded)
            finally:
                service.close()

    def test_paper_connection_checks_account_and_market_data_without_order(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            service = Service(root / "data", root / "reports", Path(__file__).parent)
            try:
                with patch("growthdesk.server.AlpacaAdapter") as adapter:
                    adapter.return_value.account.return_value = {"id": "paper"}
                    adapter.return_value.latest_iex_quote.side_effect = BrokerError(
                        "Alpaca market data is unreachable (DNS lookup failed)")
                    result = service.paper_connection_status()
                    self.assertTrue(result["checks"]["account"]["connected"])
                    self.assertFalse(result["checks"]["market_data"]["connected"])
                    adapter.return_value.submit_long_bracket.assert_not_called()
            finally:
                service.close()

    def test_historical_scenario_uses_cached_bars_without_live_connection(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            service = Service(root / "data", root / "reports", Path(__file__).parent)
            bars = [Bar((date(2023, 1, 1) + timedelta(days=index)).isoformat(),
                        100, 101, 99, 100 + index * 0.01, 2_000_000)
                    for index in range(450)]
            try:
                for symbol in ("SPY", "QQQ", "AAPL"):
                    service.market.put(symbol, bars, "cached adjusted history")
                with patch("growthdesk.server.fetch_yahoo") as yahoo, \
                     patch("growthdesk.server.AlpacaAdapter") as alpaca:
                    report = service.run_scenario("AAPL")
                    self.assertEqual(report["paths"], 500)
                    self.assertEqual(report["data_provider"]["AAPL"], "cached adjusted history")
                    yahoo.assert_not_called()
                    alpaca.assert_not_called()
            finally:
                service.close()

    def test_scenario_fallback_fetches_only_missing_ticker(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            service = Service(root / "data", root / "reports", Path(__file__).parent)
            bars = [Bar((date(2023, 1, 1) + timedelta(days=index)).isoformat(),
                        100, 101, 99, 100 + index * 0.01, 2_000_000)
                    for index in range(450)]
            try:
                for symbol in ("SPY", "QQQ"):
                    service.market.put(symbol, bars, "cached adjusted history")
                with patch("growthdesk.server.fetch_yahoo", side_effect=ValueError("Yahoo offline")) as yahoo, \
                     patch("growthdesk.server.AlpacaAdapter") as alpaca:
                    alpaca.return_value.historical_iex_bars.return_value = bars
                    report = service.run_scenario("AAPL")
                    self.assertEqual(report["paths"], 500)
                    yahoo.assert_called_once_with("AAPL")
                    alpaca.return_value.historical_iex_bars.assert_called_once_with("AAPL")
                    self.assertIn("Alpaca IEX", report["data_provider"]["AAPL"])
            finally:
                service.close()

    def test_yahoo_failure_falls_back_to_free_alpaca_history(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            service = Service(root / "data", root / "reports", Path(__file__).parent)
            bars = [Bar((date(2016, 1, 1) + timedelta(days=index)).isoformat(),
                        100, 101, 99, 100, 2_000_000) for index in range(300)]
            try:
                with patch("growthdesk.server.load_universe",
                           side_effect=ValueError("Yahoo history for SPY is unavailable")), \
                     patch("growthdesk.server.AlpacaAdapter") as adapter:
                    adapter.return_value.historical_iex_bars.return_value = bars
                    histories = service._market_histories(["SPY", "QQQ"])
                    self.assertEqual(len(histories["QQQ"]), 300)
                    self.assertEqual(adapter.return_value.historical_iex_bars.call_count, 2)
                    self.assertIn("Alpaca IEX", service.market.source("SPY")[0])
                    self.assertIn("market_fallback", service.settings.export_events())
            finally:
                service.close()

    def test_failed_fallback_explains_paper_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            service = Service(root / "data", root / "reports", Path(__file__).parent)
            try:
                with patch("growthdesk.server.load_universe",
                           side_effect=ValueError("Yahoo history for SPY is unavailable")), \
                     patch("growthdesk.server.AlpacaAdapter") as adapter:
                    adapter.return_value.historical_iex_bars.side_effect = BrokerError(
                        "Add GrowthDesk.AlpacaPaper.Key to macOS Keychain before connecting")
                    with self.assertRaisesRegex(ValueError, "Check the paper key ID, secret"):
                        service._market_histories(["SPY", "QQQ"])
            finally:
                service.close()

    def test_closed_session_blocks_before_loading_prices(self):
        class AfterHours(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 12, 1, 17, 0, tzinfo=tz)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            service = Service(root / "data", root / "reports", Path(__file__).parent)
            try:
                service.settings.paper_admitted.add("dual_momentum")
                with patch("growthdesk.server.datetime", AfterHours), \
                     patch("growthdesk.server.load_universe") as histories:
                    with self.assertRaisesRegex(ValueError, "open US trading session"):
                        service.propose_alpaca_order()
                    histories.assert_not_called()
            finally:
                service.close()

    def test_order_approval_is_single_use_and_rechecks_risk(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            service = Service(root / "data", root / "reports", Path(__file__).parent)
            submissions = []

            class FakeAdapter:
                def submit_long_bracket(self, **kwargs):
                    submissions.append(kwargs)
                    return {"id": "broker-1"}

            proposal = {"symbol": "SPY", "mode": "paper", "units": 4, "limit": 100.0,
                        "stop": 96.0, "target": 108.0, "signal_date": "2026-11-25",
                        "mid_price": 99.9, "strategy": "dual_momentum"}
            decision = RiskDecision(True, 4, (), 16.0, "ATR sized")
            with patch.object(service, "_alpaca_entry_context",
                              return_value=(FakeAdapter(), service.settings.get(), proposal, decision)) as context:
                pending = service.propose_alpaca_order()
                self.assertEqual(pending["status"], "pending manual approval")
                self.assertEqual(len(submissions), 0)
                self.assertEqual(service.approve_alpaca_order(pending["id"])["status"], "submitted")
                self.assertEqual(len(submissions), 1)
                self.assertEqual(context.call_count, 2)
                with self.assertRaisesRegex(ValueError, "already processed"):
                    service.approve_alpaca_order(pending["id"])
                with self.assertRaisesRegex(ValueError, "unresolved"):
                    service.propose_alpaca_order()
            service.close()

    def test_global_halt_blocks_both_modes_until_review(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            service = Service(root / "data", root / "reports", Path(__file__).parent)
            state = service.settings.risk_state("paper", "2026-11-25", 100, 100)
            state.halted, state.halt_reason = True, "Portfolio drawdown kill switch"
            service.settings.save_risk_state("paper", state)
            self.assertTrue(service.settings.risk_state("live", "2026-11-25", 100, 100).halted)
            self.assertTrue(service.settings.halt_status()["halted"])
            service.settings.review_and_resume("paper", 90, acknowledged=True)
            self.assertFalse(service.settings.halt_status()["halted"])
            service.close()

    def test_loopback_service_requires_token_and_audits_toggle(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            service = Service(root / "data", root / "reports", Path(__file__).parent)
            handler = type("TestHandler", (Handler,), {"service": service, "token": "x" * 40})
            server = HTTPServer(("127.0.0.1", 0), handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"
            try:
                with self.assertRaises(HTTPError) as unauthorized:
                    urlopen(base + "/settings")
                self.assertEqual(unauthorized.exception.code, 401)
                unauthorized.exception.close()
                request = Request(base + "/settings", headers={"Authorization": "Bearer " + "x" * 40})
                settings = json.load(urlopen(request))
                self.assertEqual(settings["mode"], "paper")
                request = Request(base + "/settings", method="POST",
                                  headers={"Authorization": "Bearer " + "x" * 40,
                                           "Content-Type": "application/json"},
                                  data=json.dumps({"path": "mode", "value": "live"}).encode())
                with self.assertRaises(HTTPError) as denied:
                    urlopen(request)
                with denied.exception as response:
                    self.assertEqual(response.code, 409)
                    blocked = json.load(response)
                    self.assertIn("60 distinct forward paper days", blocked["error"])
                    self.assertIn("Set live capital", blocked["error"])
                    self.assertEqual(blocked["settings"]["mode"], "paper")
                feed_request = Request(base + "/feeds", headers={"Authorization": "Bearer " + "x" * 40})
                self.assertEqual(len(json.load(urlopen(feed_request))["sources"]), 10)
                holding_request = Request(base + "/holdings/manual/add", method="POST",
                                          headers={"Authorization": "Bearer " + "x" * 40,
                                                   "Content-Type": "application/json"},
                                          data=json.dumps({"symbol": "AAPL", "quantity": "1.2",
                                                           "acquired_on": "01.02.2025"}).encode())
                self.assertEqual(json.load(urlopen(holding_request))["holding"]["quantity"], "1.2")
                private_request = Request(base + "/holdings/manual",
                                          headers={"Authorization": "Bearer " + "x" * 40})
                self.assertEqual(len(json.load(urlopen(private_request))["holdings"]), 1)
                with self.assertRaises(HTTPError) as private_unauthorized:
                    urlopen(base + "/holdings/manual")
                self.assertEqual(private_unauthorized.exception.code, 401)
                private_unauthorized.exception.close()
                prepare_request = Request(base + "/ollama/prepare", method="POST",
                                          headers={"Authorization": "Bearer " + "x" * 40,
                                                   "Content-Type": "application/json"},
                                          data=json.dumps({"sections": ["results"]}).encode())
                preview = json.load(urlopen(prepare_request))
                self.assertIn("results", preview["preview"])
                handoff = Request(base + "/broker/keys", method="POST",
                                  headers={"Authorization": "Bearer " + "x" * 40,
                                           "Content-Type": "application/json"},
                                  data=json.dumps({"values": {
                                      "GrowthDesk.AlpacaPaper.Key": "sample-paper-id"}}).encode())
                handoff_result = json.load(urlopen(handoff))
                self.assertEqual(handoff_result["available"], ["GrowthDesk.AlpacaPaper.Key"])
                self.assertNotIn("sample-paper-id", json.dumps(handoff_result))
                self.assertNotIn("sample-paper-id", service.settings.export_events())
                request = Request(base + "/settings", method="POST",
                                  headers={"Authorization": "Bearer " + "x" * 40,
                                           "Content-Type": "application/json"},
                                  data=json.dumps({"path": "paper_approval.etfs", "value": "auto"}).encode())
                self.assertTrue(json.load(urlopen(request))["applied"])
                self.assertIn("toggle_change", service.settings.export_events())
            finally:
                server.shutdown()
                thread.join(timeout=2)
                server.server_close()
                service.close()


if __name__ == "__main__":
    unittest.main()
