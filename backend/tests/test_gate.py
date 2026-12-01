import unittest
from growthdesk.gate import GateEvidence, auto_gate, live_gate
from growthdesk.risk import RiskConfig, RiskState


class GateTests(unittest.TestCase):
    def ready(self):
        return GateEvidence(60, 50, 0.6, 0.09, 0.15, 0.10, True, False, True,
                            5_000, 500, True, True)

    def test_historical_replay_cannot_pass_forward_gate(self):
        evidence = GateEvidence(paper_sharpe=2, paper_max_drawdown=0,
                                paper_return=10, spy_return=0, risk_tests_passed=True,
                                live_capital=5000, max_acceptable_loss=500,
                                warning_read=True, live_enabled_by_user=True)
        reasons = live_gate(evidence)
        self.assertTrue(any("60 distinct" in reason for reason in reasons))
        self.assertTrue(any("50 forward" in reason for reason in reasons))

    def test_performance_override_only_bypasses_performance_clause(self):
        evidence = self.ready()
        self.assertEqual(live_gate(evidence), [])
        evidence.paper_return = -0.10
        self.assertTrue(live_gate(evidence))
        evidence.performance_override = True
        self.assertEqual(live_gate(evidence), [])
        evidence.forward_paper_trades = 49
        self.assertTrue(live_gate(evidence))

    def test_capital_warning_and_auto_waiting_period(self):
        evidence = self.ready()
        evidence.live_capital = None
        self.assertTrue(live_gate(evidence))
        evidence.live_capital = 5000
        evidence.manual_live_days["etfs"] = 29
        evidence.auto_enabled_by_user["etfs"] = True
        self.assertTrue(auto_gate(evidence, "etfs"))
        evidence.manual_live_days["etfs"] = 30
        self.assertEqual(auto_gate(evidence, "etfs"), [])
        evidence.live_risk_breaches["etfs"] = 1
        self.assertTrue(auto_gate(evidence, "etfs"))

    def test_absolute_live_loss_floor_halts(self):
        state = RiskState(5000, "2026-11-27", 5000, absolute_loss_floor=4500)
        state.observe("2026-11-27", 4499, RiskConfig())
        self.assertTrue(state.halted)


if __name__ == "__main__":
    unittest.main()
