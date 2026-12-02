# Risk guide

The risk engine is Python code separate from strategy signals. It blocks and logs entries that breach a limit. Stops limit planned loss but can execute worse after a price gap. An account can lose more than the amount calculated at entry.

## Entry limits

- At most 1% of account equity is planned risk on an entry. Whole-share size is based on `floor(risk dollars / stop distance)`, where the stop distance must be 1.5–2.5 times recent ATR. ATR means average true range, a measure of recent price movement. The order limit, rather than a favorable midpoint, is used for sizing.
- One position is at most 10% of equity by default, and at most five positions may be open by default. The app lets you lower or raise the position and count settings; the 1% entry risk ceiling remains hard.
- A 2% daily equity loss blocks new entries for the rest of the day. A 10% drawdown from the account peak halts new paper and live entries until you review the account and explicitly resume. The default drawdown threshold can be changed in the app. The global halt state persists on disk.
- Leverage is off by default. When enabled, it is capped at 2x and can apply only to ETFs. Short selling is off by default and is capped at 20% net short exposure. Neither option currently has an admitted execution strategy.
- Options checks accept only structures with a known maximum loss and sufficient collateral: vertical spreads, defined-risk iron condors, covered calls, and cash-secured puts. Naked short options are forbidden. Default maximum option allocation is 20% of equity. Options are not connected to an order adapter in this build.
- Entry is blocked in the first 15 minutes after market open. A held company's earnings-day entry requires a separately approved event strategy, which this build lacks. Entries need adequate average volume and a bid-ask spread below the configured cap. Only limit or stop-limit entries are accepted.

An Alpaca ETF proposal is rechecked against a fresh quote, current account equity, open positions, and the full risk module immediately before submission. The proposal expires after ten minutes. A single unresolved entry blocks another proposal so outstanding orders do not silently reuse the same cash or risk budget.

The **Positions → My portfolio risk view** is separate. It estimates the weight of manually entered holdings from public adjusted daily closes and your entered cash, then flags holdings above the configured single-position limit. It requires you to confirm that the manual position list is complete. Old or missing prices make the estimate incomplete. This view does not yet size a Fidelity order or pass a stock strategy into paper trading; always compare it with the actual Fidelity account before acting.

## Live controls

Live capital and maximum acceptable loss start unset. The live gate is detailed in the User guide. A maximum acceptable loss creates a persistent floor from the account equity observed when live monitoring begins. If it is reached, new entries halt. A configured capital amount also caps order size, even if the broker account holds more money. The tool cannot ring-fence a subaccount or force a broker to honor a loss ceiling after a gap.

The app records an attempted setting change even when it rejects it. Broker calls are logged without keys or response bodies. Order status can become uncertain after a network failure; an uncertain order is not sent again automatically. Check the broker by client order ID and resolve it before another entry.
