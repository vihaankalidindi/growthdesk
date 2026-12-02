"""Opt-in cached RSS headlines from ten verified public primary-source feeds."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
from html import unescape
from pathlib import Path
from threading import RLock
from urllib.request import Request
from xml.etree import ElementTree
import json
import os
import re
from uuid import uuid4
from .net import open_https


# Rank is a qualitative curation order for reliability and publication speed,
# not a measured latency guarantee or an investment-performance ranking.
SOURCES = (
    {"id": "nasdaq_halts", "name": "Nasdaq trade halts", "rank": 1,
     "url": "https://www.nasdaqtrader.com/rss.aspx?feed=tradehalts",
     "speed": "Feed updates each trading minute; GrowthDesk checks at most every 15 minutes"},
    {"id": "sec_xbrl", "name": "SEC structured filings", "rank": 2,
     "url": "https://www.sec.gov/Archives/edgar/xbrlrss.all.xml",
     "speed": "SEC feed updates about every 10 minutes during filing hours"},
    {"id": "nasdaq_alerts", "name": "Nasdaq trader alerts", "rank": 3,
     "url": "https://www.nasdaqtrader.com/rss.aspx?feed=currentheadlines&categorylist=0",
     "speed": "Published as Nasdaq posts alerts"},
    {"id": "fed_monetary", "name": "Federal Reserve monetary policy", "rank": 4,
     "url": "https://www.federalreserve.gov/feeds/press_monetary.xml",
     "speed": "Published with official policy releases"},
    {"id": "sec_gaap", "name": "SEC financial statements", "rank": 5,
     "url": "https://www.sec.gov/Archives/edgar/usgaap.rss.xml",
     "speed": "SEC feed updates about every 10 minutes during filing hours"},
    {"id": "fed_press", "name": "Federal Reserve press releases", "rank": 6,
     "url": "https://www.federalreserve.gov/feeds/press_all.xml",
     "speed": "Published with official releases"},
    {"id": "bls_latest", "name": "BLS latest economic numbers", "rank": 7,
     "url": "https://www.bls.gov/feed/bls_latest.rss",
     "speed": "Published with scheduled statistical releases"},
    {"id": "bea_releases", "name": "BEA economic releases", "rank": 8,
     "url": "https://apps.bea.gov/rss/rss.xml",
     "speed": "Published with scheduled economic releases"},
    {"id": "fed_speeches", "name": "Federal Reserve speeches", "rank": 9,
     "url": "https://www.federalreserve.gov/feeds/speeches.xml",
     "speed": "Published when speeches are posted"},
    {"id": "stl_fed_analysis", "name": "St. Louis Fed analysis", "rank": 10,
     "url": "https://www.stlouisfed.org/rss/page%20resources/publications/blog-entries",
     "speed": "Periodic analysis, not a breaking-news feed"},
)
SOURCE_BY_ID = {source["id"]: source for source in SOURCES}


class FeedCache:
    def __init__(self, path: Path, fetcher=None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = RLock()
        self.fetcher = fetcher or self._fetch
        try:
            value = json.loads(self.path.read_text())
            self.data = value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            self.data = {}

    @staticmethod
    def _clean(value: str) -> str:
        return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]*>", " ", value or ""))).strip()

    @classmethod
    def _fetch(cls, url: str) -> list[dict]:
        request = Request(url, headers={
            "User-Agent": "GrowthDesk personal research https://github.com/vihaankalidindi/growthdesk"})

        class LimitedReader:
            def __init__(self, response):
                self.response = response
                self.bytes_read = 0

            def read(self, count):
                chunk = self.response.read(min(count, 1_000_001 - self.bytes_read))
                self.bytes_read += len(chunk)
                if self.bytes_read > 1_000_000:
                    raise ValueError("The first eight feed items exceeded the 1 MB limit")
                return chunk

        items = []
        with open_https(request, timeout=10) as response:
            for _, item in ElementTree.iterparse(LimitedReader(response), events=("end",)):
                if item.tag.rsplit("}", 1)[-1] != "item":
                    continue
                title = cls._clean(item.findtext("title") or "")[:200]
                if title:
                    link = (item.findtext("link") or "").strip()
                    items.append({"title": title, "published": cls._clean(item.findtext("pubDate") or "")[:100],
                                  "summary": cls._clean(item.findtext("description") or "")[:400],
                                  "url": link if link.startswith("https://") else ""})
                item.clear()
                if len(items) >= 8:
                    break
        return items

    def _save(self):
        temporary = self.path.with_name(self.path.name + "." + uuid4().hex)
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "w") as handle:
                json.dump(self.data, handle, indent=2)
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)

    def due(self, ids: list[str]) -> bool:
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=15)
        with self.lock:
            return any(source_id in SOURCE_BY_ID and
                       (not self.data.get(source_id, {}).get("checked_at") or
                        datetime.fromisoformat(self.data[source_id]["checked_at"]) <= cutoff)
                       for source_id in ids)

    def refresh(self, ids: list[str]) -> dict:
        if not ids or any(source_id not in SOURCE_BY_ID for source_id in ids):
            raise ValueError("Choose one or more of the ten approved feeds")

        def fetch_one(source_id: str):
            checked_at = datetime.now(timezone.utc).isoformat()
            try:
                items = self.fetcher(SOURCE_BY_ID[source_id]["url"])
                if not isinstance(items, list):
                    raise ValueError("Feed did not contain a list of items")
                return source_id, checked_at, items[:8], ""
            except Exception as error:
                return source_id, checked_at, None, f"Feed unavailable ({type(error).__name__})"

        with ThreadPoolExecutor(max_workers=5) as executor:
            futures = [executor.submit(fetch_one, source_id) for source_id in dict.fromkeys(ids)]
            for future in as_completed(futures):
                source_id, checked_at, items, error = future.result()
                with self.lock:
                    old = self.data.get(source_id, {})
                    self.data[source_id] = ({"checked_at": checked_at, "fetched_at": checked_at,
                                             "items": items, "error": ""} if items is not None else
                                            {**old, "checked_at": checked_at, "error": error})
                    self._save()
        return self.snapshot(ids)

    def snapshot(self, enabled_ids: list[str]) -> dict:
        with self.lock:
            sources = []
            for source in SOURCES:
                cached = self.data.get(source["id"], {})
                sources.append({**source, "reliability": "Official primary publisher",
                                "enabled": source["id"] in enabled_ids,
                                "checked_at": cached.get("checked_at"),
                                "fetched_at": cached.get("fetched_at"),
                                "error": cached.get("error", ""),
                                "items": cached.get("items", []) if source["id"] in enabled_ids else []})
            return {"sources": sources, "refresh_interval_minutes": 15,
                    "note": "Feeds may lag publication, be unavailable, or contain corrections. Headlines do not predict prices."}

    def model_context(self, enabled_ids: list[str]) -> list[dict]:
        snapshot = self.snapshot(enabled_ids)
        return [{"source": source["name"], "url": source["url"],
                 "fetched_at": source["fetched_at"], "error": source["error"],
                 "items": source["items"][:5]}
                for source in snapshot["sources"] if source["enabled"]]
