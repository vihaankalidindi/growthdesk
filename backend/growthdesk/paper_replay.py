"""Historical paper replay for a validated ETF rule with risk checks at each entry."""
from __future__ import annotations

from dataclasses import asdict, replace
from datetime import date
from math import sqrt
from statistics import mean, stdev
from uuid import uuid4
from .data import Bar, align
from .paper import PaperAccount, PaperExecutionModel, PaperFill, PaperOrder
from .risk import Portfolio, RiskConfig, RiskState, TradeIntent, assess
from .strategies import DualMomentum, Strategy


def atr(bars: list[Bar], index: int, window: int = 14) -> float:
    ranges = []
    for k in range(index - window + 1, index + 1):
        current, previous = bars[k], bars[k - 1]
        ranges.append(max(current.high - current.low,
                          abs(current.high - previous.close), abs(current.low - previous.close)))
    return max(mean(ranges), bars[index].close * 0.001)


def portfolio_snapshot(account: PaperAccount, prices: dict[str, float]) -> Portfolio:
    values = {symbol: position.units * prices[symbol] for symbol, position in account.positions.items()}
    return Portfolio(account.equity(prices), account.cash, sum(values.values()), values)


def paper_metrics(account: PaperAccount, bars: dict[str, list[Bar]], first_index: int,
                  last_index: int) -> dict:
    values = [value for _, value in account.equity_curve]
    returns = [later / earlier - 1 for earlier, later in zip(values, values[1:])]
    average = mean(returns) if returns else 0
    volatility = stdev(returns) * sqrt(252) if len(returns) > 1 else 0
    downside = sqrt(mean(min(0, value) ** 2 for value in returns)) * sqrt(252) if returns else 0
    sales = [fill for fill in account.fills if fill.side == "sell"]
    gains = sum(max(0, fill.realized_pnl or 0) for fill in sales)
    losses = -sum(min(0, fill.realized_pnl or 0) for fill in sales)
    reference = {}
    for symbol in ("SPY", "QQQ"):
        series = bars[symbol]
        entry = series[first_index + 1].close
        ending = account.starting_cash / 1.001 * series[last_index].close / entry
        reference[symbol] = {"ending_equity": ending,
                             "return": ending / account.starting_cash - 1}
    return {
        "start": account.equity_curve[0][0], "end": account.equity_curve[-1][0],
        "ending_equity": values[-1], "total_return": values[-1] / account.starting_cash - 1,
        "cagr": (values[-1] / account.starting_cash) ** (252 / len(returns)) - 1 if returns else 0,
        "sharpe": average * 252 / volatility if volatility else 0,
        "sortino": average * 252 / downside if downside else 0,
        "max_drawdown": account.max_drawdown,
        "win_rate": sum((fill.realized_pnl or 0) > 0 for fill in sales) / len(sales) if sales else None,
        "profit_factor": gains / losses if losses else None,
        "average_holding_sessions": mean(fill.holding_sessions for fill in sales) if sales else None,
        "fills": len(account.fills), "halted": account.halted,
        "benchmark": reference,
        "underperformed_spy": values[-1] < reference["SPY"]["ending_equity"],
        "model": "Adjusted prices include dividends. No queue position, latency, deep-book fill, price improvement, or market impact is modeled. Ten percent of eligible orders fill partially by seeded random draw. Paper profit does not prove this will make money live."
    }


