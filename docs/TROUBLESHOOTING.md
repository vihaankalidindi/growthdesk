# If something goes wrong

| What you see | What to check |
| --- | --- |
| The app cannot connect | Click **Retry** and read the startup message. If an older copy is still running, quit that copy and reopen **GrowthDesk** from Applications. The app selects a fresh private connection during startup. |
| A price is unavailable | In **Portfolio Advisor → Market check**, read the result beside Refresh and the Source and Data columns. Yahoo daily quotes are delayed. When neither source returns a usable price, check that ticker at your broker. |
| Alpaca paper cannot connect | **Brokers → Test paper connection** reports account access and data access separately. Check that both saved values came from the Paper Trading dashboard. |
| IBKR paper is unavailable | Open the official Gateway, sign into your DU paper account and check its local certificate. Delayed quotes can display in your broker account but cannot authorize an Orders ticket. |
| Generate shows no proposal | Read the reason in **Orders**. Check that an admitted ETF strategy is enabled and the broker reports an open session after 9:45 a.m. Eastern. A cash signal, stale price, working order, held ETF or risk limit may block the request. |
| A working order is partially filled or uncertain | Review the exact order ID, filled quantity and stop in your broker. Use **Sync paper account and order fills** or **Sync live account and order fills**. An uncertain request can have reached the broker. |
| Risk halts entry | Review the actual account and protective exits at the broker. Open **Risk & controls** with the broker and mode that triggered the halt. A reviewed drawdown halt can resume only within the remaining loss limit. Daily loss lockouts stay in place for that session. |
| A backtest or scenario cannot refresh | Open the saved report in **Strategies** or **Paper trading**. Market-data errors identify the source and ticker. First-time scenarios need shared price history for the requested tickers, SPY and QQQ. |
| A Fidelity account is missing | Open **Brokers → Open approved connection portal** and verify the active Fidelity read-only connection. Refresh the Positions snapshot after returning. |
| Ollama cannot answer | Open **Local AI → Check Ollama again**. Confirm a downloaded model up to 10B and restart Ollama after enabling its local-only setting. The status beside Ask explains timeouts, rejected requests and empty answers. |

The installer bundles the runtime. Source builds need full Xcode and the Python environment shown in the README. **Journal** exports the local audit without API keys. The downloaded historical reports remain readable if data sources go offline.
