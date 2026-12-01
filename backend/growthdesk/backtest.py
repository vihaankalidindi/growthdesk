"""Next-close, net-of-costs multi-asset backtesting with no future-data access."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from math import sqrt
from statistics import mean, stdev
from .data import Bar, align
from .strategies import QualityFact, Strategy


@dataclass
class Position:
    units: float
    average_cost: float
    entry_index: int


@dataclass(frozen=True)
class Fill:
    decision_date: str
    date: str
    symbol: str
    side: str
    units: float
    reference_price: float
    execution_price: float
    cost: float
    realized_pnl: float | None
    holding_sessions: int | None


@dataclass
class BacktestResult:
    strategy: str
    start: str
    end: str
    ending_equity: float
    total_return: float
    cagr: float
    sharpe: float
    sortino: float
    max_drawdown: float
    win_rate: float | None
    profit_factor: float | None
    trades: int
    average_holding_sessions: float | None
    trading_costs: float
    dates: list[str]
    equity: list[float]
    fills: list[Fill]

    def summary(self) -> dict:
        return {key: value for key, value in asdict(self).items() if key not in ("dates", "equity", "fills")}


def run_backtest(strategy: Strategy, histories: dict[str, list[Bar]], *,
                 start: str, end: str | None = None, capital: float = 100_000,
                 cost_bps: float = 10, facts: list[QualityFact] | None = None) -> BacktestResult:
    if capital <= 0 or not (0 <= cost_bps <= 100):
        raise ValueError("Invalid capital or cost assumption")
    dates, bars = align(histories)
    if not set(strategy.symbols).issubset(bars):
        raise ValueError("Missing strategy symbols")
    first = next((i for i, day in enumerate(dates) if day >= start), len(dates))
    first = max(first, strategy.warmup)
    last = next((i for i, day in enumerate(dates) if end and day > end), len(dates)) - 1
    if last - first < 63:
        raise ValueError("At least 64 evaluation sessions after warm-up are required")
    cash = capital
    positions: dict[str, Position] = {}
    fills: list[Fill] = []
    values = [capital]
    value_dates = [dates[first]]
    costs = 0.0
    previous_target: dict[str, float] = {}
    rate = cost_bps / 10_000

    def equity(index: int) -> float:
        return cash + sum(position.units * bars[symbol][index].close
                          for symbol, position in positions.items())

    for signal_index in range(first, last):
        if (signal_index - first) % strategy.schedule == 0:
            held = {s: position.units * bars[s][signal_index].close / equity(signal_index)
                    for s, position in positions.items() if position.units > 0}
            held_days = {s: signal_index - position.entry_index for s, position in positions.items()}
            target = strategy.target(bars, signal_index, held, held_days, facts)
            if any(symbol not in bars or weight < 0 for symbol, weight in target.items()) or sum(target.values()) > 1.000001:
                raise ValueError("Strategy returned an invalid long-only allocation")
            if target != previous_target:
                fill_index = signal_index + 1
                before = equity(fill_index)
                desired = {s: before * target.get(s, 0) for s in set(positions) | set(target)}
                # Sells settle first and fund subsequent buys. Fixed adverse execution cost
                # combines spread and slippage. There is no market-impact model.
                for symbol in sorted(set(positions) | set(target)):
                    position = positions.get(symbol)
                    if position is None:
                        continue
                    quote = bars[symbol][fill_index].close
                    sell_units = min(position.units, max(0, (position.units * quote - desired[symbol]) / quote))
                    if sell_units * quote < 1e-8:
                        continue
                    execution = quote * (1 - rate)
                    proceeds = sell_units * execution
                    cash += proceeds
                    cost = sell_units * (quote - execution)
                    costs += cost
                    pnl = proceeds - sell_units * position.average_cost
                    fills.append(Fill(dates[signal_index], dates[fill_index], symbol, "sell", sell_units,
                                      quote, execution, cost, pnl, fill_index - position.entry_index))
                    position.units -= sell_units
                    if position.units < 1e-9:
                        del positions[symbol]
                for symbol in sorted(target):
                    quote = bars[symbol][fill_index].close
                    current = positions[symbol].units * quote if symbol in positions else 0
                    buy_value = max(0, desired[symbol] - current)
                    if buy_value < 1e-8:
                        continue
                    execution = quote * (1 + rate)
                    units = min(buy_value / quote, cash / execution)
                    if units * quote < 1e-8:
                        continue
                    spent = units * execution
                    cash -= spent
                    cost = units * (execution - quote)
                    costs += cost
                    if symbol in positions:
                        existing = positions[symbol]
                        existing.average_cost = (existing.average_cost * existing.units + spent) / (existing.units + units)
                        existing.units += units
                    else:
                        positions[symbol] = Position(units, execution, fill_index)
                    fills.append(Fill(dates[signal_index], dates[fill_index], symbol, "buy", units,
                                      quote, execution, cost, None, None))
                previous_target = target.copy()
        value_dates.append(dates[signal_index + 1])
        values.append(equity(signal_index + 1))
        if values[-1] <= 0 or cash < -1e-6:
            raise ArithmeticError("Backtest portfolio became invalid")
    daily = [b / a - 1 for a, b in zip(values, values[1:])]
    average = mean(daily)
    volatility = stdev(daily) * sqrt(252) if len(daily) > 1 else 0
    downside = sqrt(mean(min(0, r) ** 2 for r in daily)) * sqrt(252)
    peak = values[0]
    worst = 0.0
    for value in values:
        peak = max(peak, value)
        worst = max(worst, 1 - value / peak)
    sales = [fill for fill in fills if fill.side == "sell"]
    profits = sum(max(0, fill.realized_pnl or 0) for fill in sales)
    losses = -sum(min(0, fill.realized_pnl or 0) for fill in sales)
    return BacktestResult(
        strategy.name, value_dates[0], value_dates[-1], values[-1], values[-1] / capital - 1,
        (values[-1] / capital) ** (252 / len(daily)) - 1,
        average * 252 / volatility if volatility else 0,
        average * 252 / downside if downside else 0, worst,
        sum((fill.realized_pnl or 0) > 0 for fill in sales) / len(sales) if sales else None,
        profits / losses if losses else None, len(fills),
        mean(fill.holding_sessions for fill in sales) if sales else None,
        costs, value_dates, values, fills,
    )


def period_return(report: BacktestResult, year: int) -> float | None:
    indexes = [i for i, day in enumerate(report.dates) if day.startswith(str(year))]
    if not indexes:
        return None
    first = max(0, indexes[0] - 1)
    return report.equity[indexes[-1]] / report.equity[first] - 1
