import unittest
from datetime import date, timedelta
from growthdesk.data import Bar
from growthdesk.paper_replay import run_historical_paper


def series(start, count, drift):
    day = date(2010, 1, 4)
    bars = []
    for i in range(count):
        while day.weekday() > 4:
            day += timedelta(days=1)
        price = start + i * drift
        bars.append(Bar(day.isoformat(), price, price * 1.005, price * 0.995,
                        price, 2_000_000))
        day += timedelta(days=1)
    return bars


class PaperReplayTests(unittest.TestCase):
    def test_paper_risk_size_and_chronological_fills(self):
        spy = series(100, 410, 0.1)
        qqq = series(100, 410, 0.15)
        account, summary, events = run_historical_paper({"SPY": spy, "QQQ": qqq}, start=spy[253].date)
        self.assertGreater(summary["fills"], 0)
        self.assertTrue(all(fill.decision_date < fill.fill_date for fill in account.fills))
        self.assertTrue(all(fill.stop_loss is not None for fill in account.fills if fill.side == "buy"))
        self.assertTrue(all(fill.filled_units * fill.price <= 10_050 for fill in account.fills if fill.side == "buy"))
        self.assertTrue(any(kind == "risk_decision" for kind, _, _ in events))
        self.assertIn("SPY", summary["benchmark"])
        self.assertIn("QQQ", summary["benchmark"])

    def test_future_prices_do_not_change_past_replay(self):
        spy = series(100, 410, 0.1)
        qqq = series(100, 410, 0.15)
        changed = list(qqq)
        for i in range(390, 410):
            bar = changed[i]
            changed[i] = Bar(bar.date, 30, 31, 29, 30, 2_000_000)
        account_a, _, _ = run_historical_paper({"SPY": spy, "QQQ": qqq}, start=spy[253].date)
        account_b, _, _ = run_historical_paper({"SPY": spy, "QQQ": changed}, start=spy[253].date)
        self.assertEqual(account_a.equity_curve[:390 - 253], account_b.equity_curve[:390 - 253])

    def test_profit_targets_fill_and_benchmark_curves_are_saved(self):
        spy = series(100, 410, 0.1)
        qqq = series(100, 410, 0.15)
        account, summary, _ = run_historical_paper({"SPY": spy, "QQQ": qqq}, start=spy[253].date)
        profits = [fill for fill in account.fills if fill.signal == "profit target"]
        self.assertTrue(profits)
        self.assertTrue(all(fill.price == fill.target_price and fill.realized_pnl > 0 for fill in profits))
        self.assertEqual(len(account.comparison_curves["SPY"]), len(account.equity_curve))
        self.assertAlmostEqual(account.comparison_curves["QQQ"][-1][1], summary["benchmark"]["QQQ"]["ending_equity"], places=3)


if __name__ == "__main__":
    unittest.main()
