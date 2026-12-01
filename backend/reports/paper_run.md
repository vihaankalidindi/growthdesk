# Historical paper replay

2015-01-02 to 2026-11-25 using dual momentum on SPY and QQQ with $100,000 simulated cash and the default risk engine. This is a replay of observed prices. It supplies no forward-paper days toward the live gate.

| Result | Paper agent | Buy and hold SPY | Buy and hold QQQ |
| --- | ---: | ---: | ---: |
| Ending equity | $114,587 | $430,769 | $680,400 |
| Total return | 14.59% | 330.77% | 580.40% |

Paper Sharpe 0.58, Sortino 0.78, maximum drawdown 3.14%, completed-sale win rate 46.88%, profit factor 3.22, 60 fills.

**The paper agent underperformed buy and hold SPY. Live trading remains disabled.**

Adjusted prices include dividends. No queue position, latency, deep-book fill, price improvement, or market impact is modeled. Ten percent of eligible orders fill partially by seeded random draw. Paper profit does not prove this will make money live.

Full fills are in paper_fills.csv. Signal, risk, fill, and reset events are in paper_audit.csv.
