"""Reproducible historical scenario comparisons, never executable signals."""
from __future__ import annotations

from math import sqrt
from random import Random
from statistics import median, stdev

from .data import Bar, align
from .paper_replay import atr


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[round((len(ordered) - 1) * fraction)]


def _volatility(bars: list[Bar], index: int) -> float:
    returns = [bars[k].close / bars[k - 1].close - 1 for k in range(index - 62, index + 1)]
    return stdev(returns) * sqrt(252)


def _outcome(returns: list[float], weight: float, stop_distance: float) -> tuple[float, float, bool]:
    # A close-through-stop exits at that close, including any overshoot. This is
    # a deliberately limited daily-price proxy, not a broker stop-fill forecast.
    fee = 0.001  # 10 bps per side, including assumed adverse execution.
    asset = 1.0
    peak = 1.0
    drawdown = 0.0
    stopped = False
    for daily in returns:
        if not stopped:
            asset *= 1 + daily
            if asset - 1 <= -stop_distance:
                stopped = True
        equity = 1 + weight * (asset - 1 - fee * (1 + asset))
        peak = max(peak, equity)
        drawdown = max(drawdown, 1 - equity / peak)
    return weight * (asset - 1 - fee * (1 + asset)), drawdown, stopped


def run_scenarios(histories: dict[str, list[Bar]], symbol: str, *,
                  paths: int = 500, horizon: int = 63, block: int = 5,
                  seed: int = 7, max_weight: float = 0.10, risk_per_trade: float = 0.01) -> dict:
    if symbol not in histories or not {"SPY", "QQQ"}.issubset(histories):
        raise ValueError("Scenario test needs the selected symbol, SPY, and QQQ")
    if not (100 <= paths <= 2000 and 21 <= horizon <= 126 and 1 <= block <= 21):
        raise ValueError("Scenario settings are out of range")
    if not 0 < max_weight <= 1 or not 0 < risk_per_trade <= 0.01:
        raise ValueError("Scenario risk limits are out of range")
    dates, bars = align(histories)
    if len(dates) < 400:
        raise ValueError("Scenario test needs at least 400 shared daily bars")
    last = len(dates) - 1
    spy = bars["SPY"]
    eligible_indices = list(range(253, last - block + 1))
    historical_vols = {index: _volatility(spy, index) for index in eligible_indices}
    threshold = median(historical_vols.values())
    trend_up = spy[last].close >= spy[last - 200].close
    high_vol = _volatility(spy, last) >= threshold
    matching = [index for index in eligible_indices
                if (spy[index].close >= spy[index - 200].close) == trend_up and
                (historical_vols[index] >= threshold) == high_vol]
    selection = "matching trend and volatility"
    if len(matching) < 20:
        matching = [index for index in eligible_indices
                    if (spy[index].close >= spy[index - 200].close) == trend_up]
        selection = "matching trend only; too few close regime matches"
    if len(matching) < 20:
        matching = eligible_indices
        selection = "all historical periods; too few regime matches"

    # Keep every candidate on the same aligned dates and sampled blocks. A
    # watchlist comparison must not rank results from unrelated resamples.
    candidates = list(dict.fromkeys(("SPY", "QQQ", *histories)))
    sizing = {}
    for candidate in candidates:
        current = bars[candidate][last].close
        volatility = atr(bars[candidate], last)
        stop_distance = 2 * volatility / current
        sizing[candidate] = {"portfolio_weight": min(max_weight, risk_per_trade / stop_distance),
                             "stop_distance_percent": stop_distance,
                             "atr": volatility, "last_close": current}

    samples = {candidate: [] for candidate in candidates}
    drawdowns = {candidate: [] for candidate in candidates}
    stops = {candidate: 0 for candidate in candidates}
    rng = Random(seed)
    for _ in range(paths):
        joint_returns = {candidate: [] for candidate in candidates}
        while len(joint_returns["SPY"]) < horizon:
            index = rng.choice(matching)
            take = min(block, horizon - len(joint_returns["SPY"]))
            for candidate in candidates:
                series = bars[candidate]
                joint_returns[candidate].extend(
                    series[index + step].close / series[index + step - 1].close - 1
                    for step in range(1, take + 1))
        for candidate in candidates:
            result, drawdown, stopped = _outcome(
                joint_returns[candidate], sizing[candidate]["portfolio_weight"],
                sizing[candidate]["stop_distance_percent"])
            samples[candidate].append(result)
            drawdowns[candidate].append(drawdown)
            stops[candidate] += int(stopped)

    options = {"cash": {"median_return": 0.0, "tenth_percentile": 0.0,
                         "ninetieth_percentile": 0.0, "loss_frequency": 0.0,
                         "median_drawdown": 0.0, "stop_frequency": 0.0,
                         "portfolio_weight": 0.0}}
    for candidate in candidates:
        outcomes = samples[candidate]
        options[candidate] = {"median_return": median(outcomes),
                              "tenth_percentile": _percentile(outcomes, 0.10),
                              "ninetieth_percentile": _percentile(outcomes, 0.90),
                              "loss_frequency": sum(value < 0 for value in outcomes) / paths,
                              "positive_frequency": sum(value > 0 for value in outcomes) / paths,
                              "median_drawdown": median(drawdowns[candidate]),
                              "stop_frequency": stops[candidate] / paths,
                              **sizing[candidate]}
    leader = max(options, key=lambda candidate: options[candidate]["median_return"])
    return {"selected_symbol": symbol, "as_of": dates[-1], "historical_start": dates[0],
            "historical_end": dates[-1], "data_provider": None,
            "recent_daily_closes": {candidate: [[dates[index], bars[candidate][index].close]
                                                for index in range(max(0, last - 62), last + 1)]
                                    for candidate in candidates},
            "current_regime": ("uptrend" if trend_up else "downtrend") +
                              (", higher volatility" if high_vol else ", lower volatility"),
            "episode_selection": selection, "matching_episodes": len(matching),
            "paths": paths, "horizon_sessions": horizon, "block_sessions": block,
            "seed": seed, "options": options, "highest_median": leader,
            "note": ("Historical block resampling compares cash with ATR-sized, stop-protected long positions "
                     f"capped at {max_weight:.1%} of a hypothetical portfolio. It includes 10 basis points of assumed cost "
                     "on entry and exit. Stops use daily closing prices and may overshoot. It does not model "
                     "intraday fills, taxes, borrowing, or market impact. The selected stock and data history "
                     "can have survivorship bias. These paths are scenarios, not probabilities of future returns "
                     "or a validated trade signal. No order or live gate uses this ranking.")}
