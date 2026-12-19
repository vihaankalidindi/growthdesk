import tempfile
import unittest
import ssl
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path
from urllib.error import URLError
from growthdesk.brokers import AlpacaAdapter, BrokerAudit, BrokerError, BrokerSecrets, FidelityReadOnlyAdapter, IBKRPaperAdapter
from growthdesk.gate import GateEvidence
from growthdesk.risk import RiskDecision


class FakeSecrets:
    def get(self, service):
        return "dummy-secret"


class BrokerTests(unittest.TestCase):
    def test_alpaca_distinguishes_rejected_keys_from_tls_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            audit = BrokerAudit(Path(directory) / "audit.sqlite")
            try:
                rejected = AlpacaAdapter(paper=True, audit=audit, secrets=FakeSecrets(),
                                         transport=lambda *_: (401, {}))
                with self.assertRaisesRegex(BrokerError, "keys were rejected.*HTTP 401"):
                    rejected.account()
                def tls_failure(*_):
                    raise URLError(ssl.SSLCertVerificationError("certificate verify failed"))
                offline = AlpacaAdapter(paper=True, audit=audit, secrets=FakeSecrets(),
                                        transport=tls_failure)
                with self.assertRaisesRegex(BrokerError, "TLS certificate verification failed"):
                    offline.latest_iex_quote("SPY")
                self.assertIn("TLS certificate verification failed", audit.export_csv())
            finally:
                audit.close()

    def test_native_keychain_handoff_is_memory_only_and_replaces_old_values(self):
        secrets = BrokerSecrets(fallback=FakeSecrets())
        self.assertEqual(secrets.get("GrowthDesk.AlpacaPaper.Key"), "dummy-secret")
        self.assertEqual(secrets.replace({"GrowthDesk.AlpacaPaper.Key": "sample-paper-id"}),
                         ["GrowthDesk.AlpacaPaper.Key"])
        self.assertEqual(secrets.get("GrowthDesk.AlpacaPaper.Key"), "sample-paper-id")
        with self.assertRaisesRegex(BrokerError, "Save GrowthDesk.AlpacaPaper.Secret"):
            secrets.get("GrowthDesk.AlpacaPaper.Secret")
        secrets.replace({})
        self.assertEqual(secrets.available(), [])
        with self.assertRaisesRegex(BrokerError, "Invalid Keychain handoff"):
            secrets.replace({"unapproved": "sample"})

    def test_alpaca_history_omits_incomplete_current_day(self):
        class DuringSession(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 12, 1, 11, 0, tzinfo=tz)

        with tempfile.TemporaryDirectory() as directory:
            bars = [{"t": (date(2026, 11, 30) - timedelta(days=299-index)).isoformat() + "T09:00:00Z",
                     "o": 100.0, "h": 101.0, "l": 99.0, "c": 100.5, "v": 2_000_000}
                    for index in range(300)]
            bars.append({**bars[-1], "t": "2026-12-01T09:00:00Z"})
            audit = BrokerAudit(Path(directory) / "audit.sqlite")
            try:
                adapter = AlpacaAdapter(paper=True, audit=audit, secrets=FakeSecrets(),
                                        transport=lambda *_: (200, {"bars": bars}))
                with patch("growthdesk.brokers.datetime", DuringSession):
                    result = adapter.historical_iex_bars("SPY")
                self.assertEqual(result[-1].date, "2026-11-30")
                self.assertEqual(len(result), 300)
            finally:
                audit.close()

    def test_alpaca_free_daily_history_uses_iex_and_adjustments(self):
        with tempfile.TemporaryDirectory() as directory:
            urls = []
            bars = [{"t": (date(2016, 1, 1) + timedelta(days=index)).isoformat() + "T09:00:00Z",
                     "o": 100.0, "h": 101.0, "l": 99.0, "c": 100.5, "v": 2_000_000}
                    for index in range(300)]
            def transport(method, url, headers, payload):
                urls.append(url)
                return 200, {"bars": bars, "next_page_token": None}
            audit = BrokerAudit(Path(directory) / "audit.sqlite")
            try:
                adapter = AlpacaAdapter(paper=True, audit=audit, secrets=FakeSecrets(), transport=transport)
                result = adapter.historical_iex_bars("SPY")
                self.assertEqual(len(result), 300)
                self.assertEqual(result[0].date, "2016-01-01")
                self.assertIn("data.alpaca.markets/v2/stocks/SPY/bars?", urls[0])
                self.assertIn("feed=iex", urls[0])
                self.assertIn("adjustment=all", urls[0])
                self.assertIn("timeframe=1Day", urls[0])
            finally:
                audit.close()

    def test_alpaca_paper_and_live_are_separate_and_live_gate_blocks(self):
        with tempfile.TemporaryDirectory() as directory:
            calls = []
            def transport(method, url, headers, payload):
                calls.append((method, url, payload))
                return 200, {"id": "paper-order"}
            audit = BrokerAudit(Path(directory) / "audit.sqlite")
            risk = RiskDecision(True, 10, ())
            paper = AlpacaAdapter(paper=True, audit=audit, secrets=FakeSecrets(), transport=transport)
            result = paper.submit_long_bracket(symbol="SPY", units=5, limit=100, stop=95,
                                               target=110, client_id="test-once", risk=risk, approved=True)
            self.assertEqual(result["id"], "paper-order")
            self.assertIn("paper-api.alpaca.markets", calls[0][1])
            live = AlpacaAdapter(paper=False, audit=audit, secrets=FakeSecrets(), transport=transport)
            with self.assertRaisesRegex(BrokerError, "Live trading locked"):
                live.submit_long_bracket(symbol="SPY", units=5, limit=100, stop=95,
                                         target=110, client_id="test-live", risk=risk,
                                         approved=True, gate=GateEvidence())
            self.assertEqual(len(calls), 1)
            audit.close()

    def test_post_failure_is_not_retried_blindly(self):
        with tempfile.TemporaryDirectory() as directory:
            calls = []
            def transport(method, url, headers, payload):
                calls.append((method, url))
                return 503 if method == "POST" else 404, {}
            audit = BrokerAudit(Path(directory) / "audit.sqlite")
            paper = AlpacaAdapter(paper=True, audit=audit, secrets=FakeSecrets(), transport=transport)
            with self.assertRaisesRegex(BrokerError, "Order status unknown"):
                paper.submit_long_bracket(symbol="SPY", units=1, limit=100, stop=95,
                                          target=110, client_id="retry-check",
                                          risk=RiskDecision(True, 1, ()), approved=True)
            self.assertEqual(sum(method == "POST" for method, _ in calls), 1)
            audit.close()

    def test_ibkr_adapter_requires_paper_account_and_does_not_auto_confirm(self):
        with tempfile.TemporaryDirectory() as directory:
            audit = BrokerAudit(Path(directory) / "audit.sqlite")
            with self.assertRaises(BrokerError):
                IBKRPaperAdapter(audit, "U123")
            def transport(method, url, payload):
                if method == "GET":
                    return 200, {"accounts": ["DU123"]}
                return 200, [{"id": "reply-1", "message": ["Confirm this order"]}]
            adapter = IBKRPaperAdapter(audit, "DU123", transport=transport)
            with self.assertRaisesRegex(BrokerError, "requested an additional confirmation"):
                adapter.submit_bracket(conid=123, symbol="SPY", units=1, limit=100,
                                       stop=95, target=110, client_id="paper-1",
                                       risk=RiskDecision(True, 1, ()), approved=True)
            audit.close()

    def test_fidelity_adapter_exposes_no_order_submission(self):
        with tempfile.TemporaryDirectory() as directory:
            audit = BrokerAudit(Path(directory) / "audit.sqlite")
            adapter = FidelityReadOnlyAdapter(audit, secrets=FakeSecrets())
            self.assertFalse(hasattr(adapter, "submit_long_bracket"))
            audit.close()

    def test_fidelity_account_filter_uses_approved_connection_id(self):
        with tempfile.TemporaryDirectory() as directory:
            audit = BrokerAudit(Path(directory) / "audit.sqlite")
            client = SimpleNamespace(
                connections=SimpleNamespace(list_brokerage_authorizations=lambda **_: SimpleNamespace(body=[
                    {"id": "fid-1", "brokerage": {"slug": "FIDELITY"}, "disabled": False},
                    {"id": "other", "brokerage": {"slug": "ALPACA"}, "disabled": False}])),
                account_information=SimpleNamespace(list_all_user_accounts=lambda **_: SimpleNamespace(body={
                    "results": [{"id": "f", "kind": "investment", "connection_id": "fid-1"},
                                {"id": "a", "kind": "investment", "connection_id": "other"}]})))
            adapter = FidelityReadOnlyAdapter(audit, secrets=FakeSecrets())
            with patch.object(adapter, "_client", return_value=client):
                self.assertEqual([item["id"] for item in adapter.account()["accounts"]], ["f"])
            audit.close()


if __name__ == "__main__":
    unittest.main()
