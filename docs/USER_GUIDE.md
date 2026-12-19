# GrowthDesk user guide

Open **GrowthDesk** from Applications. **Portfolio Advisor** checks prices and risk for holdings you enter. **Paper trading**, **Strategies** and **Orders** are the trading workspace. Open **Guide** from any screen for the step-by-step controls.

## First run

1. Open **Paper trading**. The saved replay shows simulated GrowthDesk equity beside SPY and QQQ. The report shows SPY underperformance. Click any metric tile for its definition.
2. Open **Strategies** and click **Refresh free data** to rerun the evaluation. Switch on a strategy that passed its paper screen. Choose the rule in **Paper trading**, then click **Run replay** and review the result. The replay has its own starting balance and audit. A reset keeps its earlier audit history.
3. If you want to review your actual holdings, open **Portfolio Advisor → My portfolio**. Enter a ticker, share count and optional average cost, or import a CSV with `ticker,shares,cost_basis`. Put cash or SPAXX under **Cash and completeness**. Click **Market check → Refresh market data**. The share price, source and last check appear in the table. When a feed cannot supply a price, the app identifies the ticker or displays the last dated value.

The historical report and guides open offline. Recalculating with uncached prices requires a connection to the free public sources. Paper profit does not prove this will make money live.

## Connect a practice account

In **Risk & controls**, leave **Account mode** on Paper and **Paper ETFs** on Manual. Select **Alpaca** in **Brokers**. On Alpaca's own **Paper Trading** dashboard, generate a paper key ID and secret. Save both in the separate paper fields, then click **Test paper connection**. The account and market-data checks each show their result. Keys are saved in macOS Keychain.

On an open US market session after 9:45 a.m. Eastern, open **Orders**, select **Dual momentum** or **ETF trend**, and click **Generate ETF proposal**. A proposal shows a ticker, planned size, limit, protective stop and target. Click **Approve and send** only once after reviewing the ticket. If the rule chooses cash, a limit blocks it, or the source is stale, you see the reason in Orders. Auto approval for Alpaca paper sends an eligible proposal on Generate. Use Manual to review every ticket.

| Status | What to check |
| --- | --- |
| Pending | Review and approve the draft or discard it. It expires after ten minutes. |
| Submitted | The broker received the order. Check actual fills and whether the stop is active. |
| Partially filled | Some shares traded. Review broker exit protection for that quantity. |
| Filled | The broker reported the complete fill. Check the position and its working exits. |
| Unknown | Open the broker, check the order by its ID, and sync. If it confirms no order exists, use **I checked the broker** in Orders when the review window has elapsed. |

Open **Monitoring** and enable it to sync account equity and order status every minute while GrowthDesk is open. Daily loss and drawdown alerts, completed-session summaries, and a weekly comparison appear there. Use **Paper trading → View full forward paper report** to inspect observed days and fills. Historical replay and IBKR paper fills do not count toward the Alpaca live gate.

## IBKR paper

Start and sign into the official Client Portal Gateway using your IBKR paper account. Enter the `DU` account ID in **Brokers**. If the Gateway uses its own TLS certificate, choose its public PEM certificate using **Choose Gateway certificate**. Use **Positions → Refresh from selected broker** to confirm the connection. In **Orders**, generate and approve a proposed ETF ticket for IBKR paper. A delayed feed or a broker request for additional confirmation blocks submission or requires checking IBKR. The Gateway session, market permissions and any free quote entitlement are controlled by IBKR. [IBKR Gateway setup](https://www.interactivebrokers.com/campus/ibkr-api-page/cpapi-v1/)

## Fidelity

In **Brokers**, select Fidelity. Create a SnapTrade Personal API key and save its client ID and consumer key in the app. Click **Open approved connection portal** and authorize the Fidelity read-only connection there. Return to Brokers and click **Read account**, then open **Positions → Refresh from selected broker**. Tickers and cost information come from the broker response, and public day changes carry their own source and time. Cash-equivalent rows such as SPAXX have cash values.

In **Orders**, a Fidelity signal is labeled **manual — place this yourself in Fidelity, the agent did not place it**. Compare it with your account before deciding. The broker snapshot and Portfolio Advisor's manually entered positions are separate. [SnapTrade Personal setup](https://docs.snaptrade.com/docs/personal-api-key)

## Research and Local AI

In **Local AI**, enter up to 12 tickers and click **Compare these stocks**. The historical scenario model compares the same 500 sampled paths, including a cash choice. **Quick decision** uses dated public research and your entered holdings and available cash to surface a position-limit review when applicable. Historical path frequency is a description of a simulation. If you have an installed Ollama model of 10B parameters or fewer, select the sections you want it to see and click **Ask with selected data**. Review these selections before each question. [Local AI guide](LOCAL_AI.md)

## Live checklist

In **Paper trading**, review the complete forward report. GrowthDesk requires at least 60 distinct completed Alpaca paper days and 50 completed entries it can attribute to its own proposals. The report must show Sharpe above 0.5, maximum drawdown below 10%, and a return above SPY, or you must explicitly override the performance result after reviewing the report. Passing independent risk tests, your saved capital and maximum loss, warning acknowledgement, and explicit live ETF enablement are also required. Live begins with manual approval. Auto requires 30 distinct live manual trading days for ETFs and no recorded risk breaches. [Risk guide](RISK.md)
