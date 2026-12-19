import unittest
from dataclasses import replace
from growthdesk.risk import Portfolio, RiskConfig, RiskState, TradeIntent, assess, assess_and_record


class RiskTests(unittest.TestCase):
    def setUp(self):
        self.config = RiskConfig()
        self.state = RiskState(100_000, "2026-11-27", 100_000)
        self.portfolio = Portfolio(100_000, 100_000, 0)
        self.intent = TradeIntent("SPY", "etf", "long", 100, 2, 96, 100,
                                  99.99, 100.01, 2_000_000)

    def check_block(self, intent=None, portfolio=None, config=None, state=None, match=""):
        events = []
        decision = assess_and_record(intent or self.intent, portfolio or self.portfolio,
                                     config or self.config, state or self.state, "2026-11-27",
                                     lambda *entry: events.append(entry))
        self.assertFalse(decision.allowed)
        self.assertTrue(any(match in reason for reason in decision.reasons), decision.reasons)
        self.assertEqual(events[0][0], "risk_decision")
        self.assertIn(match, events[0][1])
        self.assertEqual(events[0][2]["units"], 0)

    def test_atr_sizing_and_hard_one_percent_cap(self):
        config = replace(self.config, max_position=0.5)
        decision = assess(self.intent, self.portfolio, config, self.state, "2026-11-27")
        self.assertEqual(decision.units, 250)
        self.assertEqual(decision.risk_dollars, 1000)
        worse = assess(replace(self.intent, limit=100.2), self.portfolio, config, self.state, "2026-11-27")
        self.assertEqual(worse.units, 238)
        self.assertLessEqual(worse.risk_dollars, 1000)
        self.assertRaises(ValueError, replace(self.config, risk_per_trade=0.02).validate)
        self.check_block(intent=replace(self.intent, stop=99), match="1.5–2.5 ATR")
        self.check_block(intent=replace(self.intent, stop=101), match="stop below")

    def test_daily_cap_and_persistent_drawdown_halt(self):
        self.check_block(portfolio=replace(self.portfolio, equity=97_000), match="Daily loss cap")
        state = RiskState(100_000, "2026-11-27", 100_000)
        self.check_block(portfolio=replace(self.portfolio, equity=89_000), state=state, match="kill switch")
        self.assertTrue(state.halted)
        self.check_block(state=state, match="kill switch")
        self.assertRaises(ValueError, state.review_and_resume, 89_000, False)
        state.review_and_resume(89_000, True)
        self.assertTrue(assess(self.intent, replace(self.portfolio, equity=89_000), self.config,
                               state, "2026-11-28").allowed)

    def test_position_count_exposure_and_no_leverage_for_stocks(self):
        positions = {f"S{i}": 1000 for i in range(5)}
        self.check_block(portfolio=replace(self.portfolio, position_values=positions), match="Open-position")
        self.check_block(portfolio=replace(self.portfolio, position_values={"SPY": 10_000}), match="permits no whole unit")
        self.check_block(portfolio=replace(self.portfolio, gross_exposure=100_000), match="permits no whole unit")
        stock = replace(self.intent, asset_type="stock", symbol="AAPL")
        config = replace(self.config, leverage_enabled=True)
        self.check_block(intent=stock, portfolio=replace(self.portfolio, gross_exposure=100_000),
                         config=config, match="permits no whole unit")
        self.assertRaises(ValueError, replace(self.config, max_leverage=2.1).validate)

    def test_liquidity_open_window_earnings_and_order_type(self):
        for change, reason in [
            ({"average_daily_volume": 10_000}, "liquidity"),
            ({"ask": 101}, "spread"),
            ({"minutes_after_open": 5}, "First 15"),
            ({"earnings_today": True}, "Earnings-day"),
            ({"order_type": "market"}, "Limit or stop-limit"),
        ]:
            with self.subTest(change=change):
                self.check_block(intent=replace(self.intent, **change), match=reason)

    def test_overnight_loss_counts_toward_new_day(self):
        state = RiskState(100_000, "2026-11-26", 100_000)
        state.observe("2026-11-26", 100_000, self.config)
        state.observe("2026-11-27", 97_500, self.config)
        self.assertTrue(state.blocked_today)
        self.assertFalse(state.halted)
        state.observe("2026-11-28", 97_500, self.config)
        self.assertFalse(state.blocked_today)

    def test_leverage_is_available_only_to_etfs_when_enabled(self):
        config = replace(self.config, leverage_enabled=True, max_position=0.5)
        invested = replace(self.portfolio, cash=0, gross_exposure=100_000)
        etf = assess(self.intent, invested, config, self.state, "2026-11-27")
        self.assertTrue(etf.allowed)
        stock = replace(self.intent, asset_type="stock", symbol="AAPL")
        self.check_block(intent=stock, portfolio=invested, config=config,
                         match="permits no whole unit")

    def test_shorts_and_defined_risk_options(self):
        short = replace(self.intent, direction="short", stop=104)
        self.check_block(intent=short, match="Shorts disabled")
        permitted = replace(self.config, shorts_enabled=True)
        self.assertTrue(assess(short, self.portfolio, permitted, self.state, "2026-11-27").allowed)
        self.check_block(intent=short, config=permitted,
                         portfolio=replace(self.portfolio, net_short=20_000), match="permits no whole unit")
        option = replace(self.intent, asset_type="option", symbol="SPY250101C00100000",
                         option_structure="vertical", option_max_loss=300,
                         collateral_sufficient=True)
        self.check_block(intent=option, match="Options disabled")
        options_on = replace(self.config, options_enabled=True)
        self.assertTrue(assess(option, self.portfolio, options_on, self.state, "2026-11-27").allowed)
        self.check_block(intent=replace(option, option_structure="naked_call"),
                         config=options_on, match="Defined-risk")
        self.check_block(intent=replace(option, collateral_sufficient=False),
                         config=options_on, match="collateral")
        self.check_block(intent=replace(option, direction="short", stop=104),
                         config=replace(options_on, shorts_enabled=True), match="Naked short")
        self.check_block(intent=option, config=options_on,
                         portfolio=replace(self.portfolio, options_allocation=20_000), match="permits no whole unit")

    def test_invalid_prices_toggles_and_live_loss_floor_fail_closed(self):
        self.check_block(intent=replace(self.intent, stop=0), match="Invalid price")
        self.check_block(intent=replace(self.intent, bid=float("nan")), match="Invalid price")
        self.check_block(config=replace(self.config, etfs_enabled=False), match="ETFs disabled")
        self.check_block(intent=replace(self.intent, asset_type="stock"),
                         config=replace(self.config, stocks_enabled=False), match="Stocks disabled")
        state = RiskState(100_000, "2026-11-27", 100_000, absolute_loss_floor=99_500)
        self.check_block(state=state, portfolio=replace(self.portfolio, equity=99_000), match="Maximum acceptable")
        self.assertRaises(ValueError, state.review_and_resume, 99_000, True)

    def test_review_preserves_remaining_daily_lockout(self):
        self.state.observe("2026-11-27", 89_000, self.config)
        self.state.review_and_resume(89_000, True)
        self.check_block(portfolio=replace(self.portfolio, equity=89_000), match="Daily loss cap")


if __name__ == "__main__":
    unittest.main()
