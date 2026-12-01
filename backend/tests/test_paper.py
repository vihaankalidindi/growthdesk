import tempfile
import unittest
from pathlib import Path
from growthdesk.data import Bar
from growthdesk.paper import PaperAccount, PaperExecutionModel, PaperJournal, PaperOrder


class PaperTests(unittest.TestCase):
    def test_partial_fill_and_no_price_improvement(self):
        model = PaperExecutionModel(seed=1)
        bar = Bar("2026-01-05", 99, 102, 98, 100, 1_000_000)
        for index in range(200):
            order = PaperOrder(str(index), "dual", "buy", "2026-01-02", "SPY", "buy",
                               10, 101, 95, 110, "1% risk / 2 ATR", 3)
            fill = model.try_fill(order, bar)
            self.assertEqual(fill.price, 101)
            self.assertLessEqual(fill.filled_units, order.units)
            if index == 0:
                self.assertGreater(fill.assumed_slippage, 0)
        model = PaperExecutionModel(seed=1)
        fills = [model.try_fill(PaperOrder(str(i), "dual", "buy", "2026-01-02", "SPY", "buy",
                                                 10, 101, 95, None, "risk", 3), bar)
                 for i in range(1000)]
        partial_rate = sum(fill.partial for fill in fills) / len(fills)
        self.assertGreater(partial_rate, 0.07)
        self.assertLess(partial_rate, 0.13)

    def test_journal_keeps_reset_history_and_paper_balances(self):
        with tempfile.TemporaryDirectory() as directory:
            journal = PaperJournal(Path(directory) / "paper.sqlite")
            account = PaperAccount()
            journal.commit("main", account, "created", "2026-01-02", {})
            account.cash = 90_000
            journal.commit("main", account, "mark", "2026-01-05", {"equity": 90_000})
            journal.commit("main", PaperAccount(), "reset", "2026-01-06", {"old_cash": 90_000}, reset=True)
            epoch, restored = journal.load("main")
            self.assertEqual(epoch, 2)
            self.assertEqual(restored.cash, 100_000)
            self.assertEqual([event["kind"] for event in journal.events("main")], ["created", "mark", "reset"])
            journal.close()


if __name__ == "__main__":
    unittest.main()
