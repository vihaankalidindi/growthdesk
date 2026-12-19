# Historical paper replay

2015-01-02 to 2026-12-18 using dual momentum on SPY and QQQ with $100,000 simulated cash and the default risk engine. This is a replay of observed prices. It supplies no forward-paper days toward the live gate.

| Result | Paper agent | Buy and hold SPY | Buy and hold QQQ |
| --- | ---: | ---: | ---: |
| Ending equity | $106,594 | $438,620 | $727,594 |
| Total return | 6.59% | 338.62% | 627.59% |

Paper Sharpe 0.49, Sortino 0.66, maximum drawdown 1.84%, completed-sale win rate 48.28%, profit factor 1.43, 171 fills.

**The paper agent underperformed buy and hold SPY. Live trading remains disabled.**

Adjusted prices incorporate dividend returns without separate cash credits. The model uses daily bars, spread and ATR slippage, and estimated sell fees. It assumes no price improvement or market impact. There is no queue position, latency, opening-window, or deep-book model. Ten percent of eligible orders of at least two shares fill partially by seeded random draw. Paper profit does not prove this will make money live.

Full fills are in paper_fills.csv. Signal, risk, fill, and reset events are in paper_audit.csv.
