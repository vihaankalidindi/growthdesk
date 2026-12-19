"""Bounded market refresh shared by manual checks and the monitor."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import asyncio

from .market import MarketDataError, MarketProvider
from .store import PortfolioStore


async def refresh_due(db: PortfolioStore, provider: MarketProvider, *, limit: int = 20,
                      force: bool = False) -> dict:
    holdings = db.holdings()
    cache = db.market_cache()
    now = datetime.now(timezone.utc)
    due = []
    for row in holdings:
        cached = cache.get(row["ticker"]) or {}
        fetched = cached.get("fetched_at")
        if force or not fetched or cached.get("last_error") or now - datetime.fromisoformat(fetched) > timedelta(minutes=15):
            due.append(row["ticker"])
    if force:
        due.sort(key=lambda ticker: max(cache.get(ticker, {}).get("fetched_at") or "",
                                        cache.get(ticker, {}).get("error_at") or ""))
    batch = due[:limit]
    semaphore = asyncio.Semaphore(3)

    async def fetch_one(ticker: str) -> str | None:
        async with semaphore:
            try:
                quote = await provider.fetch(ticker)
                if quote.get("ticker") != ticker or not quote.get("price"):
                    raise MarketDataError("The data source returned an incomplete quote")
                db.save_market(ticker, quote)
                return quote.get("provider") or provider.name
            except MarketDataError as error:
                db.market_failure(ticker, str(error))
                return None
            except Exception:
                db.market_failure(ticker, "The market data source could not complete this request")
                return None

    outcomes = await asyncio.gather(*(fetch_one(ticker) for ticker in batch))
    refreshed = sum(source is not None for source in outcomes)
    return {"refreshed": refreshed, "failed": len(outcomes) - refreshed,
            "already_cached": len(holdings) - len(due), "remaining": len(due) - len(batch),
            "provider": provider.name,
            "failed_tickers": [ticker for ticker, source in zip(batch, outcomes) if source is None],
            "fallback_tickers": [ticker for ticker, source in zip(batch, outcomes)
                                 if source is not None and source != provider.name]}
