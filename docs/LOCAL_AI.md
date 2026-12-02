# Local AI, scenarios, and source feeds

The Local AI page is optional. It talks to an Ollama model already installed on your Mac through `127.0.0.1:11434`. GrowthDesk does not download a model, include a paid data service, grant the model order controls, or let its answers bypass the trading risk engine. Every trade can lose money. A model cannot always know the best action.

## Set up Ollama

1. Install Ollama from [its official site](https://ollama.com/download), open it, and download a **local** model in Ollama. GrowthDesk does not need an Ollama API key.
2. In GrowthDesk, open **Local AI** and click **Enable local-only mode**. This writes `disable_ollama_cloud: true` to `~/.ollama/server.json`, preserving other settings. Restart Ollama to apply it.
3. Click **Check Ollama** and choose a downloaded model. GrowthDesk filters cloud-named and zero-byte models. If no model appears, pull one with Ollama first.

The app connects only to Ollama on loopback. Ollama's own local-only setting must be active. Restart Ollama after changing it. If Ollama is unavailable, historical scenarios and the source list still work.

## Control exactly what the model sees

**Ask without GrowthDesk data** sends your typed question and an empty GrowthDesk snapshot. No account, paper, research, scenario, or feed result is attached by default. You can separately select **existing results**, **latest scenario**, and/or **selected source headlines**. Click **Preview selected data** to see the exact JSON snapshot. This does **not** call the model. Click **Review and send this snapshot once**, then confirm the one-time send. The approval expires after ten minutes and cannot be reused. Your question is sent with the approved snapshot to your local model.

Existing results include research admission outcomes, selected historical and forward paper metrics, and live-gate/risk-halt status. The scenario snapshot includes recent daily closes for the compared symbols. Feed sharing includes up to five cached headlines from each enabled source. The model's output is an explanation, not an order or a source of fresh quotes. Verify source dates and original announcements before using an explanation.

## Historical scenario comparison

Enter a stock or ETF ticker and click **Run 500 scenarios**. GrowthDesk uses cached daily history when available. For an uncached ticker it tries both Yahoo chart hosts, then Alpaca's free IEX history with your paper keys. A historical scenario does not need a current quote; check the data-through date, especially when cached bars are old. If both connections fail, the error appears beside the button and **Brokers → Test paper connection** distinguishes account access from market-data access. GrowthDesk compares holding cash with long positions sized to a hypothetical 1% risk budget using a two-ATR stop, capped at 10% of portfolio equity. It resamples five-session historical blocks to make 500 seeded 63-session paths. The report shows median return, a bad-tail return, how often paths lost money, median drawdown, and a ranking by historical median. It assumes ten basis points of cost on entry and exit.

The comparison uses daily close stops, so a gap can exceed the stop. It omits intraday fills, taxes, borrow cost, market impact, and changes that have no close-price history. Its regime match and outcomes use the past; the paths are **not** probabilities for future returns. A stock chosen today may introduce survivorship bias. The top historical median is not a validated strategy or a trade suggestion. Scenarios never create an order, alter strategy toggles, or count toward the forward paper gate.

## Ten official public sources

These ten feeds were fetched and parsed on December 1, 2026. The order is a qualitative curation by primary-publisher reliability and likely publication speed. It is **not** a measured latency benchmark, a price-prediction ranking, or a guarantee that a feed is available. The publication cadence below comes from the publishers where stated; GrowthDesk checks enabled feeds at most every 15 minutes while the app is open. All sources start **off**. Once you enable one, automatic refresh is on by default; you can turn it off or refresh manually. Errors and the last successful headlines remain visible.

| Rank | Source | Intended use | Publication cadence |
| --- | --- | --- | --- |
| 1 | [Nasdaq trade halts](https://www.nasdaqtrader.com/rss.aspx?feed=tradehalts) | Halt status | Feed updates each trading minute |
| 2 | [SEC structured filings](https://www.sec.gov/Archives/edgar/xbrlrss.all.xml) | Newly published structured filings | About ten minutes during filing hours |
| 3 | [Nasdaq trader alerts](https://www.nasdaqtrader.com/rss.aspx?feed=currentheadlines&categorylist=0) | Exchange notices | When Nasdaq publishes |
| 4 | [Federal Reserve monetary policy](https://www.federalreserve.gov/feeds/press_monetary.xml) | Official policy releases | With policy releases |
| 5 | [SEC financial statements](https://www.sec.gov/Archives/edgar/usgaap.rss.xml) | Published GAAP data | About ten minutes during filing hours |
| 6 | [Federal Reserve press releases](https://www.federalreserve.gov/feeds/press_all.xml) | Official central-bank releases | With releases |
| 7 | [BLS latest numbers](https://www.bls.gov/feed/bls_latest.rss) | Employment and inflation statistics | With scheduled releases |
| 8 | [BEA economic releases](https://apps.bea.gov/rss/rss.xml) | GDP and other economic statistics | With scheduled releases |
| 9 | [Federal Reserve speeches](https://www.federalreserve.gov/feeds/speeches.xml) | Policymaker statements | When posted |
| 10 | [St. Louis Fed analysis](https://www.stlouisfed.org/rss/page%20resources/publications/blog-entries) | Economic commentary | Periodic, not breaking news |

These are headlines and short summaries, not a complete real-time news terminal. Feeds can lag, fail, or be corrected. GrowthDesk never uses a headline to place a trade. Feed content is treated as data when shared with Ollama; the model has no broker tools.
