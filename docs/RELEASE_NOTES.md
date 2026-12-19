# GrowthDesk 1.0.0

- One Apple Silicon app includes the trading workspace and Portfolio Advisor. The launcher uses a private local connection and handles older launchers during upgrade.
- Market check reports results beside Refresh, falls back from Nasdaq to Yahoo Finance, and labels delayed or unavailable quotes.
- Orders supports Alpaca and IBKR paper proposals. It shows partial fills and records order status in Journal. Fidelity account data remains read-only and its handoff is manual.
- Background checks while the app is open report outages, loss-limit halts and paper performance. Historical paper fills now model protective stops and profit targets.
- Live trading remains locked until the required forward evidence, limits and approvals are in place. Stock, short and options order entry remains locked pending validation. The historical paper replay underperformed SPY.

Install the PKG, then open **GrowthDesk** from Applications. macOS may prompt you to Control-click and choose **Open**. The Apple Silicon installer includes Python. See **Guide → Start paper trading** for the first run and **Brokers** for optional connections.
