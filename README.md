# GrowthDesk 1.0.0

GrowthDesk is a local, paper-first trading research and portfolio app for Apple Silicon Macs. Open **GrowthDesk** for both the trading workspace and **Portfolio Advisor**. The app was vibe coded with GPT 6.2 Sol Max. Every trade can lose money.

## Install and start

1. Download **GrowthDesk-Apple-Silicon.pkg** from [GrowthDesk 1.0.0](https://github.com/vihaankalidindi/growthdesk/releases/tag/v1.0.0). Open the package and install to Applications. Control-click and choose **Open** if macOS asks. This package is ad hoc signed and has no paid Apple notarization.
2. Open **GrowthDesk** from Applications. **Guide → Start paper trading** explains the historical and broker paper workflows. The package includes Python and runs on macOS 14 or later.
3. Open **Paper trading** to inspect the saved comparison. Click **Run replay** to rerun the selected strategy with public history and your saved risk settings. Use **Strategies → Refresh free data** to update the research report. Both actions can run without broker keys.
4. To check prices on your own positions, open **Portfolio Advisor → My portfolio**, enter your shares or import a CSV, then click **Market check → Refresh market data**. Results and source issues appear beside that button.
5. For broker practice, open **Brokers** and select **Alpaca**. Copy the key ID and secret from the **Paper Trading** section of your own Alpaca dashboard. Save each value in the corresponding paper field, then click **Test paper connection**. The account and market-data checks are shown separately. Leave the mode set to Paper.

The app uses private ports on `127.0.0.1` and closes its service when the window quits. The upgrade check stops recognized older local launchers. Portfolio Advisor reuses its previous portfolio database. Trading data is in `~/Library/Application Support/GrowthDesk` and the manual Advisor portfolio is in `~/Library/Application Support/GrowthDeskAdvisor`.

## Current evidence and limits

The original risk-sized replay ended at **$114,587**, versus **$430,769** for SPY over the same dates. The [release replay](backend/reports/paper_run.md) shows the corrected fill model and the latest saved comparison. Both reports show SPY underperformance. Historical replay contributes zero days and zero fills to the live gate. Paper profit does not prove this will make money live.

Dual momentum and ETF trend passed the historical ETF screen. Stock momentum needs a point-in-time universe, quality needs dated fundamentals, and ETF mean reversion failed the net-of-costs screen. Event and volatility strategies remain research only. The later evaluation period was inspected during admission and cannot serve as a fresh holdout. See the [strategy guide](docs/STRATEGIES.md) and [backtest report](backend/reports/backtests.md).

- **Alpaca paper** and **IBKR paper** can prepare long SPY or QQQ proposals with a limit, ATR stop and target. IBKR requires manual approval and a trusted local Gateway with current quotes. A broker may leave a partially filled bracket without an active stop while the entry is working. Check partial-fill alerts and the broker’s working exits. Strategy rotations and exits beyond the attached bracket are manual.
- **Fidelity** is read-only via a user-approved SnapTrade Personal connection. Read positions in **Positions** and view the manual handoff in **Orders**. Portfolio Advisor holds a separate manually entered portfolio. [Fidelity guide](Fidelity.md)
- **Live** uses Alpaca and starts locked. It requires 60 observed completed forward paper days **and** 50 completed Alpaca paper entries, paper performance or explicit override after opening the report, passing risk tests, user-entered capital and max loss, warning acknowledgement, and manual ETF enablement. Auto-execution requires 30 distinct live manual trading days for that type without risk breaches. Stock, options and short entry are locked pending strategy and route validation. No capital or maximum loss is assumed.
- **Monitoring** can check connections, working orders and risk while GrowthDesk is open. It records daily and weekly paper reports and exposes outages in the app. Enable it on the Monitoring screen. Broker brackets remain at the broker when the app closes.
- **Local AI** can explain checked data with local Ollama models up to 10B. Use the section selections to control which data is shared. Reports, proposals and risk checks work without Ollama. [Local AI guide](docs/LOCAL_AI.md)

## Developer setup

On macOS 14 or later with full Xcode and Python 3.12 installed, create a virtual environment and run the local build.

```sh
python3 -m venv .venv
.venv/bin/pip install -r advisor/requirements.txt 'snaptrade-python-sdk==13.4.12'
GROWTHDESK_PYTHON="$PWD/.venv/bin/python" bash Scripts/build-macos.sh
open dist/GrowthDesk.app
```

Run the deterministic test suites from the repo root. Research refresh uses public data and requires internet access. Bundled reports are readable offline.

```sh
PYTHONPATH=backend python3 -m unittest discover -s backend/tests -q
PYTHONPATH=advisor .venv/bin/python -m unittest discover -s advisor/tests -q
PYTHONPATH=backend python3 -m growthdesk.research --data-dir .runtime --output-dir .runtime/reports --refresh
PYTHONPATH=backend python3 -m growthdesk.paper_cli --data-dir .runtime --output-dir .runtime/reports
```

CI runs both test suites, builds the self-contained native app, launches it and its installer payload, and checks the checksums before publishing. `VERSION` controls the tag, app and installer versions.

[User guide](docs/USER_GUIDE.md) · [Strategy guide](docs/STRATEGIES.md) · [Risk guide](docs/RISK.md) · [Troubleshooting](docs/TROUBLESHOOTING.md)
