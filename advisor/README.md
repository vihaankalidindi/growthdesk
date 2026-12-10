# GrowthDesk Advisor — 1.0.0 Alpha

This is the new **guide-only** GrowthDesk direction. It uses the existing tree icon, dark palette, mint accents, cards, and navigation style. It is separate from the existing native trading app while the new direction is reviewed. **It cannot connect to a broker or place an order.** Phase 5 adds reported decision history, small preference adjustments, an illustrative SPY comparison, and a weekly note. A Top Pick cannot promise growth or profit.

## Open on a Mac

For the Apple Silicon release, download **GrowthDesk-Advisor-Apple-Silicon-1.0.0-alpha.1.pkg** from the GitHub Releases page and install it. Open **GrowthDesk Advisor** from Applications; a small native launcher window starts the local service and opens your browser. Click **Open dashboard** or click the app icon again to bring the dashboard forward. The installer bundles Python and the app's packages. It is ad-hoc signed but not Apple notarized, so macOS may require Control-click → **Open**. Quitting the GrowthDesk Advisor app stops the local service it started. Your portfolio database stays in your Mac's Application Support folder. If the launcher says an older service is running, quit any old **GrowthDesk Advisor** process in Activity Monitor and click **Open dashboard** again. Reload the browser page after switching services. An old service can keep running after an installer replaces its files and can return an outdated Market check response.

The source download is also usable without the installer:

Download the project folder to your Mac. Install Python 3.11–3.14 if you do not already have it; with Homebrew, `brew install python@3.13` is the simplest option. Double-click **Start GrowthDesk Advisor.command** in the project folder. The first run creates a private Python environment and downloads the free packages, then opens the dashboard in your browser. Leave the Terminal window open while using the app. Press **Control-C** in that window to stop it. Later launches reuse the installed packages.

If macOS blocks the downloaded command file, Control-click it in Finder and choose **Open**. The advisor remains local to your Mac. The launcher does not install Ollama or download a model.

To run it manually from Terminal instead:

```sh
cd path/to/growthdesk/advisor
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m growthdesk_advisor.run
```

Open **http://127.0.0.1:8766** in your browser for the manual run. Copy `config.example.json` to `config.json` only if you need to change the local port, switch `market_provider` from `nasdaq` to `yahoo`, or use a different local Ollama port. You do not need an `.env` file for these free sources.

Your profile, holdings, and dated market cache are stored in `~/Library/Application Support/GrowthDeskAdvisor/portfolio.sqlite` on macOS. The app binds to localhost and has no user account, cloud service, or brokerage connection. The app never logs portfolio entries in its HTTP access log. Do not expose the local server to other computers. **When you click Refresh market data, only saved tickers are sent to the market sources.** Nasdaq is the default; if its public quote fails, the app tries Yahoo Finance's delayed daily feed and labels that source beside the ticker. You can select Yahoo as the primary source in `config.json`. Nasdaq ETF distribution estimates also use Yahoo Finance dividend events when available. Public endpoints can change or block requests.

## First use

1. In **My goals & limits**, choose risk comfort, time horizon, a growth goal, and concentration limits. Save.
2. In **My portfolio**, enter a ticker and share count. Average cost per share is optional. Edit or remove a row at any time. Enter your cash or SPAXX balance in **Cash and completeness**; do not add SPAXX as a stock ticker.
3. For many holdings, choose a UTF-8 CSV with `ticker,shares,cost_basis` columns and click **Import CSV**. `cost_basis` can be blank. The import adds only new tickers; it either accepts every row or accepts none.
4. When all relevant holdings and cash are entered, check **I have entered my relevant holdings and cash** and save. GrowthDesk clears this confirmation if you edit the holdings, so you can review the account picture again before getting another Top Pick.
5. In **Market check**, click **Refresh market data**. The app rechecks up to 20 saved tickers per click (three at a time), even if a quote was checked recently. If more remain, click again. When Nasdaq fails, Yahoo daily data is tried and labeled as delayed. If both fail, the affected ticker and error appear above the table; a previous quote stays visible with a delay warning. Background checks reuse successful results for 15 minutes.
6. In **One move to review**, click **Check my holdings**. This refreshes due prices and shows one Top Pick plus up to two other choices. Open **Why am I seeing this?** to see the exact figures, assumptions, tax warning, and what could make it wrong. The result is saved locally and expires when holdings, cash, limits, or quotes change.
7. In **Monitoring**, choose your time zone, quiet hours, and notification destination, then enable and save if you want background checks. Monitoring starts **off**. **Check now** tells you why a check did or did not run. No market data is fetched by the monitor when it is off.
8. After reviewing a Top Pick, click **Done — I chose this**, **Dismiss**, or **Remind me later**. You can select a short reason. “Done” is only your report; GrowthDesk cannot see a Fidelity order. A reminder becomes eligible after 24 hours and waits for the next market-hour check. It uses the same notification cap and quiet hours as Monitoring, and only runs while Monitoring is enabled. Recheck old suggestions before acting.
9. In **Progress**, see what your reported choices have taught the bounded ordering. Reset these choices at any time. **Refresh comparison** checks your holdings and SPY, then shows price-only lookbacks using today's shares and constant cash. **Update weekly note** summarizes cached facts in fewer than 200 words; refresh the market first if you want newer observations.

## Background monitoring on a Mac

