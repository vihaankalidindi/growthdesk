"""Deterministic portfolio math and observable triggers; never creates trades."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from math import sqrt
from statistics import stdev


def _pct(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.01")))


def daily_review_due(last_refresh: datetime | None, now: datetime) -> bool:
    return last_refresh is None or last_refresh.astimezone(now.tzinfo).date() < now.date()


def _lookback(holdings: list[dict], quotes: dict[str, dict]) -> dict | None:
    """What today's exact shares would have done, with no cash flows or dividends."""
    if not holdings or any(len(quotes[row["ticker"]]["bars"]) < 60 for row in holdings):
        return None
    histories = {row["ticker"]: {bar["date"]: Decimal(bar["close"])
                                      for bar in quotes[row["ticker"]]["bars"]} for row in holdings}
    common = sorted(set.intersection(*(set(history) for history in histories.values())))
    if len(common) < 60:
        return None
    values = [sum((Decimal(row["shares"]) * histories[row["ticker"]][day]
                   for row in holdings), Decimal(0)) for day in common]
    if values[0] <= 0:
        return None
    returns = [float(values[index] / values[index - 1] - 1)
               for index in range(1, len(values)) if values[index - 1] > 0]
    if len(returns) < 59:
        return None
    peak = values[0]
    worst = Decimal(0)
    for value in values:
        peak = max(peak, value)
        worst = min(worst, value / peak - 1)
    return {"from": common[0], "through": common[-1], "trading_days": len(common),
            "price_return_pct": _pct((values[-1] / values[0] - 1) * 100),
            "annualized_volatility_pct": _pct(Decimal(str(stdev(returns) * sqrt(252) * 100))),
            "max_drawdown_pct": _pct(-worst * 100),
            "label": "Illustrative lookback of today's shares; excludes trades, cash flows, fees and dividends."}


