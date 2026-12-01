"""Run fixed-period research and write an auditable report."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from .backtest import period_return, run_backtest
from .data import MarketStore, align, app_data_dir, load_universe
from .strategies import (BuyHold, CrossSectionalMomentum, DualMomentum,
                         ETFMeanReversion, ETFTrend)

SYMBOLS = ["SPY", "QQQ", "AAPL", "MSFT", "JPM", "JNJ", "PG"]
TRAIN_START = "2003-01-01"
TRAIN_END = "2014-12-31"
TEST_START = "2015-01-01"
COST_BPS = 10.0


def fmt(value, kind="percent"):
    if value is None:
        return "n/a"
    if kind == "percent":
        return f"{value * 100:.2f}%"
    if kind == "money":
        return f"${value:,.0f}"
    return f"{value:.2f}"


def generate(store: MarketStore) -> tuple[str, dict]:
    histories = load_universe(store, SYMBOLS)
    dates, _ = align(histories)
    strategies = [BuyHold(), DualMomentum(), CrossSectionalMomentum(tuple(SYMBOLS[2:])),
                  ETFTrend(), ETFMeanReversion()]
    results = {}
    for strategy in strategies:
        series = {symbol: histories[symbol] for symbol in strategy.symbols}
        full = run_backtest(strategy, series, start=TRAIN_START, cost_bps=COST_BPS)
        train = run_backtest(strategy, series, start=TRAIN_START, end=TRAIN_END, cost_bps=COST_BPS)
        test = run_backtest(strategy, series, start=TEST_START, cost_bps=COST_BPS)
        results[strategy.name] = {"train": train.summary(), "test": test.summary(), "full": full.summary(),
                                  "stress": {str(year): period_return(full, year) for year in (2008, 2020, 2022)}}
    baseline = results["buy_hold_spy"]["test"]
    for name, item in results.items():
        later = item["test"]
        passed = (later["total_return"] > 0 and later["sharpe"] > 0.5 and
                  later["cagr"] >= baseline["cagr"] * 0.5 and
                  later["max_drawdown"] <= baseline["max_drawdown"])
        if name == "cross_sectional_momentum":
            item["paper_enabled"] = False
            item["reason"] = "Static list of surviving 2026 stocks creates survivorship bias. A point-in-time universe is required."
        elif name == "buy_hold_spy":
            item["paper_enabled"] = False
            item["reason"] = "Comparison benchmark."
        else:
            item["paper_enabled"] = passed
            item["reason"] = ("Passed positive-return, Sharpe > 0.5, half-SPY-CAGR, and SPY-drawdown review screen."
                              if passed else "Failed the out-of-sample review screen.")
    results["quality_profitability"] = {
        "paper_enabled": False,
        "reason": "No point-in-time published profitability history was available. Current fundamentals would leak future information into this test.",
        "train": None, "test": None, "full": None, "stress": None,
    }
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    artifact = {"generated_at": stamp, "provider": "Yahoo Finance chart adjusted OHLC",
                "symbols": SYMBOLS, "shared_dates": [dates[0], dates[-1]],
                "train": [TRAIN_START, TRAIN_END], "test": [TEST_START, dates[-1]],
                "cost_bps_one_way": COST_BPS, "results": results}
    lines = ["# Fixed-period strategy evaluation", "",
             f"Generated {stamp}. Adjusted daily histories came from Yahoo Finance chart. The common sample is {dates[0]} to {dates[-1]}. Rules were fixed before running this report. The research engine starts in cash, observes a close, then fills at the next close with {COST_BPS:.0f} basis points of adverse price movement on each side. It models no market impact, taxes, or interest on cash. Adjusted prices include distributions in total-return changes. The 2026 stock list contains survivors and cannot validate a stock-selection strategy.", "",
             f"Development period {TRAIN_START} to {TRAIN_END}. Later evaluation begins {TEST_START}. The later period was not used to fit rule parameters. Its results were inspected when choosing which rules may enter paper, so it is no longer untouched evidence. A passing historical screen is not a live-profit forecast.", "",
             "The paper review screen requires a positive later return, later Sharpe above 0.5, later CAGR of at least half the SPY CAGR, and later maximum drawdown no greater than SPY. Stock selection also requires a point-in-time universe. Profitability selection requires historical fundamentals with publication dates. This screen was tightened after the first report exposed weak mean-reversion growth, so the later period is no longer an untouched holdout. Forward paper observations are required before any live gate can pass.", "",
             "| Rule | Later result | CAGR | Sharpe | Sortino | Max drawdown | Win rate | Profit factor | Fills | Avg hold | Paper status |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |"]
    names = ["buy_hold_spy", "dual_momentum", "cross_sectional_momentum", "quality_profitability", "etf_trend", "etf_mean_reversion"]
    for name in names:
        item = results[name]
        test = item["test"]
        if test:
            cells = [fmt(test["total_return"]), fmt(test["cagr"]), fmt(test["sharpe"], "number"),
                     fmt(test["sortino"], "number"), fmt(test["max_drawdown"]), fmt(test["win_rate"]),
                     fmt(test["profit_factor"], "number"), str(test["trades"]),
                     fmt(test["average_holding_sessions"], "number")]
        else:
            cells = ["n/a"] * 9
        lines.append("| " + name.replace("_", " ").title() + " | " + " | ".join(cells) +
                     " | " + ("Enabled" if item["paper_enabled"] else "Blocked") + " |")
    lines += ["", "| Rule | 2008 return | 2020 return | 2022 return | Development CAGR | Later CAGR | Conclusion |",
              "| --- | ---: | ---: | ---: | ---: | ---: | --- |"]
    for name in names:
        item = results[name]
        stress = item["stress"] or {}
        lines.append("| " + name.replace("_", " ").title() + " | " + " | ".join(
            [fmt(stress.get(str(year))) for year in (2008, 2020, 2022)] +
            [fmt(item["train"]["cagr"]) if item["train"] else "n/a",
             fmt(item["test"]["cagr"]) if item["test"] else "n/a", item["reason"]]) + " |")
    lines += ["", "Numbers are nominal and net of assumed trading costs. Win rate, profit factor, and holding period refer to completed sale events. An open position's unrealized return is reflected in equity but not sale statistics. The rules use fixed ETF and stock sets, and results can change with a different universe or data provider.", "",
              "Sources. [Yahoo Finance chart](https://finance.yahoo.com/), [dual momentum study](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2042750), [time-series momentum study](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2089463), [gross profitability study](https://www.nber.org/papers/w15940)."]
    return "\n".join(lines) + "\n", artifact


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=app_data_dir())
    parser.add_argument("--output-dir", type=Path, default=Path("backend/reports"))
    parser.add_argument("--refresh", action="store_true", help="Fetch fresh Yahoo histories before evaluating")
    args = parser.parse_args()
    store = MarketStore(args.data_dir / "market.sqlite")
    try:
        if args.refresh:
            load_universe(store, SYMBOLS, refresh=True)
        report, artifact = generate(store)
    finally:
        store.close()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "backtests.md").write_text(report)
    (args.output_dir / "backtests.json").write_text(json.dumps(artifact, indent=2, allow_nan=False))
    print(report)


if __name__ == "__main__":
    main()