def run_historical_paper(histories: dict[str, list[Bar]], *,
                         strategy: Strategy | None = None, start: str = "2015-01-01",
                         end: str | None = None, capital: float = 100_000,
                         config: RiskConfig | None = None, seed: int = 7) -> tuple[PaperAccount, dict, list[tuple[str, str, dict]]]:
    strategy = strategy or DualMomentum()
    config = config or RiskConfig()
    config.validate()
    dates, bars = align(histories)
    if not set(strategy.symbols).issubset(bars) or not {"SPY", "QQQ"}.issubset(bars):
        raise ValueError("SPY, QQQ, and all strategy histories are required")
    first = max(strategy.warmup, next((i for i, value in enumerate(dates) if value >= start), len(dates)))
    last = next((i for i, value in enumerate(dates) if end and value > end), len(dates)) - 1
    if last <= first + 21:
        raise ValueError("Paper replay needs at least 22 sessions after warm-up")
    account = PaperAccount(starting_cash=capital, cash=capital, peak_equity=capital)
    state = RiskState(capital, dates[first], capital)
    model = PaperExecutionModel(seed)
    events: list[tuple[str, str, dict]] = [("paper_replay_started", dates[first],
                                           {"strategy": strategy.name, "capital": capital, "historical": True})]
    account.mark(dates[first], {symbol: bars[symbol][first].close for symbol in bars})
    for i in range(first, last):
        today = dates[i]
        next_day = dates[i+1]
        signal_prices = {symbol: series[i].close for symbol, series in bars.items()}
        next_prices = {symbol: series[i+1].close for symbol, series in bars.items()}
        state.observe(today, account.equity(signal_prices), config)
        if state.halted:
            account.halted = True
        # Existing protective stops remain active after a kill switch. A gap can fill
        # below the stop, and the paper report shows that loss.
        for symbol, position in list(account.positions.items()):
            next_bar = bars[symbol][i+1]
            if next_bar.low <= position.stop_loss:
                volatility = atr(bars[symbol], i)
                adverse = next_bar.close * 0.0003 + 0.05 * volatility
                execution = max(0.01, min(position.stop_loss, next_bar.open) - adverse)
                units = position.units
                fee = units * execution * 0.00001
                pnl = units * (execution - position.cost_basis) - fee
                fill = PaperFill(str(uuid4()), position.strategy, "protective ATR stop", today,
                                 next_day, symbol, "sell", units, units, execution,
                                 position.stop_loss, None, "Existing stop", units * adverse,
                                 0, fee, False, pnl,
                                 (date.fromisoformat(next_day) - date.fromisoformat(position.entry_date)).days)
                account.apply_fill(fill)
                events.append(("paper_fill", next_day, asdict(fill)))
        if (i - first) % strategy.schedule == 0:
            held_weights = {symbol: position.units * signal_prices[symbol] / account.equity(signal_prices)
                            for symbol, position in account.positions.items()}
            held_days = {symbol: (date.fromisoformat(today) - date.fromisoformat(position.entry_date)).days
                         for symbol, position in account.positions.items()}
            target = strategy.target(bars, i, held_weights, held_days)
            events.append(("paper_signal", today, {"strategy": strategy.name, "target": target}))
            for symbol, position in list(account.positions.items()):
                if symbol in target:
                    continue
                volatility = atr(bars[symbol], i)
                limit = signal_prices[symbol] - max(signal_prices[symbol] * 0.0003, 0.05 * volatility)
                order = PaperOrder(str(uuid4()), strategy.name, "strategy exit", today, symbol,
                                   "sell", position.units, limit, position.stop_loss, None,
                                   "Strategy target moved to cash or another ETF", volatility)
                fill = model.try_fill(order, bars[symbol][i+1])
                if fill:
                    fee = fill.regulatory_fee
                    pnl = fill.filled_units * (fill.price - position.cost_basis) - fee
                    fill = replace(fill, realized_pnl=pnl,
                                   holding_sessions=(date.fromisoformat(next_day) -
                                                     date.fromisoformat(position.entry_date)).days)
                    account.apply_fill(fill)
                    events.append(("paper_fill", next_day, asdict(fill)))
                else:
                    events.append(("paper_unfilled", next_day, {"order_id": order.order_id, "symbol": symbol}))
            if not account.positions and target and not state.halted:
                symbol = max(target, key=target.get)
                mid = signal_prices[symbol]
                volatility = atr(bars[symbol], i)
                allowance = max(mid * 0.0003, 0.05 * volatility)
                limit = mid + allowance
                intent = TradeIntent(symbol, "etf", "long", limit, volatility, limit - 2 * volatility,
                                     limit, mid * 0.9997, mid * 1.0003,
                                     int(mean(bar.volume for bar in bars[symbol][i-19:i+1])),
                                     minutes_after_open=390)
                decision = assess(intent, portfolio_snapshot(account, signal_prices), config, state, today)
                events.append(("risk_decision", today, {"allowed": decision.allowed,
                                                        "units": decision.units, "reasons": decision.reasons,
                                                        "sizing": decision.sizing_reason}))
                if decision.allowed:
                    order = PaperOrder(str(uuid4()), strategy.name, "positive 252-session relative and absolute momentum",
                                       today, symbol, "buy", decision.units, limit, intent.stop,
                                       limit + 2 * (limit - intent.stop), decision.sizing_reason, volatility)
                    fill = model.try_fill(order, bars[symbol][i+1])
                    if fill:
                        # Recheck at execution with the actual modeled fill price and current equity.
                        execution_intent = replace(intent, price=fill.price, limit=fill.price)
                        fill_decision = assess(execution_intent, portfolio_snapshot(account, next_prices),
                                               config, state, next_day)
                        if fill_decision.allowed:
                            units = min(fill.filled_units, fill_decision.units)
                            fill = replace(fill, filled_units=units,
                                           assumed_slippage=fill.assumed_slippage * units / fill.filled_units,
                                           sizing_reason=fill_decision.sizing_reason)
                            account.apply_fill(fill)
                            events.append(("paper_fill", next_day, asdict(fill)))
                        else:
                            events.append(("risk_block", next_day, {"reasons": fill_decision.reasons}))
                    else:
                        events.append(("paper_unfilled", next_day, {"order_id": order.order_id, "symbol": symbol}))
            elif target and state.halted:
                events.append(("risk_block", today, {"reasons": [state.halt_reason]}))
        account.mark(next_day, next_prices)
        state.observe(next_day, account.equity(next_prices), config)
        account.halted = state.halted
    return account, paper_metrics(account, bars, first, last), events
