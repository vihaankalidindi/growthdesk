"""Public, read-only market data adapters. No brokerage access or credentials."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Protocol
from zoneinfo import ZoneInfo
import asyncio
import re

import httpx


class MarketDataError(Exception):
    """A provider did not supply usable data; safe to show without raw responses."""


class MarketProvider(Protocol):
    name: str

    async def fetch(self, ticker: str) -> dict: ...


def number(value: object) -> str | None:
    if value is None:
        return None
    cleaned = re.sub(r"[$,%\s,]", "", str(value))
    try:
        parsed = Decimal(cleaned)
    except InvalidOperation:
        return None
    return str(parsed) if parsed.is_finite() else None


def _nasdaq_value(data: dict, key: str) -> object:
    return (data.get(key) or {}).get("value")


def trailing_distribution_yield(events: dict, price: str, today: date) -> str | None:
    """Past-year cash distributions divided by today's price; not a forecast."""
    amounts = []
    for event in (events.get("dividends") or {}).values():
        try:
            paid = datetime.fromtimestamp(event["date"], timezone.utc).date()
            amount = Decimal(str(event["amount"]))
            if today - timedelta(days=365) <= paid <= today and amount > 0:
                amounts.append(amount)
        except (KeyError, ValueError, TypeError, InvalidOperation, OverflowError):
            continue
    return str((sum(amounts, Decimal(0)) / Decimal(price) * 100).quantize(Decimal("0.01"))) if amounts else None


async def yahoo_chart(client: httpx.AsyncClient, ticker: str) -> dict:
    for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
        try:
            async with asyncio.timeout(5):
                response = await client.get(f"https://{host}/v8/finance/chart/{ticker}",
                                            params={"range": "1y", "interval": "1d", "events": "div"},
                                            headers={"User-Agent": "Mozilla/5.0"})
                response.raise_for_status()
                result = response.json()["chart"]["result"][0]
                if result["meta"].get("symbol", "").replace("-", ".") == ticker.replace("-", "."):
                    return result
        except (httpx.HTTPError, TimeoutError, ValueError, KeyError, IndexError, TypeError, AttributeError):
            continue
    raise MarketDataError("Yahoo did not supply a quote on either chart endpoint")


async def yahoo_distribution(client: httpx.AsyncClient, ticker: str, price: str) -> str | None:
    try:
        result = await yahoo_chart(client, ticker)
        return trailing_distribution_yield(result.get("events") or {}, price, date.today())
    except MarketDataError:
        return None


class NasdaqProvider:
    """Nasdaq's public quote pages: stock/ETF prices, context, daily history.

    The site can change or rate-limit its public endpoints. We never infer a
    missing value from another field, and we retain the last dated cache.
    """

    name = "nasdaq"
    base = "https://api.nasdaq.com/api/quote"
    headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X) AppleWebKit/537.36 Chrome/120 Safari/537.36",
               "Accept": "application/json, text/plain, */*", "Origin": "https://www.nasdaq.com"}

    async def _get(self, client: httpx.AsyncClient, ticker: str, resource: str, asset_class: str,
                   params: dict | None = None) -> dict | None:
        for attempt in range(2):
            try:
                response = await client.get(f"{self.base}/{ticker}/{resource}",
                                            params={"assetclass": asset_class, **(params or {})})
                if response.status_code in (429, 500, 502, 503, 504) and attempt == 0:
                    await asyncio.sleep(0.4)
                    continue
                response.raise_for_status()
                payload = response.json()
                if payload.get("status", {}).get("rCode") != 200:
                    return None
                return payload.get("data")
            except (httpx.HTTPError, ValueError, TypeError):
                if attempt == 0:
                    await asyncio.sleep(0.4)
                    continue
        return None

    async def fetch(self, ticker: str) -> dict:
        async with httpx.AsyncClient(timeout=4, headers=self.headers, follow_redirects=False) as client:
            stock, etf = await asyncio.gather(self._get(client, ticker, "info", "stocks"),
                                              self._get(client, ticker, "info", "etf"))
            info = stock or etf
            asset_class = "stocks" if stock else "etf"
            if not info:
                raise MarketDataError("No quote was available from Nasdaq for this ticker")
            summary, historical, dividends = await asyncio.gather(
                self._get(client, ticker, "summary", asset_class),
                self._get(client, ticker, "historical", asset_class,
                          {"limit": 270, "fromdate": (date.today() - timedelta(days=400)).isoformat(),
                           "todate": date.today().isoformat()}),
                self._get(client, ticker, "dividends", asset_class) if asset_class == "stocks"
                else asyncio.sleep(0, result=None),
            )
        primary = info.get("primaryData") or info.get("secondaryData") or {}
        price = number(primary.get("lastSalePrice"))
        if price is None or Decimal(price) <= 0:
            raise MarketDataError("Nasdaq returned no usable share price")
        distribution_yield = None
        if asset_class == "etf":
            async with httpx.AsyncClient(timeout=4, follow_redirects=False) as dividend_client:
                distribution_yield = await yahoo_distribution(dividend_client, ticker, price)
        details = (summary or {}).get("summaryData") or {}
        pe = next((number(item.get("value")) for item in (dividends or {}).get("dividendHeaderValues") or []
                   if item.get("label") == "P/E Ratio"), None)
        bars = []
        for row in ((historical or {}).get("tradesTable") or {}).get("rows") or []:
            close = number(row.get("close"))
            try:
                day = datetime.strptime(row["date"], "%m/%d/%Y").date()
                if close is not None and Decimal(close) > 0:
                    bars.append({"date": day.isoformat(), "close": close})
            except (KeyError, ValueError):
                continue
        bars.sort(key=lambda item: item["date"])
        timestamp = primary.get("lastTradeTimestamp")
        as_of = None
        if timestamp:
            try:
                local = datetime.strptime(timestamp.replace(" ET", ""), "%b %d, %Y %I:%M %p")
                as_of = local.replace(tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc).isoformat()
            except ValueError:
                pass
        return {"ticker": ticker, "provider": self.name, "price": price,
                "asset_type": "etf" if asset_class == "etf" else "stock",
                "as_of": as_of, "is_real_time": primary.get("isRealTime") is True,
                "previous_close": number(_nasdaq_value(details, "PreviousClose")),
                "sector": _nasdaq_value(details, "Sector"),
                "market_cap": number(_nasdaq_value(details, "MarketCap")),
                "dividend_yield_pct": number(_nasdaq_value(details, "Yield")),
                "distribution_yield_ttm_pct": distribution_yield,
                "distribution_source": "Yahoo Finance dividend events" if distribution_yield else None,
                "annual_dividend": number(_nasdaq_value(details, "AnnualizedDividend")),
                "pe_ratio": pe,
                "analyst_target": number(_nasdaq_value(details, "OneYrTarget")),
                "earnings_date": None, "headlines": [], "bars": bars}


