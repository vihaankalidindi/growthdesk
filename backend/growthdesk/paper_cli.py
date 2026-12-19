"""Run the isolated historical paper account and export its audit trail."""
from __future__ import annotations

import argparse
import csv
from dataclasses import asdict
import json
from pathlib import Path
from .data import MarketStore, app_data_dir, load_universe
from .paper import PaperJournal
from .paper_replay import run_historical_paper
from .decision_notes import historical_decision_notes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=app_data_dir())
    parser.add_argument("--output-dir", type=Path, default=Path("backend/reports"))
    parser.add_argument("--reset", action="store_true", help="Replace the saved historical replay; keep a reset audit event")
    args = parser.parse_args()
    store = MarketStore(args.data_dir / "market.sqlite")
    journal = PaperJournal(args.data_dir / "paper.sqlite")
    try:
        old = journal.load("historical-dual")
        if old and not args.reset:
            raise SystemExit("Historical paper account exists. Pass --reset to log and replace it.")
        histories = load_universe(store, ["SPY", "QQQ"])
        account, report, events = run_historical_paper(histories)
        if old:
            events.insert(0, ("reset", report["start"], {"prior_epoch": old[0],
                                                       "prior_ending_cash": old[1].cash}))
        journal.commit_batch("historical-dual", account, events, reset=bool(old))
        args.output_dir.mkdir(parents=True, exist_ok=True)
        (args.output_dir / "paper_run.json").write_text(json.dumps(report, indent=2, allow_nan=False))
        detail = {"fills": [asdict(fill) for fill in account.fills], "equity_curve": account.equity_curve,
                  "comparison_curves": account.comparison_curves,
                  "decision_notes": historical_decision_notes(account.fills)}
        (args.output_dir / "paper_detail.json").write_text(json.dumps(detail, separators=(",", ":"), allow_nan=False))
        with (args.output_dir / "paper_fills.csv").open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(asdict(account.fills[0])) if account.fills else [], lineterminator="\n")
            if account.fills:
                writer.writeheader()
                writer.writerows(asdict(fill) for fill in account.fills)
        with (args.output_dir / "paper_audit.csv").open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=["epoch", "recorded_at", "event_date", "kind", "details"], lineterminator="\n")
            writer.writeheader()
            for event in journal.events("historical-dual"):
                writer.writerow({"epoch": event["epoch"], "recorded_at": event["recorded_at"],
                                 "event_date": event["event_date"], "kind": event["kind"],
                                 "details": json.dumps(event["details"], sort_keys=True)})
        lines = ["# Historical paper replay", "",
                 f"{report['start']} to {report['end']} using dual momentum on SPY and QQQ with $100,000 simulated cash and the default risk engine. This is a replay of observed prices. It supplies no forward-paper days toward the live gate.", "",
                 "| Result | Paper agent | Buy and hold SPY | Buy and hold QQQ |",
                 "| --- | ---: | ---: | ---: |",
                 f"| Ending equity | ${report['ending_equity']:,.0f} | ${report['benchmark']['SPY']['ending_equity']:,.0f} | ${report['benchmark']['QQQ']['ending_equity']:,.0f} |",
                 f"| Total return | {report['total_return']:.2%} | {report['benchmark']['SPY']['return']:.2%} | {report['benchmark']['QQQ']['return']:.2%} |",
                 "", f"Paper Sharpe {report['sharpe']:.2f}, Sortino {report['sortino']:.2f}, maximum drawdown {report['max_drawdown']:.2%}, "
                 f"completed-sale win rate {formatted(report['win_rate'], '.2%')}, "
                 f"profit factor {formatted(report['profit_factor'], '.2f')}, {report['fills']} fills.", "",
                 "**The paper agent underperformed buy and hold SPY. Live trading remains disabled.**" if report["underperformed_spy"] else "Live trading remains disabled pending forward paper proof and all other gates.",
                 "", report["model"], "",
                 "Full fills are in paper_fills.csv. Signal, risk, fill, and reset events are in paper_audit.csv."]
        text = "\n".join(lines) + "\n"
        (args.output_dir / "paper_run.md").write_text(text)
        print(text)
    finally:
        journal.close()
        store.close()


def formatted(value, spec):
    return format(value, spec) if value is not None else "unavailable"


if __name__ == "__main__":
    main()
