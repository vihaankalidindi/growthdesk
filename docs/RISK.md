# Risk guide

GrowthDesk checks the strategy, quote, account and risk limits before offering or sending an order. A stop controls planned loss. Realized loss can be larger after a gap or a partial fill.

- New entries risk at most **1% of account equity**, sized from a stop 1.5 to 2.5 times average true range. Average true range measures recent price movement. Position size uses the worst permitted entry, available cash and available exposure.
- A **2% daily loss** blocks further entries that session. A **10% default drawdown** from peak equity halts every new broker entry until reviewed. A halt preserves existing orders at the broker, including protective exits. Review the triggering account and mode before resuming.
- The defaults cap a position at **10% of equity** and allow **5 positions**. Leverage is off by default and can be enabled up to 2× for ETFs only. A live ticket also uses your configured capital and remaining maximum-loss budget.
- Option allocation defaults to **20%**. The risk engine tests defined-risk spreads and collateral requirements. Net short exposure is hard-capped at **20%**. Stocks, options and shorts stay locked for order entry because their routes lack validated strategies.
- The entry needs a current quote, sufficient volume, acceptable spread and a limit or stop-limit price. Entries are blocked in the opening 15 minutes and on held stock earnings days unless an approved strategy explicitly allows them. The shipped ETF rules do not request those exceptions.

Manual proposals expire after ten minutes. Risk and account checks repeat at approval. A changed size or materially changed quote requires a new ticket. An uncertain submission blocks additional entries until reconciliation. The broker can activate bracket exits only after the entry fills completely. Verify working stops when a fill is partial. [Alpaca order rules](https://docs.alpaca.markets/us/docs/orders-at-alpaca)

Paper and live orders are separated. Historical replays use simulated cash, adjusted prices with distributions, estimated fees and daily price ranges. They assume no queue position, latency, deep-book fills or impact. Risk limits affect the replay, but daily historical bars cannot verify intraday behavior. Historical profit and a successful broker connection are insufficient to authorize live trading. See the live gates in the [user guide](USER_GUIDE.md).
