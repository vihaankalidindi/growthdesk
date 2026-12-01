import json
import tempfile
import threading
import unittest
from datetime import datetime
from unittest.mock import patch
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from http.server import HTTPServer
from growthdesk.server import Handler, Service
from growthdesk.risk import RiskDecision


class ServerTests(unittest.TestCase):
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