class YahooProvider:
    """Alternative public daily chart feed. Fundamentals and news are unavailable here."""

    name = "yahoo"

    async def fetch(self, ticker: str) -> dict:
        try:
            async with httpx.AsyncClient(timeout=4, headers={"User-Agent": "Mozilla/5.0"},
                                         follow_redirects=False) as client:
                result = await yahoo_chart(client, ticker.replace(".", "-"))
            meta = result["meta"]
            if meta.get("currency") != "USD":
                raise ValueError("Price currency is not USD")
            raw_price = meta.get("regularMarketPrice")
            price = number(raw_price)
            if price is None or Decimal(price) <= 0:
                raise ValueError("Missing price")
            distribution_yield = trailing_distribution_yield(result.get("events") or {}, price, date.today())
            closes = result["indicators"]["quote"][0]["close"]
            bars = [{"date": datetime.fromtimestamp(ts, timezone.utc).date().isoformat(),
                     "close": number(close)} for ts, close in zip(result["timestamp"], closes)
                    if number(close) is not None and Decimal(number(close)) > 0]
            quote_time = datetime.fromtimestamp(meta["regularMarketTime"], timezone.utc)
            quote_date = quote_time.astimezone(ZoneInfo("America/New_York")).date().isoformat()
            previous = [bar["close"] for bar in bars if bar["date"] < quote_date]
            return {"ticker": ticker, "provider": self.name, "price": price,
                    "asset_type": "etf" if meta.get("instrumentType") == "ETF" else
                    "stock" if meta.get("instrumentType") == "EQUITY" else "unknown",
                    "as_of": quote_time.isoformat(),
                    "is_real_time": False,
                    "previous_close": previous[-1] if previous else None,
                    "sector": None, "market_cap": None, "dividend_yield_pct": None,
                    "distribution_yield_ttm_pct": distribution_yield,
                    "distribution_source": "Yahoo Finance dividend events" if distribution_yield else None,
                    "annual_dividend": None, "analyst_target": None, "earnings_date": None,
                    "headlines": [], "bars": bars}
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, OverflowError) as error:
            raise MarketDataError("Yahoo price history was unavailable for this ticker") from error


class NasdaqWithYahooFallback:
    """Keep the free default usable when Nasdaq blocks or changes its public feed."""

    name = "nasdaq"

    def __init__(self, primary: MarketProvider | None = None,
                 fallback: MarketProvider | None = None):
        self.primary = primary or NasdaqProvider()
        self.fallback = fallback or YahooProvider()

    async def fetch(self, ticker: str) -> dict:
        async def checked(provider):
            async with asyncio.timeout(12):
                quote = await provider.fetch(ticker)
            if quote.get("ticker") != ticker or Decimal(quote.get("price") or "0") <= 0:
                raise MarketDataError("Source returned an incomplete quote")
            stamp = datetime.fromisoformat(quote["as_of"])
            if not stamp.tzinfo or not -timedelta(minutes=2) <= datetime.now(timezone.utc) - stamp <= timedelta(days=7):
                raise MarketDataError("Source returned a stale quote")
            return quote

        try:
            return await checked(self.primary)
        except (MarketDataError, httpx.HTTPError, KeyError, ValueError, TypeError, InvalidOperation, TimeoutError):
            pass
        try:
            quote = await checked(self.fallback)
            return {**quote, "fallback_reason": "Nasdaq was unavailable; Yahoo daily data was used."}
        except (MarketDataError, httpx.HTTPError, KeyError, ValueError, TypeError, InvalidOperation, TimeoutError) as error:
            raise MarketDataError("Nasdaq and Yahoo were unavailable for this ticker. Check market source availability and retry.") from error


def make_provider(name: str) -> MarketProvider:
    if name == "nasdaq":
        return NasdaqWithYahooFallback()
    if name == "yahoo":
        return YahooProvider()
    raise ValueError("market_provider must be nasdaq or yahoo")
