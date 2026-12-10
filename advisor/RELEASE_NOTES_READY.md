GrowthDesk Advisor 1.0.0 Alpha is a personal, guide-only local app. It never connects to a brokerage or places a trade. Enter holdings manually or by CSV, set your limits, refresh public market data, and review a bounded Top Pick. Optional local Ollama sharing starts off. The SPY comparison uses today's holdings and is not your actual return. Investing can lose money.

**Market check update:** Refresh now rechecks saved tickers when clicked. If Nasdaq is unavailable, GrowthDesk tries Yahoo's delayed daily quote and labels it beside the ticker. If both sources fail, the affected ticker and reason appear on the Market check page. ETF holdings no longer make the direct-stock sector check appear broken; ETF constituent exposure is still not measured.

**Launcher update:** GrowthDesk Advisor now has a small Mac window with an **Open dashboard** button. Clicking the app again brings the browser dashboard forward. After installing over an older build, restart the Mac once if the old invisible service is still running.

**Market check repair:** The page now detects an older service still running after installation instead of crashing on its response. It shows refresh results beside the button, records the time of failed checks, and retries once when a browser tab has an expired local request token. The Mac launcher identifies an older service and explains how to close it.

**Apple Silicon Mac:** Download the PKG installer, then open GrowthDesk Advisor from Applications. Python and Xcode are not needed to run the installed app. The installer is ad-hoc signed and not Apple notarized; Control-click and choose **Open** if macOS asks. The ZIP contains the same Mac app. The source ZIP is available for users who prefer to run it with Python 3.11–3.14.
