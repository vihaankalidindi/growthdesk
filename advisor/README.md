# Portfolio Advisor

Open **GrowthDesk → Portfolio Advisor**. This workspace records your manually entered holdings, checks public prices against your limits, and saves your decisions on this Mac. The native app starts and closes its local service. The existing Advisor database in `~/Library/Application Support/GrowthDeskAdvisor` is reused during upgrades.

1. In **My goals & limits**, set your growth goal, time horizon and position limits.
2. In **My portfolio**, enter a ticker and shares or import a UTF-8 CSV with `ticker,shares,cost_basis` columns. Enter your cash or SPAXX balance under **Cash and completeness**, then confirm the list. Cash has no stock price or daily stock return.
3. Click **Market check → Refresh market data**. The price source, quote time, and any failure appear beside each ticker. The app tries Nasdaq and then Yahoo Finance. Yahoo daily quotes are labeled delayed. A previously dated quote stays visible if both sources fail.
4. Click **Top Pick → Check my holdings** for a rules-based hold or concentration review. Optional local Ollama sharing requires your permission. Only your explicitly selected review data is sent to the local model.
5. Use **Progress** for the static holdings lookback, weekly note, and choices you reported. **Positions** in the main GrowthDesk workspace contains the separate broker snapshot.

The Advisor covers directly held stock sectors. ETF constituent weights, taxes, and actual account returns are outside its calculations. Cash distributions are trailing figures. Investing can lose money.

For component development, install `requirements.txt` in a virtual environment and run `PYTHONPATH=advisor .venv/bin/python -m unittest discover -s advisor/tests -q` from the repository root.
