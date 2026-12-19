"""Free, dated market facts for user-triggered research refreshes.

Quotes and distributions come from Yahoo's public chart response. Company EPS
comes from filed SEC XBRL facts. Neither source is an execution price feed.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from math import isfinite
from urllib.error import HTTPError, URLError
from urllib.request import Request
from zoneinfo import ZoneInfo
import json
import re

from .net import connection_problem, open_https


YAHOO_HOSTS = ("query1.finance.yahoo.com", "query2.finance.yahoo.com")
SEC_AGENT = "GrowthDesk local research https://github.com/vihaankalidindi/growthdesk"
TICKER = re.compile(r"[A-Z]{1,6}(?:[.-][A-Z]{1,2})?")


def _json(url: str, *, sec: bool = False) -> dict:
    headers = {"User-Agent": SEC_AGENT if sec else "Mozilla/5.0 GrowthDesk/1.0"}
    request = Request(url, headers=headers)
    with open_https(request, timeout=12) as response:
        payload = json.load(response)
    if not isinstance(payload, dict):
        raise ValueError("Provider returned an invalid response")
    return payload


def _positive(value) -> float | None:
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return None
    return amount if isfinite(amount) and amount > 0 else None


def _fresh_quote(as_of: datetime, now: datetime) -> bool:
    """A dated last regular-market price is usable through the next session.

    This conservative weekday check does not claim to know every US holiday.
    Any quote older than four calendar days is stale even when markets are shut.
    """
    if as_of > now + timedelta(minutes=5) or now - as_of > timedelta(days=4):
        return False
    eastern_now = now.astimezone(ZoneInfo("America/New_York"))
    eastern_quote = as_of.astimezone(ZoneInfo("America/New_York"))
    minute = eastern_now.hour * 60 + eastern_now.minute
    if eastern_now.weekday() < 5 and 9 * 60 + 45 <= minute < 16 * 60:
        return (now - as_of <= timedelta(minutes=20) and
                eastern_quote.date() == eastern_now.date())
    return True


def _parse_chart(symbol: str, payload: dict, now: datetime) -> dict:
    result = (payload.get("chart", {}).get("result") or [None])[0]
    if not isinstance(result, dict):
        raise ValueError(f"Yahoo chart has no result for {symbol}")
    meta = result.get("meta") or {}
    if str(meta.get("symbol", "")).upper().replace("-", ".") != symbol.replace("-", "."):
        raise ValueError(f"Yahoo chart returned another symbol for {symbol}")
    if meta.get("currency") != "USD":
        raise ValueError(f"{symbol} did not return a USD quote")
    price = _positive(meta.get("regularMarketPrice"))
    as_of_seconds = meta.get("regularMarketTime")
    kind = "last regular-market price"
    if price is None or not isinstance(as_of_seconds, (int, float)):
        quote = ((result.get("indicators") or {}).get("quote") or [{}])[0]
        closes = quote.get("close") or []
        timestamps = result.get("timestamp") or []
        pairs = [(timestamp, _positive(close)) for timestamp, close in zip(timestamps, closes)]
        pairs = [(timestamp, close) for timestamp, close in pairs if close is not None]
        if not pairs:
            raise ValueError(f"Yahoo chart has no usable price for {symbol}")
        as_of_seconds, price = pairs[-1]
        kind = "last raw daily close"
    try:
        as_of = datetime.fromtimestamp(as_of_seconds, timezone.utc)
    except (OverflowError, OSError, TypeError, ValueError):
        raise ValueError(f"Yahoo chart has no valid quote time for {symbol}") from None
    distributions = []
    for event in (result.get("events") or {}).get("dividends", {}).values():
        try:
            paid_at = datetime.fromtimestamp(event["date"], timezone.utc)
            amount = _positive(event.get("amount"))
        except (KeyError, OverflowError, OSError, TypeError, ValueError):
            continue
        if amount is not None and now - timedelta(days=366) <= paid_at <= now:
            distributions.append({"date": paid_at.date().isoformat(), "amount_per_share": amount})
    distributions.sort(key=lambda item: item["date"])
    total = round(sum(item["amount_per_share"] for item in distributions), 6)
    security_type = meta.get("instrumentType")
    closes = ((result.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
    eastern = ZoneInfo("America/New_York")
    quote_day = as_of.astimezone(eastern).date()
    previous_close = None
    for timestamp, close in reversed(list(zip(result.get("timestamp") or [], closes))):
        try:
            if _positive(close) and datetime.fromtimestamp(timestamp, eastern).date() < quote_day:
                previous_close = float(close)
                break
        except (TypeError, ValueError, OverflowError, OSError):
            continue
    return {"symbol": symbol, "security_type": security_type,
            "price": round(price, 4), "price_kind": kind,
            "quote_as_of": as_of.isoformat(), "quote_provider": "Yahoo Finance chart",
            "quote_fresh": _fresh_quote(as_of, now),
            "day_change_pct": (price / previous_close - 1) * 100 if previous_close else None,
            "distribution_12m_per_share": total if distributions else None,
            "distribution_yield_12m": round(total / price, 6) if distributions else None,
            "distribution_yield_percent_12m": round(100 * total / price, 2) if distributions else None,
            "distribution_events": distributions,
            "distribution_provider": "Yahoo Finance chart" if distributions else None,
            "distribution_note": "Backward-looking cash distributions divided by the dated price; not a forward yield."}


def _annual_eps(facts: dict, now: datetime) -> dict | None:
    values = (((facts.get("facts") or {}).get("us-gaap") or {})
              .get("EarningsPerShareDiluted") or {}).get("units", {}).get("USD/shares", [])
    candidates = []
    for item in values:
        try:
            start = date.fromisoformat(item["start"])
            end = date.fromisoformat(item["end"])
            filed = date.fromisoformat(item["filed"])
            eps = float(item["val"])
        except (KeyError, TypeError, ValueError):
            continue
        if (item.get("form") == "10-K" and item.get("fp") == "FY" and
            330 <= (end - start).days <= 380 and filed <= now.date() and
            end <= now.date() and isfinite(eps)):
            candidates.append((end, filed, eps))
    if not candidates:
        return None
    end, filed, eps = max(candidates)
    return {"diluted_eps_fiscal_year": round(eps, 4), "eps_period_end": end.isoformat(),
            "eps_filed_at": filed.isoformat(), "fundamentals_provider": "SEC companyfacts (10-K)"}


class MarketResearch:
    def __init__(self, fetch_json=_json):
        self.fetch_json = fetch_json
        self._ciks: dict[str, int] | None = None

    def _cik_for(self, symbol: str) -> int | None:
        if self._ciks is None:
            payload = self.fetch_json("https://www.sec.gov/files/company_tickers.json", sec=True)
            self._ciks = {str(item["ticker"]).upper(): int(item["cik_str"])
                          for item in payload.values() if isinstance(item, dict) and
                          "ticker" in item and "cik_str" in item}
        return self._ciks.get(symbol)

    def quote(self, symbol: str, *, now: datetime | None = None) -> dict:
        if not isinstance(symbol, str) or not TICKER.fullmatch(symbol):
            raise ValueError("Enter a valid US ticker")
        now = now or datetime.now(timezone.utc)
        errors = []
        quote = None
        for host in YAHOO_HOSTS:
            try:
                payload = self.fetch_json(
                    f"https://{host}/v8/finance/chart/{symbol.replace('.', '-')}?range=1y&interval=1d&events=div%2Csplits")
                quote = _parse_chart(symbol, payload, now)
                break
            except (HTTPError, URLError, OSError, TimeoutError, ValueError, TypeError) as error:
                errors.append(f"HTTP {error.code}" if isinstance(error, HTTPError) else
                              connection_problem(error) if isinstance(error, (URLError, OSError)) else str(error))
                if isinstance(error, HTTPError):
                    error.close()
        if quote is None:
            return {"symbol": symbol, "price": None, "quote_fresh": False,
                    "quote_provider": None, "issue": "Quote refresh failed: " +
                    "; ".join(dict.fromkeys(errors))[:220]}
        if not quote["quote_fresh"]:
            quote["issue"] = "The latest available quote is stale for a current action"
        return quote

    def one(self, symbol: str, *, now: datetime | None = None) -> dict:
        now = now or datetime.now(timezone.utc)
        quote = self.quote(symbol, now=now)
        if quote.get("security_type") == "EQUITY":
            try:
                cik = self._cik_for(symbol)
                if cik is not None:
                    facts = self.fetch_json(
                        f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json", sec=True)
                    eps = _annual_eps(facts, now)
                    if eps:
                        quote.update(eps)
                        if eps["diluted_eps_fiscal_year"] > 0:
                            quote["price_to_earnings_fy"] = round(
                                quote["price"] / eps["diluted_eps_fiscal_year"], 2)
                    else:
                        quote["fundamentals_issue"] = "SEC had no usable filed fiscal-year diluted EPS"
                else:
                    quote["fundamentals_issue"] = "No SEC company filing matched this ticker"
            except (HTTPError, URLError, OSError, TimeoutError, ValueError, TypeError):
                quote["fundamentals_issue"] = "SEC company facts were unavailable on this refresh"
        return quote