def analyze(holdings: list[dict], market: dict[str, dict], profile: dict | None,
            now: datetime | None = None, cash_balance: Decimal | str = "0") -> dict:
    now = now or datetime.now(timezone.utc)
    cash = Decimal(cash_balance)
    rows = []
    quotes = {}
    signals = []
    newest_refresh = None
    oldest_refresh = None
    last_attempt = None
    unavailable = []
    delayed = []
    for holding in holdings:
        ticker = holding["ticker"]
        cached = market.get(ticker) or {}
        payload = cached.get("payload")
        fetched_at = cached.get("fetched_at")
        for attempted_at in (fetched_at, cached.get("error_at")):
            if attempted_at:
                attempted = datetime.fromisoformat(attempted_at)
                last_attempt = max(last_attempt, attempted) if last_attempt else attempted
        if fetched_at:
            fetched = datetime.fromisoformat(fetched_at)
            newest_refresh = max(newest_refresh, fetched) if newest_refresh else fetched
            oldest_refresh = min(oldest_refresh, fetched) if oldest_refresh else fetched
        quote_time = None
        if payload and payload.get("as_of"):
            try:
                quote_time = datetime.fromisoformat(payload["as_of"])
            except ValueError:
                pass
        is_delayed = bool(payload and (
            not fetched_at or now - datetime.fromisoformat(fetched_at) > timedelta(minutes=30)
            or quote_time is None or now - quote_time > timedelta(hours=1)
            or not payload.get("is_real_time") or cached.get("last_error")))
        if not payload:
            unavailable.append(ticker)
        elif is_delayed:
            delayed.append(ticker)
        if not payload:
            rows.append({"ticker": ticker, "shares": holding["shares"],
                         "asset_type": "unknown",
                         "provider": None, "fallback_reason": None,
                         "price": None, "value": None, "weight_pct": None,
                         "sector": None, "day_change_pct": None,
                         "gain_dollars": None, "gain_pct": None,
                         "data_status": "unavailable", "as_of": None,
                         "last_error": cached.get("last_error")})
            continue
        quotes[ticker] = payload
        price = Decimal(payload["price"])
        value = price * Decimal(holding["shares"])
        cost = Decimal(holding["cost_basis"]) if holding["cost_basis"] is not None else None
        previous = Decimal(payload["previous_close"]) if payload.get("previous_close") else None
        day_change = (price / previous - 1) * 100 if previous and previous > 0 else None
        row = {"ticker": ticker, "shares": holding["shares"],
               "asset_type": payload.get("asset_type", "unknown"),
               "provider": payload.get("provider"),
               "fallback_reason": payload.get("fallback_reason"), "price": str(price),
               "value": str(value), "weight_pct": None,
               "sector": payload.get("sector"), "day_change_pct": _pct(day_change) if day_change is not None else None,
               "gain_dollars": str((price - cost) * Decimal(holding["shares"])) if cost else None,
               "gain_pct": _pct((price / cost - 1) * 100) if cost else None,
               "data_status": "delayed" if is_delayed else "current", "as_of": payload.get("as_of"),
               "last_error": cached.get("last_error"),
               "dividend_yield_pct": payload.get("dividend_yield_pct"),
               "distribution_yield_ttm_pct": payload.get("distribution_yield_ttm_pct"),
               "distribution_source": payload.get("distribution_source"),
               "pe_ratio": payload.get("pe_ratio"),
               "analyst_target": payload.get("analyst_target")}
        rows.append(row)
        if day_change is not None and abs(day_change) >= 5 and not is_delayed:
            signals.append({"kind": "large_price_move", "ticker": ticker, "severity": "notice",
                            "title": f"{ticker} moved {abs(day_change):.1f}% since the prior close",
                            "evidence": {"price": str(price), "previous_close": str(previous),
                                         "change_pct": _pct(day_change), "as_of": payload.get("as_of")},
                            "explanation": "A large one-day move deserves a closer look; it is not a trade instruction."})
        earnings = payload.get("earnings_date")
        if earnings and not is_delayed:
            try:
                days = (date.fromisoformat(earnings) - now.date()).days
                if 0 <= days <= 7:
                    signals.append({"kind": "earnings_soon", "ticker": ticker, "severity": "notice",
                                    "title": f"{ticker} earnings are scheduled soon",
                                    "evidence": {"earnings_date": earnings, "days_away": days},
                                    "explanation": "An earnings report can move the price sharply."})
            except ValueError:
                pass
        for headline in payload.get("headlines") or []:
            if not is_delayed and headline.get("published_at") and headline.get("title"):
                try:
                    published = datetime.fromisoformat(headline["published_at"])
                    if timedelta(0) <= now - published <= timedelta(days=1):
                        signals.append({"kind": "recent_headline", "ticker": ticker, "severity": "info",
                                        "title": f"Recent {ticker} headline",
                                        "evidence": {"headline": headline["title"],
                                                     "published_at": headline["published_at"]},
                                        "explanation": "Check the original source before drawing a conclusion."})
                except (ValueError, TypeError):
                    pass

    priced = [row for row in rows if row["value"] is not None]
    partial_value = cash + sum((Decimal(row["value"]) for row in priced), Decimal(0))
    complete = bool(holdings) and len(priced) == len(holdings)
    if complete and partial_value > 0:
        for row in priced:
            exact_weight = Decimal(row["value"]) / partial_value * 100
            row["weight_pct"] = _pct(exact_weight)
            if profile and exact_weight > Decimal(profile["max_position_pct"]):
                signals.append({"kind": "position_concentration", "ticker": row["ticker"],
                                "severity": "warning", "title": f"{row['ticker']} exceeds your single-holding limit",
                                "evidence": {"weight_pct": row["weight_pct"],
                                             "limit_pct": profile["max_position_pct"],
                                             "data_status": row["data_status"], "as_of": row["as_of"]},
                                "explanation": "This holding is a larger share of your portfolio than you selected."})
    sectors = {}
    # ETF sector look-through is not available; a missing ETF sector is expected.
    # Direct-stock sector weights still use the value of the full portfolio.
    sector_complete = complete and all(row["asset_type"] == "etf" or row["sector"] for row in priced)
    if sector_complete:
        for row in priced:
            if row["asset_type"] != "etf":
                sectors[row["sector"]] = sectors.get(row["sector"], Decimal(0)) + Decimal(row["value"])
        exact_sector_weights = {name: value / partial_value * 100 for name, value in sectors.items()}
        sectors = {name: _pct(value) for name, value in exact_sector_weights.items()}
        for name, weight in sectors.items():
            if profile and exact_sector_weights[name] > Decimal(profile["max_sector_pct"]):
                signals.append({"kind": "sector_concentration", "ticker": None,
                                "severity": "warning", "title": f"{name} exceeds your sector limit",
                                "evidence": {"sector": name, "weight_pct": weight,
                                             "limit_pct": profile["max_sector_pct"],
                                             "data_status": "delayed" if delayed else "current"},
                                "explanation": "This sector is a larger share of your portfolio than you selected."})
    lookback = _lookback(holdings, quotes) if complete else None
    due = (bool(unavailable) or daily_review_due(oldest_refresh, now)) if holdings else False
    return {"portfolio_value": str(partial_value) if complete else None,
            "cash_balance": str(cash),
            "priced_subtotal": str(partial_value) if priced else None,
            "complete": complete, "unavailable_tickers": unavailable,
            "delayed_tickers": delayed, "last_refresh": newest_refresh.isoformat() if newest_refresh else None,
            "last_attempt": last_attempt.isoformat() if last_attempt else None,
            "daily_review_due": due, "sector_complete": sector_complete,
            "sector_scope_note": "Sector checks cover directly held stocks only; ETF constituent exposure is not measured.",
            "sector_weights_pct": sectors, "positions": rows, "lookback": lookback,
            "signals": signals, "top_pick": None,
            "disclaimer": "Signals are observations, not recommendations. Prices can be delayed; investing can lose money."}
