"""Background market-hour checks, quiet hours, deduplication and alert caps."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
from zoneinfo import ZoneInfo
import asyncio

from .analysis import analyze
from .market import MarketProvider
from .notify import NotificationError, Notifier
from .refresh import refresh_due
from .store import PortfolioStore


def _nth_weekday(year: int, month: int, weekday: int, nth: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (nth - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    next_month = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    last = next_month - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _observed(day: date, *, friday_for_saturday: bool = True) -> date:
    if day.weekday() == 5 and friday_for_saturday:
        return day - timedelta(days=1)
    if day.weekday() == 6:
        return day + timedelta(days=1)
    return day


def _easter(year: int) -> date:
    # Gregorian computus; Good Friday is two days earlier.
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def is_nyse_holiday(day: date) -> bool:
    year = day.year
    holidays = {
        _observed(date(year, 1, 1), friday_for_saturday=False),
        _nth_weekday(year, 1, 0, 3),  # Martin Luther King Jr. Day
        _nth_weekday(year, 2, 0, 3),  # Presidents Day
        _easter(year) - timedelta(days=2),
        _last_weekday(year, 5, 0),
        _observed(date(year, 6, 19)),
        _observed(date(year, 7, 4)),
        _nth_weekday(year, 9, 0, 1),
        _nth_weekday(year, 11, 3, 4),
        _observed(date(year, 12, 25)),
    }
    # A Sunday New Year's Day can be observed in the next calendar year.
    holidays.add(_observed(date(year - 1, 1, 1), friday_for_saturday=False))
    holidays.add(_observed(date(year + 1, 1, 1), friday_for_saturday=False))
    return day in holidays


def market_gate(now: datetime) -> str | None:
    eastern = now.astimezone(ZoneInfo("America/New_York"))
    day = eastern.date()
    if day.weekday() >= 5:
        return "Market is closed for the weekend"
    if is_nyse_holiday(day):
        return "Market is closed for a scheduled holiday"
    thanksgiving = _nth_weekday(day.year, 11, 3, 4)
    early = day == thanksgiving + timedelta(days=1) or (day.month == 12 and day.day == 24)
    early = early or (day.month == 7 and day.day == 3)
    opening = time(9, 30)
    closing = time(13, 0) if early else time(16, 0)
    clock = eastern.time().replace(tzinfo=None)
    if clock < opening:
        return "Market has not opened yet"
    if clock >= closing:
        return "Market has closed for the day"
    return None


def in_quiet_hours(now: datetime, settings: dict) -> bool:
    local = now.astimezone(ZoneInfo(settings["timezone"])).time().replace(tzinfo=None)
    start = time.fromisoformat(settings["quiet_start"])
    end = time.fromisoformat(settings["quiet_end"])
    if start == end:
        return False
    return start <= local < end if start < end else local >= start or local < end


def _key(value: str) -> str:
    return sha256(value.encode()).hexdigest()


def signal_identity(signal: dict) -> tuple[str, str]:
    """Return opaque event and ticker keys; no holding name in the alert log."""
    evidence = signal.get("evidence") or {}
    target = signal.get("ticker") or evidence.get("sector") or "portfolio"
    limit = evidence.get("limit_pct") or ""
    occurrence = ""
    if signal["kind"] in {"large_price_move", "recent_headline", "earnings_soon"}:
        occurrence = str(evidence.get("as_of") or evidence.get("published_at") or evidence.get("earnings_date") or "")[:10]
    return _key(f"{signal['kind']}|{target}|{limit}|{occurrence}"), _key(target)


class Monitor:
    def __init__(self, db: PortfolioStore, provider: MarketProvider, notifier: Notifier):
        self.db = db
        self.provider = provider
        self.notifier = notifier
        self.lock = asyncio.Lock()

    async def run_once(self, *, now: datetime | None = None) -> dict:
        if self.lock.locked():
            return {"outcome": "A monitor check is already running", "sent": False}
        async with self.lock:
            now = now or datetime.now(timezone.utc)
            settings = self.db.monitor_settings()
            if not settings["enabled"]:
                return {"outcome": "Monitoring is off", "sent": False}
            reason = market_gate(now)
            if reason is None and in_quiet_hours(now, settings):
                reason = "Quiet hours are active"
            if reason:
                self.db.save_monitor_status(reason)
                return {"outcome": reason, "sent": False}
            day_start = datetime.combine(now.astimezone(ZoneInfo(settings["timezone"])).date(), time.min,
                                         tzinfo=ZoneInfo(settings["timezone"])).astimezone(timezone.utc)
            cooldown_start = now - timedelta(hours=settings["cooldown_hours"])
            history = self.db.recent_alerts(min(day_start, cooldown_start).isoformat())
            today_count = sum(datetime.fromisoformat(row["sent_at"]) >= day_start for row in history)
            if today_count >= settings["max_per_day"]:
                reason = "Daily notification limit reached"
                self.db.save_monitor_status(reason)
                return {"outcome": reason, "sent": False}
            for reminder in self.db.due_reminders(now.isoformat()):
                event_key = _key("reminder|" + reminder["run_id"] + "|" + reminder["remind_at"])
                ticker_key = _key(reminder["ticker"] or "portfolio")
                if any(row["event_key"] == event_key for row in history):
                    self.db.mark_reminder_sent(reminder["id"])
                    continue
                if any(row["ticker_key"] == ticker_key and
                       datetime.fromisoformat(row["sent_at"]) >= cooldown_start for row in history):
                    continue
                try:
                    channel = await self.notifier.send(settings["channel"])
                except NotificationError as error:
                    reason = "Reminder could not be delivered"
                    self.db.save_monitor_status(reason, str(error))
                    return {"outcome": reason, "sent": False}
                except Exception as error:
                    reason = "Reminder service failed"
                    self.db.save_monitor_status(reason, type(error).__name__)
                    return {"outcome": reason, "sent": False}
                self.db.record_alert(event_key, ticker_key, channel)
                self.db.mark_reminder_sent(reminder["id"])
                reason = "One review reminder sent"
                self.db.save_monitor_status(reason, notification_at=datetime.now(timezone.utc).isoformat())
                return {"outcome": reason, "sent": True, "channel": channel}
            holdings = self.db.holdings()
            if not holdings or not self.db.profile() or not self.db.portfolio_meta()["complete"]:
                reason = "Save goals, holdings and a complete cash balance before monitoring"
                self.db.save_monitor_status(reason)
                return {"outcome": reason, "sent": False}
            try:
                refreshed = await refresh_due(self.db, self.provider)
                analysis = analyze(holdings, self.db.market_cache(), self.db.profile(), now,
                                   self.db.portfolio_meta()["cash_balance"])
            except Exception as error:
                reason = "Monitor check failed; review the service status"
                self.db.save_monitor_status(reason, type(error).__name__)
                return {"outcome": reason, "sent": False}
            if refreshed["remaining"] or analysis["unavailable_tickers"] or analysis["delayed_tickers"]:
                reason = "Market data is incomplete or delayed; no alert sent"
                self.db.save_monitor_status(reason,
                                            "Market data provider failed" if refreshed["failed"] else None)
                return {"outcome": reason, "sent": False}
            position_sectors = {row["sector"] for row in analysis["positions"]
                                if row["sector"] and any(signal["kind"] == "position_concentration"
                                                         and signal["ticker"] == row["ticker"]
                                                         for signal in analysis["signals"])}
            eligible = [signal for signal in analysis["signals"]
                        if signal["kind"] in {"position_concentration", "sector_concentration",
                                               "large_price_move", "earnings_soon", "recent_headline"}
                        and not (signal["kind"] == "sector_concentration" and
                                 signal["evidence"]["sector"] in position_sectors)]
            indexed = [(signal, *signal_identity(signal)) for signal in eligible]
            episodes = self.db.sync_active_signals({key for _, key, _ in indexed})
            indexed.sort(key=lambda item: item[0]["severity"] != "warning")
            for signal, signal_key, ticker_key in indexed:
                event_key = _key(f"{signal_key}|{episodes[signal_key]}")
                if any(row["event_key"] == event_key for row in history):
                    continue
                if any(row["ticker_key"] == ticker_key and
                       datetime.fromisoformat(row["sent_at"]) >= cooldown_start for row in history):
                    continue
                try:
                    channel = await self.notifier.send(settings["channel"])
                except NotificationError as error:
                    reason = "Notification could not be delivered"
                    self.db.save_monitor_status(reason, str(error))
                    return {"outcome": reason, "sent": False}
                except Exception as error:
                    reason = "Notification service failed"
                    self.db.save_monitor_status(reason, type(error).__name__)
                    return {"outcome": reason, "sent": False}
                self.db.record_alert(event_key, ticker_key, channel)
                sent_at = datetime.now(timezone.utc).isoformat()
                reason = "One review notification sent"
                self.db.save_monitor_status(reason, notification_at=sent_at)
                return {"outcome": reason, "sent": True, "channel": channel}
            reason = "No new alertable change"
            self.db.save_monitor_status(reason)
            return {"outcome": reason, "sent": False}
