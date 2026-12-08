"""Price-only comparison of today's static holdings with SPY, not actual returns."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from .market import MarketDataError, MarketProvider
from .store import PortfolioStore


WINDOWS = {"1w": 5, "1m": 21, "3m": 63, "1y": 251}


def _pct(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.01")))


def compare_static(holdings: list[dict], cash: str, market: dict[str, dict],
                   now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    if not holdings:
        return {"available": False, "reason": "Add holdings before comparing them with SPY.", "windows": {}}
    missing = [row["ticker"] for row in holdings if not (market.get(row["ticker"]) or {}).get("payload")]
    spy = (market.get("SPY") or {}).get("payload")
    if not spy:
        return {"available": False, "reason": "Refresh SPY comparison data first.", "windows": {}}
    if missing:
        return {"available": False, "reason": "Some holdings have no price history.", "windows": {}}
    all_data = [market[row["ticker"]] for row in holdings] + [market["SPY"]]
    if any(not record.get("fetched_at") or now - datetime.fromisoformat(record["fetched_at"]) > timedelta(days=7)
           for record in all_data):
        return {"available": False, "reason": "Comparison data is more than seven days old. Refresh it.", "windows": {}}
    for record in all_data:
        bars = record["payload"].get("bars") or []
        try:
            newest = max(datetime.fromisoformat(bar["date"]).date() for bar in bars)
        except (ValueError, KeyError):
            return {"available": False, "reason": "Comparison history has no usable dates.", "windows": {}}
        if not timedelta(days=-1) <= now.date() - newest <= timedelta(days=7):
            return {"available": False, "reason": "Comparison price history is old or future dated. Refresh it.", "windows": {}}
    histories = {row["ticker"]: {bar["date"]: Decimal(bar["close"])
                                      for bar in market[row["ticker"]]["payload"].get("bars") or []}
                 for row in holdings}
    spy_history = {bar["date"]: Decimal(bar["close"]) for bar in spy.get("bars") or []}
    common = set(spy_history)
    for history in histories.values():
        common &= set(history)
    days = sorted(common)
    if len(days) < 6:
        return {"available": False, "reason": "At least six shared trading days are needed.", "windows": {}}
    values = {day: Decimal(cash) + sum((Decimal(row["shares"]) * histories[row["ticker"]][day]
                                      for row in holdings), Decimal(0)) for day in days}
    windows = {}
    for label, trading_intervals in WINDOWS.items():
        if len(days) <= trading_intervals:
            continue
        start, end = days[-trading_intervals - 1], days[-1]
        if values[start] <= 0 or spy_history[start] <= 0:
            continue
        portfolio_pct = (values[end] / values[start] - 1) * 100
        spy_pct = (spy_history[end] / spy_history[start] - 1) * 100
        windows[label] = {"from": start, "through": end,
                          "portfolio_price_return_pct": _pct(portfolio_pct),
                          "spy_price_return_pct": _pct(spy_pct),
                          "difference_points": _pct(portfolio_pct - spy_pct),
                          "underperformed_spy": portfolio_pct < spy_pct}
    return {"available": bool(windows), "reason": None if windows else "Not enough shared history yet.",
            "windows": windows, "benchmark": "SPY", "source": spy.get("provider"),
            "label": "Illustrative lookback of today's shares and constant cash, compared with SPY over the same dates. Price only; excludes dividends, trades, deposits, fees, taxes and cash interest. It does not measure actual portfolio returns or whether GrowthDesk's guidance worked."}


async def refresh_spy(db: PortfolioStore, provider: MarketProvider) -> dict:
    cache = (db.market_cache().get("SPY") or {})
    if cache.get("payload") and cache.get("fetched_at") and not cache.get("last_error"):
        try:
            newest = max(datetime.fromisoformat(bar["date"]).date()
                         for bar in cache["payload"].get("bars") or [])
            now = datetime.now(timezone.utc)
            if now - datetime.fromisoformat(cache["fetched_at"]) < timedelta(hours=6) and \
                    timedelta(days=-1) <= now.date() - newest <= timedelta(days=7):
                return {"refreshed": False, "provider": provider.name}
        except (ValueError, KeyError):
            pass
    try:
        quote = await provider.fetch("SPY")
        if quote.get("ticker") != "SPY" or not quote.get("bars"):
            raise MarketDataError("The source returned no usable SPY history")
        db.save_market("SPY", quote)
        return {"refreshed": True, "provider": provider.name}
    except MarketDataError as error:
        db.market_failure("SPY", str(error))
        raise
    except Exception as error:
        db.market_failure("SPY", "SPY comparison data source failed")
        raise MarketDataError("SPY comparison data source failed") from error
