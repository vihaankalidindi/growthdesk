# Strategy guide

The research engine uses daily adjusted histories. It observes a day's close, forms a rule decision, then simulates a fill at the next close with 10 basis points of adverse price movement per side. Figures are net of this allowance, before taxes and with zero cash interest. The development interval is 2003–2014 and the later evaluation interval is 2015–2026. No strategy parameter was fitted to the later interval, but that later result was read during paper admission, so it cannot serve as a fresh holdout again.

## Results and admission

The complete [backtest report](../backend/reports/backtests.md) gives total return, CAGR, Sharpe, Sortino, max drawdown, win rate, profit factor, trades, average holding sessions, and 2008/2020/2022 calendar returns. The report also gives the rule's reason for paper admission or rejection. The data is a small fixed symbol set, not a broad market survey.

- **Dual momentum:** compare SPY and QQQ trailing 252-session performance. Hold the stronger ETF only when its own trailing return is positive; otherwise hold cash. Its later research CAGR was 14.19%, Sharpe 0.77 and max drawdown 28.56%. It passed the historical paper screen, but the risk-limited historical paper replay earned far less than SPY buy and hold.
- **Cross-sectional momentum:** rank a small stock list by 12–1 month returns and scale by volatility. The later research result looked positive, but the list contains surviving companies chosen in 2026. This is survivorship bias. The strategy is blocked pending a point-in-time universe.

- **Quality/profitability:** the engine refuses to use today's fundamentals for past decisions. Dated, published historical fundamental values were unavailable in the free data used here, so no valid test or paper admission exists.
- **ETF trend:** uses a price trend filter and a Donchian breakout on liquid ETFs. The release evaluation showed CAGR 7.55%, Sharpe 0.68 and max drawdown 16.26%. It is available for historical replay and paper proposals when enabled.
- **ETF mean reversion:** Bollinger/RSI-style short-horizon trades on liquid ETFs, with a small allocation. The release evaluation showed CAGR 0.83% and Sharpe 0.42. The rule failed and is blocked.

The optional **Research stocks** screen compares up to 12 user-entered symbols on shared historical dates and the same 500 sampled paths. It ranks the worse-tail outcome before median return and shows losing-path frequency. This is a research comparison, not admission of the cross-sectional momentum strategy. Choosing stocks you already know today can bias historical results. Neither an Ollama explanation nor a saved lesson changes this status or authorizes a stock paper order.

Event-driven trades and volatility-risk-premium strategies were scoped for research only. There are no earnings gambles, meme-stock rules, or leveraged option sells in the application. Options and short stock have risk checks but no admitted trading strategy.

The screen required positive later return, Sharpe above 0.5, CAGR at least half of SPY's, and drawdown no worse than SPY's, plus clean historical inputs. It was tightened after seeing weak mean-reversion growth. This selection step makes the later interval a compromised holdout. Only new forward observations can give operational evidence, and even they cannot establish a guaranteed profit rate.

For context, momentum and profitability have academic evidence beyond this app's small tests: [dual momentum](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2042750), [time-series momentum](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2089463), and [gross profitability](https://www.nber.org/papers/w15940). Those studies use different universes and assumptions. Their figures should not be copied into an expected personal return.
