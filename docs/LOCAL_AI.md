# Local AI, scenarios, and source feeds

The Local AI page is optional. It talks to an Ollama model already installed on your Mac through `127.0.0.1:11434`. GrowthDesk does not download a model, include a paid data service, grant the model order controls, or let its answers bypass the trading risk engine. Every trade can lose money. A model cannot always know the best action.

## Set up Ollama

1. Install Ollama from [its official site](https://ollama.com/download), open it, and download a **local** model in Ollama. GrowthDesk does not need an Ollama API key.
2. In GrowthDesk, open **Local AI** and click **Enable local-only mode**. This writes `disable_ollama_cloud: true` to `~/.ollama/server.json`, preserving other settings. Restart Ollama to apply it.
3. Click **Check Ollama** and choose a downloaded model. GrowthDesk filters cloud-named and zero-byte models. If no model appears, pull one with Ollama first.

The app connects only to Ollama on loopback. Ollama's own local-only setting must be active. Restart Ollama after changing it. If Ollama is unavailable, historical scenarios and the source list still work.

## Control exactly what the model sees

Choose a downloaded model, type a question, and select any data sections you want: **stock comparison**, **refreshed public market facts**, **my private portfolio**, **strategy research**, **latest single-ticker scenario**, **historical paper decision notes**, and/or **selected source headlines**. Click **Ask with selected data** to send only those selected sections with this question to Ollama on your Mac. Clear all switches and click **Ask without GrowthDesk data** for an ordinary question. No separate preview or confirmation is required. Merely selecting a section does not send data; clicking Ask does. The selected model, question draft, tickers, cash amount, and section switches persist locally between tabs and app launches.

Strategy results include research admission outcomes and historical simulation metrics. They exclude the forward Alpaca account and live gate. The stock and scenario snapshots include dated public prices and hypothetical outcome statistics. The private portfolio section adds your manually entered shares, purchase dates, cash, risk limits, current research facts, and the rules-based action review. Because section switches stay selected, check them before pressing Ask. Broker credentials, broker positions, and orders remain excluded. Feed sharing includes up to five cached headlines from each enabled source. The model's output is an explanation, not an order or an independent source of fresh quotes. Verify source dates and original announcements before using an explanation.

You can save up to the first 1,200 characters of a model answer as a local research note. Selecting **decision notes** and clicking Ask can include recent saved notes in that question. Notes are hypotheses to test, not training data or permission to change a strategy. A note can repeat personal details you typed into a question, so check saved notes before selecting that section. No note is shared merely by saving it.

## Compare a personal stock list

Enter up to 12 comma-separated ticker symbols in **Research stocks**, or click **Research ticker** beside a private holding in Positions. **Compare these stocks** loads public daily price history and runs the same seeded 500 historical paths across the shared dates for every ticker, alongside SPY, QQQ, and cash. It ranks the chosen stocks by the better tenth-percentile outcome, then fewer losing paths, then historical median. Click **Ask Ollama about this public comparison** if you want an explanation. That click sends public market data and ticker symbols, but no ownership quantities or purchase dates.

This list is chosen today and may contain only surviving companies. Rankings are exploratory and are not validated stock trade signals. The current app does not place stock paper orders or generate Fidelity stock tickets from them. Only the admitted long SPY/QQQ ETF rule can create an Alpaca order proposal.

## Refresh current research and review actions

In **Local AI → Current research and actions**, click **Refresh research data**. GrowthDesk requests a dated raw regular-market price and past cash distributions for each watchlist or manual-holding ticker from the free Yahoo chart endpoint. If a quote is absent or old and Alpaca paper keys are available, it tries a free IEX quote. For US companies it obtains the last filed fiscal-year diluted earnings from SEC companyfacts and shows a price-to-that-earnings ratio when earnings are positive. For an ETF such as SCHD, it shows a backward-looking cash-distribution yield instead of a company payout ratio. These are dated research facts, not fill prices, future dividends, or a fair-value estimate. Each ticker shows its source, quote time, and an actual provider or freshness problem if one occurred.

The action card is made by code using your confirmed manual portfolio and position limit, not invented by Ollama. A current quote and complete holdings/cash allow a **Hold / no new order** or a **Review trim** when a position exceeds the configured cap. Otherwise it displays **No action** with the reason. Unowned stocks are **Watch** only because no stock entry strategy has passed paper admission. An approximate trim amount is a risk review, not an executable ticket; check the broker quote, shares, and tax effects yourself. If you use Fidelity, any trade is manual and GrowthDesk did not place it.

To have Ollama explain your portfolio, click **Ask Ollama with my portfolio** or select the private portfolio section and click Ask. That click sends your entered holdings, cash, risk settings, and dated facts to local Ollama for one question. A public-only market-facts section is also available. Missing valuation figures are not treated as blockers for a price-based risk review, but a missing or stale quote or incomplete portfolio is a real blocker for a sized action. GrowthDesk does not promise an optimal trade or a profit.

## Quick decision for an amount of cash

In **Local AI → Quick decision**, enter an amount such as `$30` and an optional focus ticker such as `SCHD`, then click **What should I do?** GrowthDesk refreshes the public facts if needed and immediately shows a short rules-based action. The focus ticker is fetched even if it is not in the saved stock list, so SCHD's past-year cash distributions and dated yield appear directly when the Yahoo chart provides them. This yield is backward-looking and is not a promised future income rate. **Ask Ollama with my portfolio** sends the entered holdings, amount, focus fact, and short decision to local Ollama for one explanation when clicked.

The short decision can say **Hold cash**, **Review trim**, or **No action**. It does not force a buy from an unvalidated stock strategy. When a matching historical stock comparison exists, the card may show the share of its 500 modeled paths that ended positive. That percentage describes past resampled scenarios, not the probability that a new trade will succeed. GrowthDesk has no calibrated future success probability for these stock suggestions and will not make one up.

## Historical scenario comparison

Enter a stock or ETF ticker and click **Run 500 scenarios**. GrowthDesk uses cached daily history when available. For an uncached ticker it tries both Yahoo chart hosts, then Alpaca's free IEX history with your paper keys. A historical scenario does not need a current quote; check the data-through date, especially when cached bars are old. If both connections fail, the error appears beside the button and **Brokers → Test paper connection** distinguishes account access from market-data access. GrowthDesk compares holding cash with long positions sized to a hypothetical 1% risk budget using a two-ATR stop, capped at 10% of portfolio equity. It resamples five-session historical blocks to make 500 seeded 63-session paths. The report shows median return, a bad-tail return, how often paths lost money, median drawdown, and a ranking by historical median. It assumes ten basis points of cost on entry and exit.

The comparison uses daily close stops, so a gap can exceed the stop. It omits intraday fills, taxes, borrow cost, market impact, and changes that have no close-price history. Its regime match and outcomes use the past; the paths are **not** probabilities for future returns. A stock chosen today may introduce survivorship bias. The top historical median is not a validated strategy or a trade suggestion. Scenarios never create an order, alter strategy toggles, or count toward the forward paper gate.

## Ten public headline sources

The Yahoo Finance, MarketWatch, and Nasdaq market feeds were fetched and parsed during this release. The order is a qualitative curation by reliability and likely publication speed. News feeds can include opinion or syndicated stories, so verify the original publication. This is **not** a measured latency benchmark, a price-prediction ranking, or a guarantee that a feed is available. GrowthDesk checks enabled feeds at most every 15 minutes while the app is open. All sources start **off**. Once you enable one, automatic refresh is on by default; you can turn it off or refresh manually. Errors and the last successful headlines remain visible. Previously selected SEC and BLS feeds are removed from saved selections in this release.

| Rank | Source | Intended use | Publication cadence |
| --- | --- | --- | --- |
| 1 | [Nasdaq trade halts](https://www.nasdaqtrader.com/rss.aspx?feed=tradehalts) | Halt status | Feed updates each trading minute |
| 2 | [Nasdaq trader alerts](https://www.nasdaqtrader.com/rss.aspx?feed=currentheadlines&categorylist=0) | Exchange notices | When Nasdaq publishes |
| 3 | [Federal Reserve monetary policy](https://www.federalreserve.gov/feeds/press_monetary.xml) | Official policy releases | With policy releases |
| 4 | [Yahoo Finance market headlines](https://feeds.finance.yahoo.com/rss/2.0/headline?s=SPY,QQQ&region=US&lang=en-US) | SPY/QQQ market-linked news | As publishers post |
| 5 | [MarketWatch MarketPulse](https://feeds.marketwatch.com/marketwatch/marketpulse/) | Market updates | As published |
| 6 | [Nasdaq markets news](https://www.nasdaq.com/feed/rssoutbound?category=Markets) | Exchange-hosted market articles | As published |
| 7 | [Federal Reserve press releases](https://www.federalreserve.gov/feeds/press_all.xml) | Official central-bank releases | With releases |
| 8 | [BEA economic releases](https://apps.bea.gov/rss/rss.xml) | GDP and other economic statistics | With scheduled releases |
| 9 | [Federal Reserve speeches](https://www.federalreserve.gov/feeds/speeches.xml) | Policymaker statements | When posted |
| 10 | [St. Louis Fed analysis](https://www.stlouisfed.org/rss/page%20resources/publications/blog-entries) | Economic commentary | Periodic, not breaking news |

These are headlines and short summaries, not a complete real-time news terminal. Feeds can lag, fail, or be corrected. GrowthDesk never uses a headline to place a trade. Feed content is treated as data when you select the headlines section and click Ask; the model has no broker tools. SEC companyfacts remains a separate source for dated fiscal-year earnings in research, not an optional headline feed.
