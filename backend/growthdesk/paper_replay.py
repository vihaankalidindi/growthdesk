"""Historical paper replay for a validated ETF rule with risk checks at each entry."""
from __future__ import annotations

from dataclasses import asdict, replace
from datetime import date
from math import sqrt
from statistics import mean, stdev
from uuid import uuid4
from .data import Bar, align
from .paper import PaperAccount, PaperExecutionModel, PaperFill, PaperOrder
from .risk import Portfolio, RiskConfig, RiskState, TradeIntent, assess_and_record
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


def benchmark_curves(account: PaperAccount, histories: dict[str, list[Bar]]) -> dict:
    dates = [day for day, _ in account.equity_curve]
    curves = {}
    for symbol in ("SPY", "QQQ"):
        lookup = {bar.date: bar.close for bar in histories[symbol]}
        if len(dates) > 1 and all(day in lookup for day in dates):
            entry = lookup[dates[1]]
            curves[symbol] = [[day, round(account.starting_cash / 1.001 * lookup[day] / entry, 4)
                               if index else account.starting_cash] for index, day in enumerate(dates)]
    return curves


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
        "model": ("Adjusted prices incorporate dividend returns without separate cash credits. The model uses daily bars, "
                  "spread and ATR slippage, and estimated sell fees. It assumes no price improvement or market impact. "
                  "There is no queue position, latency, opening-window, or deep-book model. Ten percent of eligible "
                  "orders of at least two shares fill partially by seeded random draw. "
                  "Paper profit does not prove this will make money live.")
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
    date_index = {day: index for index, day in enumerate(dates)}
    for i in range(first, last):
        today, next_day = dates[i:i+2]
        signal_prices = {symbol: series[i].close for symbol, series in bars.items()}
        next_prices = {symbol: series[i+1].close for symbol, series in bars.items()}
        equity = account.equity(signal_prices)
        state.observe(today, equity, config)
        rebalance = (i - first) % strategy.schedule == 0
        held_weights = {symbol: position.units * signal_prices[symbol] / equity
                        for symbol, position in account.positions.items()}
        held_days = {symbol: i - date_index[position.entry_date] for symbol, position in account.positions.items()}
        target = strategy.target(bars, i, held_weights, held_days) if rebalance else {}
        if rebalance:
            events.append(("paper_signal", today, {"strategy": strategy.name, "target": target}))
        had_positions = bool(account.positions)
        for symbol, position in list(account.positions.items()):
            next_bar = bars[symbol][i+1]
            volatility = atr(bars[symbol], i)
            adverse = signal_prices[symbol] * 0.0003 + 0.05 * volatility
            if next_bar.low <= position.stop_loss:
                # If both sides traded, use the adverse exit. Daily bars cannot
                # establish the intraday sequence or guarantee a stop fill price.
                units = position.units
                price = max(0.01, min(position.stop_loss, next_bar.open) - adverse)
                fill = PaperFill(str(uuid4()), position.strategy, "protective ATR stop", today,
                                 next_day, symbol, "sell", units, units, price,
                                 position.stop_loss, position.target_price, "Entry risk stop", units * adverse,
                                 0, units * price * 0.00001, False)
            elif position.target_price and next_bar.high >= position.target_price:
                order = PaperOrder(str(uuid4()), strategy.name, "profit target", today, symbol, "sell",
                                   position.units, position.target_price, position.stop_loss,
                                   position.target_price, "Profit target from entry", volatility)
                fill = model.try_fill(order, next_bar)
            elif rebalance and symbol not in target:
                order = PaperOrder(str(uuid4()), strategy.name, "strategy exit", today, symbol, "sell",
                                   position.units, signal_prices[symbol] - adverse, position.stop_loss,
                                   position.target_price, "Target moved to cash or another ETF", volatility)
                fill = model.try_fill(order, next_bar)
                if fill is None:
                    events.append(("paper_unfilled", next_day, {"order_id": order.order_id, "symbol": symbol}))
            else:
                continue
            if fill:
                pnl = fill.filled_units * (fill.price - position.cost_basis) - fill.regulatory_fee - fill.commission
                fill = replace(fill, realized_pnl=pnl, holding_sessions=i + 1 - date_index[position.entry_date])
                account.apply_fill(fill)
                events.append(("paper_fill", next_day, asdict(fill)))
        if rebalance and not had_positions and target:
            symbol = max(target, key=target.get)
            mid = signal_prices[symbol]
            volatility = atr(bars[symbol], i)
            allowance = mid * 0.0003 + 0.05 * volatility
            limit = mid + allowance
            intent = TradeIntent(symbol, "etf", "long", limit, volatility, limit - 2 * volatility,
                                 limit, mid * 0.9997, mid * 1.0003,
                                 int(mean(bar.volume for bar in bars[symbol][i-19:i+1])),
                                 minutes_after_open=390)
            def record_admission(kind, reason, details):
                events.append((kind, today, {**details, "reason": reason}))
            decision = assess_and_record(intent, portfolio_snapshot(account, signal_prices), config,
                                         state, today, record_admission)
            if decision.allowed:
                order = PaperOrder(str(uuid4()), strategy.name, "ETF rule entry", today, symbol,
                                   "buy", decision.units, limit, intent.stop, limit + 2 * (limit - intent.stop),
                                   decision.sizing_reason, volatility)
                next_bar = bars[symbol][i+1]
                fill = model.try_fill(order, next_bar)
                if fill is None:
                    events.append(("paper_unfilled", next_day, {"order_id": order.order_id, "symbol": symbol}))
                else:
                    # The limit covers worst-case entry risk. A closing price from
                    # the execution day is never used to size this earlier order.
                    account.apply_fill(fill)
                    events.append(("paper_fill", next_day, asdict(fill)))
                    if next_bar.low <= intent.stop:
                        price = max(0.01, min(intent.stop, next_bar.open) - allowance)
                        units, fee = fill.filled_units, fill.filled_units * price * 0.00001
                        exit_fill = replace(fill, order_id=str(uuid4()), signal="same-session protective stop",
                                            side="sell", price=price, requested_units=units, partial=False,
                                            regulatory_fee=fee, realized_pnl=units * (price - fill.price) - fee,
                                            sizing_reason="Worst-case stop sequence in a daily bar", holding_sessions=0)
                        account.apply_fill(exit_fill)
                        events.append(("paper_fill", next_day, asdict(exit_fill)))
        close_equity = account.mark(next_day, next_prices)
        state.observe(next_day, close_equity, config)
        account.halted = state.halted
    metrics = paper_metrics(account, bars, first, last)
    metrics["strategy"] = strategy.name
    account.comparison_curves = benchmark_curves(account, bars)
    return account, metrics, events
