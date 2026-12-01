# User guide

GrowthDesk is a local research and paper-trading tool. Every trade can lose money. Its historical results do not forecast a future return.

## First run

1. Open the Strategies page and read why each rule passed or was blocked. The checked-in evaluation ends 2026-11-25. Refresh free history before using a new signal.
2. Open Paper trading and run the historical replay. Its simulated account is separate from Alpaca paper and from live brokerage money. It can be reset, and each reset remains in the audit log.
3. Create an Alpaca paper account and store its paper API keys in the app's Brokers page. Enable two-factor authentication at the broker. The keys stay in macOS Keychain.
4. Select Paper and Alpaca. During an open US session after 9:45 a.m. Eastern, open Orders and generate an ETF proposal. Review the proposed limit, protective stop, target, share count, and sizing reason. If paper approval is Manual, press Approve. A broker submission is not a fill.
5. Sync the paper account each trading day. Forward paper marks and broker-confirmed fills feed the live gate. A historical replay never counts toward it. Use a dedicated Alpaca paper account so external trades do not distort performance.

Only long ETF dual momentum can currently generate an Alpaca entry order. Its broker bracket has a protective stop and target, but strategy-driven rotation and discretionary exits are not automated. The app blocks another SPY/QQQ entry while either is held. The ETF trend rule is available in research and historical paper, but it does not drive the Orders screen. There is no unattended trading scheduler. Choosing Auto for paper ETFs removes the second approval click when you generate a signal; it does not run a timer.

## Read the dashboard

The Overview shows data date, forward paper days and fills, live gate reasons, a recent five-session paper summary, and the historical paper result beside SPY. Paper is colored green and live orange. The Paper page shows the simulated equity curve, drawdown, fills, costs, and SPY/QQQ comparisons. Positions reads the selected broker on demand; IBKR requires an authenticated local Gateway and a DU paper account ID. The Orders page distinguishes pending proposals, broker-accepted orders, fills, and uncertain status. Export local audit and paper histories from Journal.

Local AI offers a historical scenario comparison and optional explanations from an Ollama model installed on your Mac. It cannot place orders or choose an executable trade. The ten public feeds are disabled until you enable them. You can turn on automatic checks for selected feeds while the app is open. Results and headlines reach Ollama only after you select sections, preview the exact data, and confirm one question. [Local AI setup and source list](LOCAL_AI.md) explains the limits.

Paper profit does not prove this will make money live. The simulator assumes no market impact or price improvement and does not know queue position, deep-book fills, or real network latency. Alpaca paper itself does not simulate dividends; the historical simulator includes distributions through adjusted prices.

## Fidelity

Fidelity is read-only and manual. SnapTrade Personal provides a user-approved connection to balances, positions, and history. It may show delayed or cached data. GrowthDesk never signs into Fidelity or sends an order there. Its signal label is: **manual — place this yourself in Fidelity, the agent did not place it.** Check your account and current quote at Fidelity before placing anything yourself.

## Live gate

Live mode remains locked until there are at least 60 distinct forward paper days and 50 confirmed paper trades; paper Sharpe above 0.5, drawdown below 10%, and return above SPY over the same interval, or an explicit performance override after reading the full report; passing risk tests; your own live capital and maximum acceptable loss; warning acknowledgement; and your manual live switch. Live starts with manual approval for each type. Auto for a type requires 30 distinct days of live manual trading in that type with no risk breach. The app starts with no live capital amount and no live credentials.

Before acknowledging the full paper report, open it from Paper trading. The app records that view. A new paper mark makes the previous review stale, so open the report again before an override can apply. An override skips only the performance clause. It does not skip the paper time, trade count, risk tests, capital and loss settings, warning, or live switch. Set amounts that you can afford to lose; the app does not choose them for you.

## Data and privacy

The backend listens on localhost and requires the app's random bearer token. SQLite reports and audits stay on your Mac. API keys stay in Keychain. Market data leaves only when you choose a refresh, enable automatic checks for selected public feeds, sync a broker, read SnapTrade, or submit an order. A local Ollama question carries the question you typed and only a one-time snapshot you explicitly preview and approve. No Fidelity password is entered in the app. The only extra software for Fidelity reads is the optional maintained `snaptrade-python-sdk` package; the core app and research engine use no paid data subscription.
