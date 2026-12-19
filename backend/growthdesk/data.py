"""Adjusted daily research bars cached locally in SQLite."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from math import isfinite
from threading import RLock
from urllib.error import HTTPError, URLError
from urllib.request import Request
from zoneinfo import ZoneInfo
import json
import sqlite3
import sys
from .net import connection_problem, open_https


@dataclass(frozen=True)
class Bar:
    date: str
    open: float
    high: float
    low: float
    close: float
    volume: int
    dividend: float = 0.0


def app_data_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/GrowthDesk"
    return Path.home() / ".local/share/GrowthDesk"


class MarketStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = RLock()
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS bars (
                symbol TEXT NOT NULL, date TEXT NOT NULL, open REAL NOT NULL,
                high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL,
                volume INTEGER NOT NULL, dividend REAL NOT NULL,
                PRIMARY KEY (symbol, date)
            );
            CREATE TABLE IF NOT EXISTS sources (
                symbol TEXT PRIMARY KEY, provider TEXT NOT NULL, fetched_at TEXT NOT NULL
            );
        """)

    def close(self) -> None:
        with self.lock:
            self.db.close()

    def put(self, symbol: str, bars: list[Bar], provider: str) -> None:
        if not bars or any(not all(isfinite(value) and value > 0 for value in (bar.open, bar.high, bar.low, bar.close))
                           or bar.volume < 0 or not isfinite(bar.dividend) for bar in bars):
            raise ValueError("History needs finite positive daily prices")
        if any(left.date >= right.date for left, right in zip(bars, bars[1:])):
            raise ValueError("History dates must increase without duplicates")
        with self.lock, self.db:
            self.db.execute("DELETE FROM bars WHERE symbol=?", (symbol,))
            self.db.executemany(
                "INSERT INTO bars VALUES (?,?,?,?,?,?,?,?)",
                [(symbol, b.date, b.open, b.high, b.low, b.close, b.volume, b.dividend) for b in bars],
            )
            self.db.execute("INSERT OR REPLACE INTO sources VALUES (?,?,?)", (
                symbol, provider, datetime.now(timezone.utc).isoformat()))

    def get(self, symbol: str) -> list[Bar]:
        with self.lock:
            rows = self.db.execute(
                "SELECT date,open,high,low,close,volume,dividend FROM bars WHERE symbol=? ORDER BY date",
                (symbol,),
            ).fetchall()
        return [Bar(*row) for row in rows]

    def source(self, symbol: str) -> tuple[str, str] | None:
        with self.lock:
            return self.db.execute("SELECT provider,fetched_at FROM sources WHERE symbol=?", (symbol,)).fetchone()


def fetch_yahoo(symbol: str, start: int = 946684800) -> list[Bar]:
    """Yahoo chart endpoint is used for research data only and has no uptime guarantee."""
    import re
    if not re.fullmatch(r"[A-Z]{1,6}(?:[.-][A-Z]{1,2})?", symbol):
        raise ValueError("Invalid US ticker")
    end = int(datetime.now(timezone.utc).timestamp()) + 86400
    errors = []
    payload = None
    for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
        url = (f"https://{host}/v8/finance/chart/{symbol}"
               f"?period1={start}&period2={end}&interval=1d&events=div%2Csplits&includeAdjustedClose=true")
        request = Request(url, headers={"User-Agent": "Mozilla/5.0 GrowthDesk/0.1"})
        try:
            with open_https(request, timeout=12) as response:
                payload = json.load(response)
            break
        except HTTPError as error:
            errors.append(f"HTTP {error.code}")
            error.close()
        except (URLError, TimeoutError, OSError) as error:
            errors.append(connection_problem(error))
        except (ValueError, TypeError):
            errors.append("invalid JSON response")
    if payload is None:
        if errors and all(reason == errors[0] for reason in errors) and errors[0].startswith("HTTP "):
            raise ValueError(f"Yahoo history for {symbol} returned {errors[0]} on both hosts; refresh free data later") from None
        detail = ", ".join(dict.fromkeys(errors)) or "empty response"
        raise ValueError(f"Yahoo history for {symbol} is unavailable ({detail}); both Yahoo hosts failed") from None
    item = (payload.get("chart", {}).get("result") or [None])[0]
    if not item or item.get("meta", {}).get("symbol", "").upper() != symbol:
        raise ValueError(f"Yahoo did not return daily history for {symbol}")
    quote = item["indicators"]["quote"][0]
    adjusted = item["indicators"].get("adjclose", [{}])[0].get("adjclose")
    if adjusted is None:
        raise ValueError(f"Yahoo returned no dividend-adjusted closes for {symbol}")
    dividends = item.get("events", {}).get("dividends", {})
    dividend_by_date = {
        datetime.fromtimestamp(int(event["date"]), timezone.utc).date().isoformat(): float(event["amount"])
        for event in dividends.values()
    }
    bars = []
    new_york = datetime.now(ZoneInfo("America/New_York"))
    for index, timestamp in enumerate(item["timestamp"]):
        raw = quote["close"][index]
        adj = adjusted[index]
        if raw is None or adj is None or raw <= 0 or adj <= 0:
            continue
        day = datetime.fromtimestamp(timestamp, timezone.utc).date().isoformat()
        if (day >= new_york.date().isoformat() and
            new_york.hour * 60 + new_york.minute < 16 * 60 + 15):
            continue
        factor = adj / raw
        values = [quote[key][index] for key in ("open", "high", "low")]
        if any(value is None or value <= 0 for value in values):
            continue
        bars.append(Bar(day, *(float(value * factor) for value in values), float(adj),
                        int(quote["volume"][index] or 0), dividend_by_date.get(day, 0.0)))
    if len(bars) < 300:
        raise ValueError(f"Yahoo returned fewer than 300 daily bars for {symbol}")
    if any(left.date >= right.date for left, right in zip(bars, bars[1:])):
        raise ValueError(f"Yahoo returned unsorted or duplicate dates for {symbol}")
    return bars


def load_universe(store: MarketStore, symbols: list[str], refresh: bool = False) -> dict[str, list[Bar]]:
    result = {}
    for symbol in symbols:
        bars = [] if refresh else store.get(symbol)
        if not bars:
            bars = fetch_yahoo(symbol)
            store.put(symbol, bars, "Yahoo Finance chart, dividend-adjusted")
        result[symbol] = bars
    return result


def align(histories: dict[str, list[Bar]]) -> tuple[list[str], dict[str, list[Bar]]]:
    if not histories:
        raise ValueError("No market histories")
    dates = set.intersection(*(set(bar.date for bar in bars) for bars in histories.values()))
    ordered = sorted(dates)
    if len(ordered) < 300:
        raise ValueError("Fewer than 300 overlapping trading sessions")
    aligned = {}
    for symbol, bars in histories.items():
        lookup = {bar.date: bar for bar in bars}
        aligned[symbol] = [lookup[date] for date in ordered]
    return ordered, aligned
