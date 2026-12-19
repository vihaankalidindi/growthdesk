"""Exercise the order routes with broker response fixtures and no real account."""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from zoneinfo import ZoneInfo

from growthdesk.brokers import AlpacaAdapter, BrokerError, FidelityReadOnlyAdapter, IBKRPaperAdapter, OrderRejected
from growthdesk.data import Bar
from growthdesk.legacy import stop_legacy
from growthdesk.server import Service


class SessionTime(datetime):
    shift = 0

    @classmethod
    def now(cls, tz=None):
        time = datetime(2026, 12, 11, 15, 30, tzinfo=timezone.utc) + timedelta(minutes=cls.shift)
        return time.astimezone(tz) if tz is not None else time.replace(tzinfo=None)


def history():
    sessions = []
    day = date(2026, 12, 10)
    while len(sessions) < 310:
        if day.weekday() < 5:
            sessions.append(day.isoformat())
        day -= timedelta(days=1)
    dates = list(reversed(sessions))
    return {symbol: [Bar(day, 100 + index * drift, 101 + index * drift, 99 + index * drift,
                         100 + index * drift, 2_000_000) for index, day in enumerate(dates)]
            for symbol, drift in (("SPY", 0.03), ("QQQ", 0.05))}


class Keys:
    def get(self, name):
        return "testing-only"


class OrderFlowTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.service = Service(root / "data", root / "reports", Path(__file__).parent)
        self.addCleanup(self.service.close)
        self.store = self.service.settings
        self.store.paper_admitted = {"dual_momentum", "etf_trend"}
        self.enterContext(patch("growthdesk.server.datetime", SessionTime))
        self.enterContext(patch("growthdesk.settings.datetime", SessionTime))
        self.tape = history()
        self.enterContext(patch.object(self.service, "_market_histories", return_value=self.tape))

    def alpaca(self):
        self.sent, self.orders = [], []
        self.account_equity = 100_000
        self.quote_stamp = SessionTime.now(timezone.utc)
        self.rejected = False
        self.auth_error = False

        def transport(method, url, _headers, payload):
            if self.auth_error:
                return 401, {}
            if url.endswith("/v2/account"):
                return 200, {"id": "alpaca-paper-fixture", "equity": self.account_equity, "cash": 100_000,
                             "last_equity": 100_000}
            if url.endswith("/v2/clock"):
                return 200, {"is_open": True, "timestamp": SessionTime.now(timezone.utc).isoformat()}
            if url.endswith("/v2/positions"):
                return 200, []
            if "quotes/latest" in url:
                return 200, {"quote": {"bp": 115.43, "ap": 115.47, "t": self.quote_stamp.isoformat()}}
            if "/calendar?" in url:
                return 200, [{"date": day, "open": "09:30", "close": "16:00"}
                             for day in ("2026-12-10", "2026-12-11")]
            if "status=open" in url:
                return 200, [item for item in self.orders if item["status"] in {"new", "partially_filled"}]
            if "status=all" in url:
                return 200, self.orders
            if method == "POST" and url.endswith("/v2/orders"):
                self.sent.append(payload)
                if self.rejected:
                    return 422, {}
                order = {"id": "broker-1", "client_order_id": payload["client_order_id"],
                         "status": "new", "filled_qty": "0"}
                self.orders.append(order)
                return 201, order
            if "by_client_order_id" in url:
                return 404, {}
            self.fail((method, url))
        adapter = AlpacaAdapter(paper=True, audit=self.service.audit, secrets=Keys(), transport=transport)
        self.enterContext(patch.object(self.service, "_alpaca", return_value=adapter))
        return adapter

    def ibkr(self):
        self.sent, self.orders = [], []
        self.quote_stamp = SessionTime.now(timezone.utc)
        self.availability = "RpB"
        self.rate_attempts = 0
        self.reject_ibkr = False
        self.store.update("broker", "ibkr")
        self.store.update("ibkr_paper_account_id", "DU123")

        def transport(method, url, payload):
            path = url.split("/v1/api")[-1]
            if path == "/iserver/accounts":
                return 200, {"accounts": ["U456", "DU123"], "selectedAccount": "DU123"}
            if path == "/portfolio/DU123/summary":
                return 200, {"netliquidation": {"amount": 100_000, "currency": "USD"},
                             "totalcashvalue": {"amount": 100_000, "currency": "USD"}}
            if path == "/portfolio/DU123/positions/0":
                return 200, []
            if path == "/iserver/account/orders":
                return 200, {"orders": self.orders}
            if path.startswith("/trsrv/stocks?"):
                self.rate_attempts += 1
                if self.rate_attempts == 1:
                    return 429, {}
                return 200, {"QQQ": [{"name": "INVESCO QQQ TRUST", "assetClass": "STK",
                                      "contracts": [{"conid": 123, "exchange": "NASDAQ", "isUS": True}]}]}
            if path.startswith("/trsrv/secdef/schedule?"):
                return 200, [{"exchange": "NASDAQ", "timezone": "America/New_York",
                              "schedules": [{"tradingScheduleDate": "20261211", "sessions": [
                                  {"prop": "LIQUID", "openingTime": "0930", "closingTime": "1600"}]}]}]
            if path.startswith("/iserver/marketdata/snapshot?"):
                return 200, [{"conid": 123, "84": "115.43", "86": "115.47", "6509": self.availability,
                              "_updated": self.quote_stamp.timestamp() * 1000}]
            if method == "POST" and path == "/iserver/account/DU123/orders":
                self.sent.append(payload)
                if self.reject_ibkr:
                    return 200, {"error": "Paper account cannot accept the order"}
                parent = payload["orders"][0]
                self.orders.append({"acct": "DU123", "orderId": 111, "order_ref": parent["cOID"],
                                    "status": "Submitted", "filledQuantity": 0})
                return 200, [{"order_id": "111", "local_order_id": parent["cOID"]},
                             {"order_id": "112"}, {"order_id": "113"}]
            self.fail((method, path))
        adapter = IBKRPaperAdapter(self.service.audit, "DU123", transport=transport)
        self.enterContext(patch.object(self.service, "_ibkr", return_value=adapter))
        self.enterContext(patch("growthdesk.brokers.time.sleep"))
        return adapter

    def test_alpaca_proposal_approval_partial_sync_and_confirmation_are_separate(self):
        self.alpaca()
        pending = self.service.propose_order()
        self.assertEqual(self.sent, [])
        self.assertEqual(self.service.approve_order(pending["id"])["status"], "submitted")
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0]["order_class"], "bracket")
        self.assertEqual(self.sent[0]["time_in_force"], "gtc")
        self.orders[0].update(status="partially_filled", filled_qty="1", filled_avg_price="115.50")
        self.service.sync_paper()
        self.assertEqual(self.store.proposals()[0]["status"], "partially_filled")
        self.assertEqual(self.store.gate_status()["paper_trades"], 0)
        self.assertIn("partially filled", self.store.export_events())
        with self.assertRaisesRegex(ValueError, "unresolved"):
            self.service.propose_order()
        self.orders[0].update(status="filled", filled_qty=self.sent[0]["qty"],
                              filled_at=SessionTime.now(timezone.utc).isoformat())
        self.service.sync_paper()
        self.service.sync_paper()
        self.assertEqual(self.store.gate_status()["paper_trades"], 1)
        self.assertEqual(self.store.export_events().count(",paper_fill,"), 1)
        self.assertFalse(self.store.gate_status()["live_allowed"])

    def test_alpaca_stale_quote_auth_failure_and_rejection_do_not_resend(self):
        self.alpaca()
        self.quote_stamp -= timedelta(minutes=10)
        with self.assertRaisesRegex(ValueError, "current timestamp"):
            self.service.propose_order()
        self.quote_stamp = SessionTime.now(timezone.utc)
        self.auth_error = True
        with self.assertRaisesRegex(BrokerError, "keys were rejected"):
            self.service.propose_order()
        self.auth_error, self.rejected = False, True
        pending = self.service.propose_order()
        with self.assertRaises(OrderRejected):
            self.service.approve_order(pending["id"])
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.store.proposals()[0]["status"], "rejected")

    def test_ibkr_manual_bracket_partial_fill_and_journal_are_isolated(self):
        self.ibkr()
        self.store.update("paper_approval.etfs", "auto")
        pending = self.service.propose_order()
        self.assertEqual(self.rate_attempts, 2)
        self.assertEqual(pending["status"], "pending manual approval")
        self.assertFalse(self.sent)
        self.service.approve_order(pending["id"])
        parent, stop, target = self.sent[0]["orders"]
        self.assertEqual([row["acctId"] for row in (parent, stop, target)], ["DU123"] * 3)
        self.assertEqual(stop["parentId"], parent["cOID"])
        self.assertEqual(stop["orderType"], "STP")
        self.orders[0].update(filledQuantity=1, avgPrice="115.50")
        self.service.sync_paper()
        self.assertEqual(self.store.proposals()[0]["response"]["filled_units"], 1)
        self.assertIn("partially filled", self.store.export_events())
        self.orders[0]["status"] = "Filled"
        self.service.sync_paper()
        self.assertEqual(self.store.proposals()[0]["status"], "filled")
        self.assertEqual(self.store.gate_status()["paper_trades"], 0)

    def test_ibkr_delayed_stale_and_rejected_orders(self):
        self.ibkr()
        self.availability = "D"
        with self.assertRaisesRegex(BrokerError, "delayed"):
            self.service.propose_order()
        self.availability = "RpB"
        self.quote_stamp -= timedelta(minutes=10)
        with self.assertRaisesRegex(ValueError, "current timestamp"):
            self.service.propose_order()
        self.quote_stamp = SessionTime.now(timezone.utc)
        self.reject_ibkr = True
        pending = self.service.propose_order()
        with self.assertRaises(OrderRejected):
            self.service.approve_order(pending["id"])
        self.assertEqual(self.store.proposals()[0]["status"], "rejected")
        self.assertEqual(len(self.sent), 1)

    def test_account_drawdown_kills_entries_even_when_research_is_unavailable(self):
        self.alpaca()
        self.service.sync_paper()
        self.account_equity = 89_000
        with patch.object(SessionTime, "shift", 360), patch.object(
                self.service, "_market_histories", side_effect=ValueError("Quotes down")):
            with self.assertRaisesRegex(ValueError, "Quotes down"):
                self.service.sync_paper()
        self.assertTrue(self.store.halt_status()["halted"])
        with self.assertRaisesRegex(ValueError, "drawdown"):
            self.service.propose_order()
        self.assertEqual(self.sent, [])
        self.assertIn("risk_halt", self.store.export_events())

    def test_discard_pending_releases_budget_and_fidelity_remains_manual(self):
        self.alpaca()
        pending = self.service.propose_order()
        self.store.discard_proposal(pending["id"])
        self.assertFalse(self.store.has_unresolved_order(None, "paper"))
        self.store.update("broker", "fidelity")
        with self.assertRaisesRegex(ValueError, "Fidelity is manual"):
            self.service.propose_order()
        self.assertIn("place this yourself in Fidelity, the agent did not place it", self.service.manual_fidelity_signal()["status"])
        self.assertFalse(self.sent)

    def test_uncertain_ticket_requires_verified_absence_and_explicit_review(self):
        self.alpaca()
        pending = self.service.propose_order()
        self.store.claim_proposal(pending["id"])
        self.store.finish_proposal(pending["id"], "unknown", {"message": "No response"})
        with self.assertRaisesRegex(ValueError, "Check the exact order"):
            self.service.review_unknown(pending["id"], False)
        with self.assertRaisesRegex(ValueError, "five minutes"):
            self.service.review_unknown(pending["id"], True)
        with patch.object(SessionTime, "shift", 20):
            result = self.service.review_unknown(pending["id"], True)
        self.assertIn("closed locally", result["message"])
        self.assertEqual(self.store.proposals()[0]["status"], "reviewed")
        self.assertFalse(self.sent)

    def test_daily_weekly_report_and_outage_are_visible_and_deduplicated(self):
        self.store.record_forward_mark("2026-12-10", 100, 100, 100)
        self.store.record_forward_mark("2026-12-11", 99, 105, 110)
        payload = {"mark_recorded": True, "mark_message": "Recorded", "daily_halt": True}
        with patch("growthdesk.monitoring.datetime", SessionTime), patch.object(
                self.service, "sync_alpaca_paper", return_value=payload) as sync:
            self.service.monitor.check()
            self.service.monitor.check()
            self.assertEqual(sum(e["title"] == "Paper weekly report" for e in self.store.monitor_events()), 1)
            sync.side_effect = BrokerError("Alpaca is unavailable")
            result = self.service.monitor.check()
        self.assertIn("Alpaca is unavailable", result["accounts"]["Alpaca paper"])
        self.assertIn("underperformed SPY", self.store.export_events())
        self.assertIn("Daily loss limit reached", self.store.export_events())

    def test_fidelity_snapshot_uses_latest_sdk_instrument_shape_and_cash(self):
        adapter = FidelityReadOnlyAdapter(self.service.audit, secrets=Keys())
        client = SimpleNamespace(connections=SimpleNamespace(list_brokerage_authorizations=lambda **_: SimpleNamespace(
            body=[{"id": "connection", "type": "read", "brokerage": {"slug": "FIDELITY"}}])),
            account_information=SimpleNamespace(list_all_user_accounts=lambda **_: SimpleNamespace(body={"results": [
                {"id": "account", "kind": "investment", "connection_id": "connection", "net_value": {"amount": 500, "currency": "USD"}}]}),
                get_all_account_positions=lambda **_: SimpleNamespace(body={"data_freshness": {"as_of": "2026-12-11T15:00:00Z"}, "results": [
                    {"instrument": {"kind": "stock", "symbol": "AAPL"}, "units": "1.2", "price": "100", "cost_basis": "80", "currency": "USD"},
                    {"instrument": {"kind": "mutualfund", "symbol": "SPAXX"}, "units": "380", "price": "1", "currency": "USD"}]})))
        with patch.object(adapter, "_client", return_value=client):
            stock, cash = adapter.snapshot()["positions"]
        self.assertEqual(stock["symbol"], "AAPL")
        self.assertEqual(stock["market_value"], 120)
        self.assertEqual(stock["weight"], 0.24)
        self.assertEqual(stock["unrealized_pl"], 24)
        self.assertEqual(cash["kind"], "cash")
        self.assertIsNone(cash["weight"])
        self.assertIsNone(cash["unrealized_pl"])


class UpgradeTests(TestCase):
    def test_old_service_is_stopped_but_unrelated_listener_is_preserved(self):
        support = Path.home() / "Library/Application Support"
        old, unrelated = 123, 456
        with patch("growthdesk.legacy.sys.platform", "darwin"), patch("growthdesk.legacy._listeners", side_effect=[{old}, set(), set(), {unrelated}]), \
             patch("growthdesk.legacy._is_legacy", side_effect=lambda pid, *_: pid == old), \
             patch("growthdesk.legacy.os.kill") as kill:
            result = stop_legacy(support / "GrowthDesk", support / "GrowthDeskAdvisor")
        self.assertEqual(kill.call_count, 1)
        self.assertEqual(kill.call_args.args[0], old)
        self.assertIn("private connection", result)