The Python service keeps running if you close the browser, but stops if you close its Terminal window. To run it after login without keeping Terminal open, first set up the `.venv` above, stop the Terminal service with Control-C, then run from the `advisor` folder:

```sh
bash Scripts/monitor-macos.sh
```

The script installs a **per-user macOS LaunchAgent** that runs the same localhost service. Open `http://127.0.0.1:8766` whenever you want the dashboard. To stop and remove the background service, run `bash Scripts/monitor-macos.sh --remove`. This leaves your portfolio database in place. Enable or disable actual market monitoring in the dashboard; installing the LaunchAgent alone does not turn it on.

When enabled, a scheduler checks every five minutes during normal US stock-market hours. It skips common NYSE holidays and early closes, your quiet hours, incomplete portfolios, and delayed or missing prices. It does not ask Ollama or place trades. A still-active warning is sent only once until it resolves and appears again. The default cap is **2 notifications per day** and **24 hours between alerts for the same ticker**. Exceptional exchange closures may not be known in advance. The Yahoo adapter marks its feed as delayed, so it may not qualify for background alerts; the default Nasdaq adapter is better suited to monitoring when it supplies fresh quotes. The Monitoring page shows the last check, delivery error, and notification time.

Local macOS Notification Center is the default. For optional **ntfy** or **SMTP email**, copy `.env.example` to `.env` and fill the relevant variables before enabling that channel in the dashboard; `.env` is gitignored. ntfy uses `ntfy.sh`, where a topic without access controls may be readable by someone who knows or guesses it. Use a long random topic and access controls if you choose it. If local or ntfy delivery fails and SMTP is configured, email is the fallback. The outgoing message is a generic reminder with **no ticker, holdings, balance, price, or recommendation**. Phone notifications cannot open this Mac-only localhost dashboard; open GrowthDesk on your Mac to review the evidence.

## Optional local AI

GrowthDesk can use **Ollama already installed on your Mac**. Start Ollama and download a model with **10 billion parameters or fewer**. The model menu shows eligible installed models; unknown sizes and larger models are hidden and blocked by the backend. Choose one, then turn on **Data sharing** if you want the model involved. The model choice and switch are saved locally. Sharing is **off by default**. Clicking **Check my holdings** is the only action that sends review data to Ollama. Turning sharing off clears the saved AI result.

Only the bounded choices, their numeric evidence and tax flags, your risk comfort/time horizon, and aggregate reported decision preferences go to `127.0.0.1:11434` when you explicitly enable sharing and request a check. The app does not send raw decision history, raw headlines, free-text goals, your full holdings list, or brokerage credentials to the model. It accepts only a choice ID and a small set of explanation topics back; the final two-sentence explanation uses checked templates and figures, never model-written claims. If Ollama fails, times out, returns HTTP 400, or gives no usable answer, GrowthDesk shows a clearly labeled **rules-only** result. It retries an HTTP 400 once without the optional `think` flag for older Ollama builds. The app never installs or downloads a model automatically.

The current rules can propose **hold** or an **illustrative trim** of a holding that exceeds your saved position or sector limit. They cannot establish that buying a stock will improve returns, so buy/add/sell ideas are not fabricated from a price chart. Suggested share size assumes sale proceeds remain in your account as cash and that the entered holdings and cash represent the account being reviewed; unrecorded assets change the calculation. Confidence means confidence in the completeness of this risk check, **not** a probability of profit. Selling can create taxes; purchase dates and tax lots are not yet collected, so GrowthDesk cannot calculate the actual tax bill. Confirm the quote and full account details yourself before acting.

The dashboard shows a full portfolio value and weights only when **every holding** has a price. A priced subtotal is labeled partial. It checks your saved position and sector limits only when the needed inputs exist. Sector checks cover directly held stocks; the free feeds do not measure the sectors inside an ETF. A large one-day move and an upcoming earnings date can also create fact-based signals, but the current free adapters do not supply earnings dates or news, so those event checks cannot fire yet. A signal is an observation, **not** a buy/sell suggestion.

The “current holdings lookback” uses today's shares on at least 60 common days of historical prices to calculate price return, annualized volatility, and largest drop from a prior peak. It **is not your actual past portfolio return**: it excludes cash flows, past trades, distributions, fees, and taxes. Quoted dividend yield is shown when supplied. For ETFs such as SCHD, the app may show **TTM distribution yield** from the last 365 days of Yahoo dividend events divided by today's quote; this is neither the forward yield nor guaranteed future income. Missing yields stay blank. Recorded purchase cost is **not** current value. Investing involves risk of loss.

## Test

```sh
python -m unittest discover -s tests -v
```

The Progress comparison applies **today's shares and constant cash** to common past prices and compares that static basket against SPY. It shows 1-week, 1-month, 3-month, and 1-year windows when enough recent shared history exists. It excludes historical trades, deposits, dividends, fees, taxes, and cash interest. It is **not an actual portfolio return**, a record of whether a recommendation worked, or evidence of future results. The weekly note uses available cached facts and labels unavailable earnings dates and news. Automatic weekly generation requires Monitoring to be enabled and the local service running; manual generation does not.

Reported Done and Dismiss choices can change the ordering of already supported risk-review choices by at most 10% after three choices of a type. They cannot change your saved hard limits, invent a new trade type, or verify that you made a trade. Resetting clears the reports and learned preferences. No later phase has been implemented here.
