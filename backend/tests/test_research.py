import unittest
from datetime import date, timedelta
from growthdesk.backtest import run_backtest
from growthdesk.data import Bar
from growthdesk.strategies import BuyHold, DualMomentum, QualityFact, QualityProfitability


def tape(prices):
    day = date(2010, 1, 4)
    output = []
    for price in prices:
        while day.weekday() > 4:
            day += timedelta(days=1)
        output.append(Bar(day.isoformat(), price, price, price, price, 1_000_000))
        day += timedelta(days=1)
    return output


class ResearchTests(unittest.TestCase):
    def test_next_close_fill_excludes_unowned_gap(self):
        prices = [100.0] * 254 + [150.0] + [120.0] * 70
        bars = tape(prices)
        result = run_backtest(BuyHold(), {"SPY": bars}, start=bars[253].date, cost_bps=10)
        self.assertEqual(result.fills[0].decision_date, bars[253].date)
        self.assertEqual(result.fills[0].date, bars[254].date)
        self.assertAlmostEqual(result.equity[1], 100_000 / 1.001, places=4)
        self.assertLess(result.ending_equity, 80_000)

    def test_future_prices_cannot_rewrite_past_equity(self):
        spy = tape([100 + i * 0.1 for i in range(360)])
        qqq = tape([100 + i * 0.15 for i in range(360)])
        base = run_backtest(DualMomentum(), {"SPY": spy, "QQQ": qqq}, start=spy[253].date)
        altered = qqq[:340] + tape([1000] * 20)[-20:]
        altered = [Bar(qqq[k].date, p.open, p.high, p.low, p.close, p.volume)
                   for k, p in enumerate(altered)]
        changed = run_backtest(DualMomentum(), {"SPY": spy, "QQQ": altered}, start=spy[253].date)
        self.assertEqual(base.equity[:340 - 253], changed.equity[:340 - 253])

    def test_quality_rejects_unpublished_information(self):
        symbols = ("AAA", "BBB", "CCC")
        prices = tape([100 + i * 0.1 for i in range(330)])
        facts = [QualityFact(symbol, "2030-01-01", 10, 100) for symbol in symbols]
        with self.assertRaisesRegex(ValueError, "vintage-matched"):
            run_backtest(QualityProfitability(symbols), {s: prices for s in symbols},
                         start=prices[253].date, facts=facts)


if __name__ == "__main__":
    unittest.main()
