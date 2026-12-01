"""Rules take only bars available at the signal close."""
from __future__ import annotations

from dataclasses import dataclass
from math import sqrt
from statistics import mean, stdev
from .data import Bar


@dataclass(frozen=True)
class QualityFact:
    symbol: str
    published_at: str
    gross_profit: float
    total_assets: float


class Strategy:
    name = "base"
    warmup = 253
    schedule = 21
    symbols: tuple[str, ...] = ()

    def target(self, bars: dict[str, list[Bar]], index: int,
               current: dict[str, float], days_held: dict[str, int],
               facts: list[QualityFact] | None = None) -> dict[str, float]:
        raise NotImplementedError


def recent_volatility(prices: list[Bar], index: int, window: int = 63) -> float:
    returns = [prices[k].close / prices[k-1].close - 1 for k in range(index-window+1, index+1)]
    return max(stdev(returns) * sqrt(252), 0.05)


class DualMomentum(Strategy):
    name = "dual_momentum"
    symbols = ("SPY", "QQQ")
    schedule = 21

    def target(self, bars, index, current, days_held, facts=None):
        scores = {symbol: bars[symbol][index].close / bars[symbol][index-252].close - 1
                  for symbol in self.symbols}
        winner = max(scores, key=scores.get)
        return {winner: 1.0} if scores[winner] > 0 else {}


class CrossSectionalMomentum(Strategy):
    name = "cross_sectional_momentum"
    schedule = 21

    def __init__(self, symbols: tuple[str, ...]):
        self.symbols = symbols

    def target(self, bars, index, current, days_held, facts=None):
        scores = {s: bars[s][index-21].close / bars[s][index-252].close - 1 for s in self.symbols}
        winners = [s for s in sorted(scores, key=scores.get, reverse=True) if scores[s] > 0][:3]
        if not winners:
            return {}
        inverse_vol = {s: 1 / recent_volatility(bars[s], index) for s in winners}
        total = sum(inverse_vol.values())
        return {s: inverse_vol[s] / total for s in winners}


class QualityProfitability(Strategy):
    name = "quality_profitability"
    schedule = 63

    def __init__(self, symbols: tuple[str, ...]):
        self.symbols = symbols

    def target(self, bars, index, current, days_held, facts=None):
        if not facts:
            raise ValueError("Point-in-time published profitability facts are required")
        date = bars[self.symbols[0]][index].date
        latest = {}
        for fact in facts:
            if fact.published_at <= date and (fact.symbol not in latest or
                                               fact.published_at > latest[fact.symbol].published_at):
                latest[fact.symbol] = fact
        scores = {s: latest[s].gross_profit / latest[s].total_assets for s in self.symbols
                  if s in latest and latest[s].total_assets > 0}
        if len(scores) < 3:
            raise ValueError("At least three vintage-matched quality facts are required")
        leaders = sorted(scores, key=scores.get, reverse=True)[:3]
        return {s: 1 / len(leaders) for s in leaders}


class ETFTrend(Strategy):
    name = "etf_trend"
    symbols = ("SPY", "QQQ")
    schedule = 1

    def target(self, bars, index, current, days_held, facts=None):
        selected = {}
        for symbol in self.symbols:
            price = bars[symbol][index].close
            if current.get(symbol, 0) > 0 and price >= min(b.close for b in bars[symbol][index-60:index]):
                selected[symbol] = 0.5
            elif price > max(b.close for b in bars[symbol][index-120:index]):
                selected[symbol] = 0.5
        return selected


class ETFMeanReversion(Strategy):
    name = "etf_mean_reversion"
    symbols = ("SPY", "QQQ")
    schedule = 1

    def target(self, bars, index, current, days_held, facts=None):
        selected = {}
        for symbol in self.symbols:
            history = [bar.close for bar in bars[symbol][index-19:index+1]]
            center = mean(history)
            deviation = stdev(history)
            price = history[-1]
            if current.get(symbol, 0) > 0:
                if price < center and days_held.get(symbol, 0) < 5:
                    selected[symbol] = 0.1
            elif price < center - 2 * deviation and price > 0:
                selected[symbol] = 0.1
        return selected


class BuyHold(Strategy):
    name = "buy_hold_spy"
    symbols = ("SPY",)
    schedule = 253

    def target(self, bars, index, current, days_held, facts=None):
        return {"SPY": 1.0}
