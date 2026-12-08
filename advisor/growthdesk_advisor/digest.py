"""Short, deterministic weekly digest from dated local observations."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from .analysis import analyze
from .benchmark import compare_static
from .store import PortfolioStore


def week_start(now: datetime) -> str:
    return (now.date() - timedelta(days=now.weekday())).isoformat()


def build_digest(analysis: dict, benchmark: dict, decisions: list[dict],
                 now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    week = week_start(now)
    recent = [row for row in decisions if row["recorded_at"][:10] >= week]
    done = sum(row["response"] == "done" for row in recent)
    dismissed = sum(row["response"] == "dismiss" for row in recent)
    parts = [f"Week of {week}. You marked {done} choice(s) Done and dismissed {dismissed}."]
    weekly = benchmark.get("windows", {}).get("1w")
    if weekly:
        parts.append("Today's entered holdings and constant cash would have changed "
                     f"{weekly['portfolio_price_return_pct']}% over the last five shared trading days, "
                     f"versus {weekly['spy_price_return_pct']}% for SPY. This is a price-only illustration, not your actual return.")
    else:
        parts.append("A same-period SPY comparison is unavailable from the cached history.")
    ranked = [row for row in analysis["positions"]
              if row["day_change_pct"] is not None and row["data_status"] == "current"]
    ranked.sort(key=lambda row: abs(Decimal(row["day_change_pct"])), reverse=True)
    if ranked:
        top = ranked[0]
        parts.append(f"The largest currently fetched one-day move was {top['ticker']} at {top['day_change_pct']}% "
                     f"(quote as of {top['as_of'][:10]}). Verify the latest price before acting.")
    else:
        parts.append("No current one-day move is available for your holdings.")
    warnings = [signal for signal in analysis["signals"] if signal["severity"] == "warning"]
    parts.append(f"{len(warnings)} saved concentration limit(s) are flagged in the latest check.")
    earnings = [signal for signal in analysis["signals"] if signal["kind"] == "earnings_soon"]
    headlines = [signal for signal in analysis["signals"] if signal["kind"] == "recent_headline"]
    if earnings:
        parts.append(f"A verified earnings date is approaching for {earnings[0]['ticker']}; see Market check.")
    else:
        parts.append("Upcoming earnings dates are unavailable from the current feed.")
    if headlines:
        parts.append(f"A recent headline was reported for {headlines[0]['ticker']}; check its original source.")
    else:
        parts.append("No verified news headlines are available from the current feed.")
    text = " ".join(parts)
    if len(text.split()) >= 200:
        raise ValueError("Digest exceeded its 200-word limit")
    return {"week_start": week, "text": text, "word_count": len(text.split()),
            "data_as_of": analysis["last_refresh"],
            "note": "This local digest uses available cached data. Missing events are labeled unavailable, not absent."}


def generate_digest(db: PortfolioStore, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    holdings = db.holdings()
    profile = db.profile()
    if not holdings or not profile or not db.portfolio_meta()["complete"]:
        raise ValueError("Save goals, holdings and complete cash before generating a digest")
    market = db.market_cache()
    analysis = analyze(holdings, market, profile, now, db.portfolio_meta()["cash_balance"])
    benchmark = compare_static(holdings, db.portfolio_meta()["cash_balance"], market, now)
    return db.save_weekly_digest(week_start(now), build_digest(analysis, benchmark, db.decisions(), now))


async def generate_digest_if_due(db: PortfolioStore) -> None:
    if not db.monitor_settings()["enabled"]:
        return
    now = datetime.now(timezone.utc)
    saved = db.weekly_digest()
    if saved and saved["week_start"] == week_start(now):
        return
    try:
        generate_digest(db, now)
    except ValueError:
        # Setup is still incomplete; the user can generate it later from the dashboard.
        return
