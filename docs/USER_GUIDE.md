# GrowthDesk user guide

GrowthDesk is a paper-first trading tool. Every trade can lose money. A stop can fill beyond its price after a gap. The app does not promise a return.

## Start with one Alpaca paper trade

1. In **Risk & controls**, set **Account mode → Paper** and keep **Paper ETFs → Manual**. In **Brokers**, select **Alpaca**. Paper Auto removes the second approval click, so use Manual while learning.
2. In Alpaca's **Paper Trading** dashboard, find its **API Keys**. In GrowthDesk **Brokers**, save the paper key ID and paper secret in their separate fields. Live keys are not needed. Click **Test paper connection**. Both **Paper account** and **Market data** should say **Connected**. If one fails, read that message before replacing keys.
3. On a US trading day from **9:45 a.m. to 4:00 p.m. Eastern**, open **Orders**. The page shows the last cached SPY/QQQ rule target and reasons a proposal might be unavailable. Click **Generate ETF proposal** once to refresh the data and check the broker account, quote, existing holdings, and risk limits. A cash target or blocked trade creates no proposal.
4. If a proposal appears, read the ETF, share count, limit price, protective stop, target, and sizing reason. With Manual approval, click **Approve and send to Alpaca** only if you accept the paper order. A broker-accepted order may still be unfilled.
5. Check Alpaca's paper order page or refresh **Positions** to see whether it filled. After a completed trading session, click **Sync paper account** on **Paper trading** to import observed paper equity and confirmed GrowthDesk fills. Syncing without a new completed session or fill may leave the forward report unchanged.

You do not need Ollama, Fidelity, a historical replay, or live keys for these steps. Alpaca is a separate sandbox broker for simulated forward orders. The app does not run an unattended strategy timer; you press Generate when you want a new paper proposal. The **Historical paper replay** is a fixed SPY/QQQ test over past dates; rerunning the same data and seed gives the same chart. It does not trade in Alpaca or advance the live gate.

## Add your stocks and compare research

Open **Positions → My stocks**. Enter one lot at a time: ticker `AAPL`, shares `1.2`, and purchase date in `MM.DD.YYYY` format, for example `11.15.2026`. This private list is stored on your Mac, separate from broker and paper positions. You can remove an entry without selling anything. Enter available cash, including zero, and mark the list complete only if it includes every position in that account. **Refresh public research prices** updates the concentration estimate using dated raw public quotes when available, otherwise cached adjusted closes. It is not a broker trade ticket.

Click **Research ticker** beside a holding to compare it, or open **Local AI → Compare my stocks** to compare all entered holdings. You can also type up to 12 tickers separated by commas and press **Compare these stocks**. The comparison uses the same 500 historical scenario paths and shared dates for every ticker. The rank starts with the better bad-tail result, then fewer losing paths, then median return. It also names a conservative historical choice that can be **cash**. It shows when the data ends and whether it is stale. The five sample tickers are only an example set of surviving companies, so neither they nor a personal watchlist validate a stock-picking strategy.

The stock-selection strategy remains blocked by survivorship bias. **No stock paper order or stock Fidelity ticket is generated from the comparison.** The existing paper order flow still considers only long SPY/QQQ ETFs. This prevents an attractive simulation rank from silently becoming a real-money instruction.

Click **Local AI → Refresh research data** for current research facts. Each ticker shows a quote price, source and time, past cash-distribution yield where available, and a historical SEC-filed earnings ratio for companies where available. Read the **What to do next** card: it states Hold, Watch, Review trim, or No action, and explains why in plain language. A trim review is possible only when a confirmed complete manual account and current quotes show a holding over your position limit. A missing or stale quote blocks a current-action suggestion. No stock buy is generated from an unvalidated strategy. Fidelity remains manual; GrowthDesk has not placed an order.

For a faster answer, use **Local AI → Quick decision**. Enter the amount of cash you are considering and a focus ticker such as `SCHD`, then click **What should I do?** The app fetches the focus ticker's dated market facts, shows its past-year cash-distribution yield when available, and states a short action. It does not need Ollama for this step. If a matching historical comparison exists, a positive-path percentage is shown as a description of that simulation, **not** as future success odds. GrowthDesk does not have a calibrated probability that a new stock trade will work.

To ask local Ollama about your actual manual holdings, select **My shares, cash, and risk limits** and click **Ask with selected data**, or click the direct **Ask Ollama with my portfolio** button. That click sends the chosen data to Ollama on this Mac for one question. Your chosen sections and model remain selected across tabs and app launches. The model explains the rules-based action; it cannot invent an order or execute one. You may share public research without selecting the private portfolio.

