# Fixed-period strategy evaluation

Generated 2026-12-19T06:12:59+00:00. Adjusted daily histories came from Yahoo Finance chart. The common sample is 2000-01-03 to 2026-12-18. Rules were fixed before running this report. The research engine starts in cash, observes a close, then fills at the next close with 10 basis points of adverse price movement on each side. It models no market impact, taxes, or interest on cash. Adjusted prices include distributions in total-return changes. The 2026 stock list contains survivors and cannot validate a stock-selection strategy.

Development period 2003-01-01 to 2014-12-31. Later evaluation begins 2015-01-01. The later period was not used to fit rule parameters. Its results were inspected when choosing which rules may enter paper, so it is no longer untouched evidence. A passing historical screen is not a live-profit forecast.

The paper review screen requires a positive later return, later Sharpe above 0.5, later CAGR of at least half the SPY CAGR, and later maximum drawdown no greater than SPY. Stock selection also requires a point-in-time universe. Profitability selection requires historical fundamentals with publication dates. This screen was tightened after the first report exposed weak mean-reversion growth, so the later period is no longer an untouched holdout. Forward paper observations are required before any live gate can pass.

| Rule | Later result | CAGR | Sharpe | Sortino | Max drawdown | Win rate | Profit factor | Fills | Avg hold | Paper status |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Buy Hold Spy | 338.62% | 13.19% | 0.79 | 1.11 | 33.72% | n/a | n/a | 1 | n/a | Blocked |
| Dual Momentum | 392.04% | 14.28% | 0.78 | 1.09 | 28.56% | 71.43% | 5.61 | 43 | 128.00 | Enabled |
| Cross Sectional Momentum | 311.33% | 12.58% | 0.69 | 0.98 | 36.03% | 79.15% | 2.42 | 450 | 305.80 | Blocked |
| Quality Profitability | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | Blocked |
| Etf Trend | 138.49% | 7.55% | 0.68 | 0.93 | 16.26% | 75.47% | 4.87 | 84 | 131.42 | Enabled |
| Etf Mean Reversion | 10.41% | 0.83% | 0.42 | 0.59 | 4.05% | 69.87% | 1.82 | 300 | 4.70 | Blocked |

| Rule | 2008 return | 2020 return | 2022 return | Development CAGR | Later CAGR | Conclusion |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Buy Hold Spy | -36.79% | 18.33% | -18.18% | 9.13% | 13.19% | Comparison benchmark. |
| Dual Momentum | -15.58% | 48.41% | -19.38% | 10.83% | 14.28% | Passed positive-return, Sharpe > 0.5, half-SPY-CAGR, and SPY-drawdown review screen. |
| Cross Sectional Momentum | -29.59% | 21.05% | -20.41% | 13.11% | 12.58% | Static list of surviving 2026 stocks creates survivorship bias. A point-in-time universe is required. |
| Quality Profitability | n/a | n/a | n/a | n/a | n/a | No point-in-time published profitability history was available. Current fundamentals would leak future information into this test. |
| Etf Trend | -3.07% | 15.89% | -7.90% | 5.40% | 7.55% | Passed positive-return, Sharpe > 0.5, half-SPY-CAGR, and SPY-drawdown review screen. |
| Etf Mean Reversion | -3.59% | -2.18% | -0.29% | 0.13% | 0.83% | Failed the out-of-sample review screen. |

Numbers are nominal and net of assumed trading costs. Win rate, profit factor, and holding period refer to completed sale events. An open position's unrealized return is reflected in equity but not sale statistics. The rules use fixed ETF and stock sets, and results can change with a different universe or data provider.

Sources. [Yahoo Finance chart](https://finance.yahoo.com/), [dual momentum study](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2042750), [time-series momentum study](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2089463), [gross profitability study](https://www.nber.org/papers/w15940).
