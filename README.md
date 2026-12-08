# GrowthDesk

## GrowthDesk Advisor 1.0.0 Alpha

The new **GrowthDesk Advisor** is a separate, guide-only local app. It records holdings you enter, checks public market data against your limits, shows one bounded Top Pick, and tracks your reported decisions. It does not connect to Fidelity, place trades, or require a paper account. [Read its setup and limitations](advisor/README.md).

For an Apple Silicon Mac, download the **GrowthDesk Advisor** PKG from the [1.0.0 alpha release](https://github.com/vihaankalidindi/growthdesk/releases/tag/v1.0.0-alpha.1). The installer bundles its Python runtime. The source version also includes **Start GrowthDesk Advisor.command** for a double-click launch with Python 3.11–3.14. The original trading prototype described below remains in this repository and is a different app.

## Original trading prototype

GrowthDesk is a local, paper-first trading research project for one Mac user. It contains a Python research and risk service, a historical paper simulator, an Alpaca order adapter, a Fidelity read-only handoff, an IBKR paper adapter, and a native SwiftUI app. It does **not** promise profit. Every trade can lose money, and a stop order cannot guarantee its fill price.

The trading decision rule currently used for Alpaca ETF signals is fixed dual momentum on SPY and QQQ, followed by an independent risk engine. Optional Ollama models explain selected results locally; they do not select trades or control orders. The project was vibe coded with GPT 6.2 Sol Max; AI-assisted code generation does not validate trading performance.

Version 0.7.0 moves **Local AI** and **Guide** to the top of navigation, adds an in-app Fidelity connection walkthrough, and saves Local AI model, question, ticker, and data-section choices across tabs and launches. Selecting sections and clicking **Ask** sends them to installed local Ollama without a separate preview step; changing a switch alone sends nothing. The Orders page now shows a read-only rule status and saved proposals on entry, while Paper trading distinguishes its fixed historical replay from the separate Alpaca forward paper account. The Strategies page explains each rule in plain language and hides detailed scores until requested. The headline list replaces three SEC/BLS feeds with Yahoo Finance, MarketWatch, and Nasdaq market news. Only the SPY/QQQ dual-momentum rule can create Alpaca order proposals; stock comparisons remain research until a stock strategy passes an unbiased test.

## Current result

The fixed-period ETF dual-momentum research screen passed its historical review, but the stricter risk-sized historical paper replay **underperformed SPY buy and hold**. Starting with $100,000 on 2015-01-02, the replay ended at $114,587 on 2026-11-25, versus $430,769 for SPY and $680,400 for QQQ. These are simulations, not a forecast. Read [the backtests](backend/reports/backtests.md) and [the paper report](backend/reports/paper_run.md) before interpreting a signal. The later evaluation period was inspected during strategy admission and is no longer untouched evidence.

Live trading starts disabled. No forward paper days or trades have been recorded, and no broker account has been connected in this workspace. The app requires at least 60 distinct forward paper days **and** 50 broker paper fills, a performance review or explicit override, passing risk tests, a user-entered live capital amount and maximum loss, warning acknowledgement, and manual live enablement. Live order submission begins in per-trade manual approval mode. There is no default capital amount.

## Run research or historical paper from the terminal

Python 3.11 or later is required. The core engine uses the standard library. The checked-in reports can be read offline. To refresh prices, an internet connection is required; Yahoo historical availability can change.

```bash
cd /path/to/GrowthDesk
PYTHONPATH=backend python3 -m unittest discover -s backend/tests -q
PYTHONPATH=backend python3 -m growthdesk.research --data-dir .runtime --output-dir backend/reports --refresh
PYTHONPATH=backend python3 -m growthdesk.paper_cli --data-dir .runtime --output-dir backend/reports
```

The last command replays history, rather than advancing the forward-paper live gate. Run `python3 -m growthdesk.paper_cli --help` for reset and export options. SQLite data remains in `.runtime` (or `~/Library/Application Support/GrowthDesk` when launched from the app); `.runtime` is excluded from source packaging.

## Install the macOS app from GitHub

[Download the Mac installer from Releases](https://github.com/vihaankalidindi/growthdesk/releases/latest) and choose `GrowthDesk-Apple-Silicon.pkg` under **Assets**. Open the PKG to install GrowthDesk in Applications. If macOS blocks the unnotarized installer, Control-click it and choose **Open**. The ZIP containing `GrowthDesk.app` is also available on the same page. The release includes its Python service; installing Python or Xcode is not required to run the downloaded app. This preview is built for Apple Silicon Macs and has not been authenticated against your broker accounts.

The GitHub Actions workflow builds and tests the Mac app, bundles its Python runtime, and attaches the PKG and ZIP to a release after a successful push to `main`. A failed build creates no release. Alpha versions use `0.<milestone>.<patch>`; increment the third number for bug fixes. `VERSION` sets the release tag, app version, and installer version together.

## Build from source (developers)

On macOS 14 or later with full Xcode and Python 3.11 or later:

```bash
bash Scripts/build-macos.sh
open dist/GrowthDesk.app
```

You can also open `Package.swift` in Xcode and run the `GrowthDesk` executable scheme. If Xcode cannot find a recent Python, set the scheme environment variable `GROWTHDESK_PYTHON` to its absolute path. The shell script selects `/Applications/Xcode.app` automatically when Command Line Tools is the system default; recent SwiftUI SDKs require the macro plugins bundled with full Xcode. The app starts a token-protected Python service bound to `127.0.0.1` and keeps its data in `~/Library/Application Support/GrowthDesk`. The shell script packages the Python code, reports, and in-app guides. The app is unsigned; macOS may ask you to allow a locally built app. GitHub Actions builds the downloadable SwiftUI app on a macOS runner; the Python service can also be tested in this Linux workspace.

Alpaca paper keys go into the app's **Brokers** page and are stored in macOS Keychain. Select **Paper**, then use **Orders** to generate a current ETF proposal during market hours. The default is manual approval. A proposal, a broker-accepted order, and a fill are separate states. Sync the Alpaca paper account from the app to import forward marks and fills. API calls require your own free Alpaca paper account. The app never asks for a broker password.

The **Local AI** page can use an Ollama model already downloaded on your Mac. Ollama is optional and is not bundled. It requires Ollama local-only mode. **Quick decision** works without Ollama: enter your proposed cash amount and a focus ticker, then read the short action and dated yield. Historical scenarios compare cash and capped, ATR-sized SPY/QQQ/selected-ticker positions across 500 seeded block-resampled paths. They can use previously cached history without a current quote. **Refresh research data** separately fetches dated public quotes and past cash distributions from Yahoo chart and the last filed annual diluted earnings from SEC companyfacts. These are not broker execution prices or a forward return forecast. The ten free public headline feeds are opt-in, and automatic checks run only for enabled feeds while the app is open. You choose which data sections are sent to local Ollama by selecting them and clicking Ask; no selection alone sends data. Broker credentials, broker positions, and orders are excluded. An ordinary question sends no GrowthDesk data when all sections are off. See [Local AI and sources](docs/LOCAL_AI.md) for setup, the complete source list, and limits.

Fidelity access is read-only through an approved SnapTrade Personal connection. For that optional feature, create a free SnapTrade Personal API key and save its two key values in the app's Keychain fields. The downloadable app includes the SnapTrade SDK. The app opens SnapTrade's connection portal and presents Fidelity signals as **“manual — place this yourself in Fidelity, the agent did not place it.”** Fidelity credentials are entered only in the approved portal. Broker keys persist in macOS Keychain; the native app passes them to its token-protected local service in memory when needed. The Brokers page can test Alpaca paper account access and market-data access separately without placing an order. [SnapTrade Personal setup](https://docs.snaptrade.com/docs/personal-api-key) · [Fidelity access status](https://docs.snaptrade.com/docs/broker-access-guide)

For Fidelity setup inside the app, open **Guide → Connect Fidelity** or use **Brokers → Full Fidelity guide**. Read-only broker positions can be shown in Positions after connecting, but are not yet copied into the separately entered **My stocks** list used by Local AI's portfolio review.

## Current implementation boundaries

| Milestone | State in this build |
| --- | --- |
| 1. Research | Five rule families defined; four historical ETF/stock tests and a benchmark reported; stock momentum and quality blocked for data bias; mean reversion failed. |
| 2. Paper | Historical simulator and reset audit run; Alpaca forward-paper sync is coded but awaits an account and new days. |
| 3. Risk | Independent admission module and limit tests pass locally. |
| 4. Brokers | Alpaca paper/live adapters, IBKR paper adapter, Fidelity read-only adapter coded; no authenticated broker end-to-end test in this workspace. |
| 5–7. Mac app and controls | Native SwiftUI project, read views, paper proposal/approval, Keychain fields, toggles and audit coded. macOS build remains to be run on a Mac. |
| 8. Live gate | Implemented and locked with zero forward evidence. No live order was sent. |
| 9. Monitoring | User-triggered paper/live sync, risk halt banner and recent performance summary; unattended alerts and scheduling are still absent. |
| 10. Handover | Four guides are bundled in the app and included as Markdown. |

- Only the **long ETF dual-momentum** entry rule is wired to the Alpaca order screen. Its entry is a broker bracket with a stop and target; a strategy-driven rotation or discretionary exit is not yet automated. New ETF entries are blocked while SPY or QQQ is already held. ETF trend is research and historical-paper eligible, but has no broker order scheduler. Cross-sectional stock momentum, quality, and ETF mean reversion remain blocked from paper admission for the reasons in the report. Defined-risk options and short-stock checks exist in the independent risk module, but option and short execution have no validated paper strategy or app order flow.
- The IBKR adapter uses the official local Client Portal Gateway for a paper DU account. The app can request an IBKR paper account snapshot after you enter the DU account ID, but no authenticated Gateway was available for an end-to-end test. The app does not yet route its Orders screen to IBKR.
- The app performs broker sync and signal generation on user action. Selecting a paper approval type as `auto` submits a generated proposal without another approval click; it does not start a background strategy schedule. Live auto remains locked by the gate. Monitoring and reports require an open app or a user-triggered sync; there is no unattended alert daemon. Only the optional feed reader polls automatically, when enabled.
- Historical paper fills include distributions through adjusted price data, but Alpaca's own paper environment says it does not simulate dividends. Forward Alpaca performance therefore needs careful interpretation when compared with a total-return SPY series. The simulator does not model latency, queue position, deep-book fills or market impact. Its partial-fill rule is a seeded approximation of Alpaca's documented 10% behavior.
- Yahoo's chart data is used for research and is not an official trading data SLA. If Yahoo daily history is unreachable, ETF signals, historical paper replay, Fidelity manual targets, and Alpaca paper sync can fall back to free Alpaca IEX adjusted daily bars using paper API keys. IEX covers one exchange, so its prices and volume can differ from consolidated history. The new research snapshot uses Yahoo's dated raw market price and distribution events, with Alpaca IEX quote fallback when paper keys exist and Yahoo's quote is unavailable or stale. Company valuation uses only SEC-filed historical fiscal-year diluted EPS; it is not a forecast. A failed provider or old quote is labeled as a real issue and results in no current-action suggestion. Research report refresh still requires Yahoo's longer history for 2008 and the fixed train period. Alpaca IEX quotes are used before a broker order proposal; the app blocks stale quotes and stale daily history. Free options quotes are not used for order submission.

The app never automates Fidelity's website or submits Fidelity orders. Fidelity's [Terms of Use](https://osip.fidelity.com/terms-of-use) restrict automated third-party access, and SnapTrade lists Fidelity as read-only.

Read the in-app guides or their source files: [User guide](docs/USER_GUIDE.md), [Strategy guide](docs/STRATEGIES.md), [Risk guide](docs/RISK.md), [Troubleshooting](docs/TROUBLESHOOTING.md).