Click a paper performance tile such as **Net Sharpe**, **Profit factor**, or **Max drawdown** to read what it measures, how GrowthDesk considers it, and why a single number is insufficient. The **Paper trading → Decision notebook** explains historical replay entries in two or three simple sentences and reviews closed exits. It stores test ideas, not changes to the trading rules. To ask Ollama to analyze those notes, select Decision notes and click Ask. You may save a short model answer locally for later questions that include that section.

## What the order statuses mean

| Term | Meaning |
| --- | --- |
| Signal | The rule currently targets SPY, QQQ, or cash. |
| Proposal | A draft order in GrowthDesk. Nothing has been sent to Alpaca. |
| Submitted | Alpaca accepted the request. It may still be open or unfilled. |
| Filled | Alpaca reports that shares traded. Check the position and protective orders at the broker. |
| Unknown | A timed-out request may have reached Alpaca. Check Alpaca before trying again. |

The limit controls the entry price; the stop and target are part of the bracket order. The stop limits intended risk but cannot guarantee the exit price. Risk checks can block an entry even when the strategy targets an ETF. GrowthDesk does not automatically rotate or exit a position when the strategy target changes; check the broker's actual positions and orders.

## Which buttons trade, and which do not

| Button | What it does |
| --- | --- |
| **Generate ETF proposal** in Orders | Checks for a SPY/QQQ ETF entry. With Paper ETFs set to Manual, it creates a proposal. With Auto, it may send the order without a second click. |
| **Approve and send to Alpaca** in Orders | Sends a pending manual proposal after risk checks run again. |
| **Run replay** in Paper trading | Resets and reruns an isolated historical simulation. It does not use Alpaca or advance the live gate. |
| **Run 500 scenarios** in Local AI | Compares historical possible paths. It does not create an order. |
| **Sync paper account** in Paper trading | Reads Alpaca paper equity, orders, and confirmed fills. It does not create an order. |
| **Test paper connection** in Brokers | Checks account and market-data access. It does not create an order. |

Only long SPY/QQQ ETF entries are wired to Alpaca Orders in the current source build. The other strategy, stock, short, and options controls do not make those orders available. The stock momentum research was blocked because its historical stock list was selected with hindsight. The historical ETF trend rule is not connected to the Orders button.

## If Generate gives no proposal

Read the rule status and the message beside **Generate ETF proposal**. Check that Paper and Alpaca are selected and **Brokers → Test paper connection** passes. The app requires an open US session after 9:45 a.m. Eastern, fresh daily history, an Alpaca IEX quote, and room under its risk limits. The rule may choose cash or block an entry when SPY or QQQ is already held. Repeated clicks do not change a blocked decision. If an order says **Unknown**, check its client order ID at Alpaca before resubmitting.

## Fidelity and live trading

Fidelity is read-only through an approved SnapTrade Personal connection. A Fidelity signal is labeled **manual — place this yourself in Fidelity, the agent did not place it**. GrowthDesk never signs into Fidelity or sends an order there.

To connect it: (1) Create a SnapTrade Personal API key using [SnapTrade's Personal setup](https://docs.snaptrade.com/docs/personal-api-key). (2) In GrowthDesk **Brokers**, select Fidelity, save the Personal client ID and consumer key in their separate Keychain fields, and click **Open approved connection portal**. (3) Choose Fidelity and approve the link in that portal, then return to GrowthDesk and click **Read account**. (4) Open **Positions → Refresh from selected broker** to inspect the read-only snapshot. If zero accounts appear, check the SnapTrade portal connection. GrowthDesk does not import those positions into **My stocks** yet; enter them separately for the Local AI portfolio review. Enter any Fidelity credentials only in the approved portal, never in GrowthDesk.

Live trading remains locked until at least 60 distinct forward paper days **and** 50 confirmed GrowthDesk paper trades, a paper performance review or explicit performance override, passing risk tests, your entered live capital and maximum acceptable loss, warning acknowledgement, and manual enablement. Live starts with manual approval. An override does not skip time, trade count, or risk gates. Read the **Risk guide** before considering live mode.

## Data and privacy

Broker keys persist in macOS Keychain. The native app passes them to its token-protected localhost service in memory; it does not save them in project files or logs. Market and broker requests go only to the providers you use. Manually entered holdings and cash stay in the local settings database until you select the private portfolio section and click Ask. Broker credentials, broker positions, orders, and forward paper balances are not attached. Public research, scenarios, source headlines, and historical paper notes are sent only when their sections are selected and you click Ask. Section choices and question drafts persist locally, so check them before each question. The ten public feeds stay off until enabled. Paper profit and historical scenarios do not prove future live profit.
