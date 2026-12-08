"""Private, local portfolio storage for the guide-only advisor."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from threading import RLock
from datetime import datetime, timezone
import json
import sqlite3


class DuplicateTicker(ValueError):
    pass


class PortfolioStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        path.chmod(0o600)
        self.lock = RLock()
        with self.db:
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS profile (
                    id INTEGER PRIMARY KEY CHECK(id=1), risk_comfort TEXT NOT NULL,
                    horizon_years INTEGER NOT NULL, growth_goal TEXT NOT NULL,
                    max_position_pct TEXT NOT NULL, max_sector_pct TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS holdings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, ticker TEXT NOT NULL UNIQUE,
                    shares TEXT NOT NULL, cost_basis TEXT
                );
                CREATE TABLE IF NOT EXISTS market_cache (
                    ticker TEXT PRIMARY KEY, payload TEXT, fetched_at TEXT,
                    last_error TEXT, error_at TEXT
                );
                CREATE TABLE IF NOT EXISTS advisor_settings (
                    id INTEGER PRIMARY KEY CHECK(id=1), model TEXT,
                    share_enabled INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS advisor_result (
                    id INTEGER PRIMARY KEY CHECK(id=1), fingerprint TEXT NOT NULL,
                    created_at TEXT NOT NULL, payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS portfolio_meta (
                    id INTEGER PRIMARY KEY CHECK(id=1), cash_balance TEXT NOT NULL,
                    complete INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS monitor_settings (
                    id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL,
                    channel TEXT NOT NULL, timezone TEXT NOT NULL,
                    quiet_start TEXT NOT NULL, quiet_end TEXT NOT NULL,
                    max_per_day INTEGER NOT NULL, cooldown_hours INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS monitor_status (
                    id INTEGER PRIMARY KEY CHECK(id=1), last_check TEXT,
                    outcome TEXT, last_error TEXT, last_notification TEXT
                );
                CREATE TABLE IF NOT EXISTS alert_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, event_key TEXT NOT NULL UNIQUE,
                    ticker_key TEXT NOT NULL, sent_at TEXT NOT NULL, channel TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS active_signals (
                    signal_key TEXT PRIMARY KEY, active INTEGER NOT NULL, episode INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS advisor_decisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL UNIQUE,
                    choice_action TEXT NOT NULL, choice_kind TEXT NOT NULL,
                    ticker TEXT, sector TEXT, suggested_value TEXT,
                    response TEXT NOT NULL, reason TEXT, recorded_at TEXT NOT NULL,
                    remind_at TEXT, reminder_sent INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS weekly_digest (
                    id INTEGER PRIMARY KEY CHECK(id=1), week_start TEXT NOT NULL,
                    created_at TEXT NOT NULL, payload TEXT NOT NULL
                );
            """)

    def close(self):
        self.db.close()

    def profile(self) -> dict | None:
        with self.lock:
            row = self.db.execute("SELECT * FROM profile WHERE id=1").fetchone()
            return dict(row) if row else None

    def save_profile(self, data: dict) -> dict:
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO profile VALUES (1,?,?,?,?,?)",
                            (data["risk_comfort"], data["horizon_years"], data["growth_goal"],
                             data["max_position_pct"], data["max_sector_pct"]))
        return self.profile()

    def holdings(self) -> list[dict]:
        with self.lock:
            return [dict(row) for row in self.db.execute("SELECT * FROM holdings ORDER BY ticker")]

    def add_holding(self, data: dict) -> dict:
        with self.lock, self.db:
            try:
                cursor = self.db.execute("INSERT INTO holdings (ticker,shares,cost_basis) VALUES (?,?,?)",
                                         (data["ticker"], data["shares"], data["cost_basis"]))
            except sqlite3.IntegrityError:
                raise DuplicateTicker("That ticker is already in your holdings. Edit its row instead.") from None
            self.db.execute("UPDATE portfolio_meta SET complete=0 WHERE id=1")
            return dict(self.db.execute("SELECT * FROM holdings WHERE id=?", (cursor.lastrowid,)).fetchone())

    def update_holding(self, holding_id: int, data: dict) -> dict | None:
        with self.lock, self.db:
            try:
                cursor = self.db.execute(
                    "UPDATE holdings SET ticker=?,shares=?,cost_basis=? WHERE id=?",
                    (data["ticker"], data["shares"], data["cost_basis"], holding_id))
            except sqlite3.IntegrityError:
                raise DuplicateTicker("That ticker is already in your holdings.") from None
            if cursor.rowcount == 0:
                return None
            self.db.execute("UPDATE portfolio_meta SET complete=0 WHERE id=1")
            return dict(self.db.execute("SELECT * FROM holdings WHERE id=?", (holding_id,)).fetchone())

    def delete_holding(self, holding_id: int) -> bool:
        with self.lock, self.db:
            deleted = self.db.execute("DELETE FROM holdings WHERE id=?", (holding_id,)).rowcount > 0
            if deleted:
                self.db.execute("UPDATE portfolio_meta SET complete=0 WHERE id=1")
            return deleted

    def import_holdings(self, rows: list[dict]) -> int:
        """Add an entire reviewed CSV or none of it; never overwrite existing holdings."""
        with self.lock, self.db:
            existing = {row[0] for row in self.db.execute("SELECT ticker FROM holdings")}
            incoming = [row["ticker"] for row in rows]
            if len(incoming) != len(set(incoming)):
                raise DuplicateTicker("CSV contains a ticker more than once. Combine those rows first.")
            if existing.intersection(incoming):
                raise DuplicateTicker("CSV includes a ticker already saved. Edit or remove it before importing.")
            self.db.executemany("INSERT INTO holdings (ticker,shares,cost_basis) VALUES (?,?,?)",
                                [(row["ticker"], row["shares"], row["cost_basis"]) for row in rows])
            self.db.execute("UPDATE portfolio_meta SET complete=0 WHERE id=1")
        return len(rows)

    def portfolio_meta(self) -> dict:
        with self.lock:
            row = self.db.execute("SELECT cash_balance,complete FROM portfolio_meta WHERE id=1").fetchone()
            return {"cash_balance": row["cash_balance"], "complete": bool(row["complete"])} if row else {
                "cash_balance": "0", "complete": False}

    def save_portfolio_meta(self, cash_balance: str, complete: bool) -> dict:
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO portfolio_meta VALUES (1,?,?)",
                            (cash_balance, int(complete)))
        return self.portfolio_meta()

    def summary(self) -> dict:
        rows = self.holdings()
        known_cost = sum((Decimal(row["shares"]) * Decimal(row["cost_basis"])
                          for row in rows if row["cost_basis"] is not None), Decimal(0))
        return {"holdings_count": len(rows), "known_cost_basis_total": str(known_cost),
                "cost_basis_complete": bool(rows) and all(row["cost_basis"] is not None for row in rows),
                "portfolio_value": None, "top_pick": None,
                "health": "Waiting for market data and analysis"}

    def market_cache(self) -> dict[str, dict]:
        with self.lock:
            return {row["ticker"]: {"payload": json.loads(row["payload"]) if row["payload"] else None,
                                    "fetched_at": row["fetched_at"], "last_error": row["last_error"],
                                    "error_at": row["error_at"]}
                    for row in self.db.execute("SELECT * FROM market_cache")}

    def save_market(self, ticker: str, payload: dict) -> None:
        with self.lock, self.db:
            self.db.execute("""INSERT INTO market_cache VALUES (?,?,?,NULL,NULL)
                            ON CONFLICT(ticker) DO UPDATE SET payload=excluded.payload,
                            fetched_at=excluded.fetched_at,last_error=NULL,error_at=NULL""",
                            (ticker, json.dumps(payload, separators=(",", ":")),
                             datetime.now(timezone.utc).isoformat()))

    def market_failure(self, ticker: str, message: str) -> None:
        with self.lock, self.db:
            self.db.execute("""INSERT INTO market_cache (ticker,last_error,error_at) VALUES (?,?,?)
                            ON CONFLICT(ticker) DO UPDATE SET last_error=excluded.last_error,
                            error_at=excluded.error_at""",
                            (ticker, message, datetime.now(timezone.utc).isoformat()))

    def advisor_settings(self) -> dict:
        with self.lock:
            row = self.db.execute("SELECT model,share_enabled FROM advisor_settings WHERE id=1").fetchone()
            return {"model": row["model"], "share_enabled": bool(row["share_enabled"])} if row else {
                "model": None, "share_enabled": False}

    def save_advisor_settings(self, model: str | None, share_enabled: bool) -> dict:
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO advisor_settings VALUES (1,?,?)",
                            (model, int(share_enabled)))
            if not share_enabled:
                self.db.execute("DELETE FROM advisor_result")
        return self.advisor_settings()

    def advisor_result(self) -> dict | None:
        with self.lock:
            row = self.db.execute("SELECT fingerprint,created_at,payload FROM advisor_result WHERE id=1").fetchone()
            return {"fingerprint": row["fingerprint"], "created_at": row["created_at"],
                    "payload": json.loads(row["payload"])} if row else None

    def save_advisor_result(self, fingerprint: str, payload: dict) -> dict:
        created_at = payload.get("created_at") or datetime.now(timezone.utc).isoformat()
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO advisor_result VALUES (1,?,?,?)",
                            (fingerprint, created_at, json.dumps(payload, separators=(",", ":"))))
        return {"fingerprint": fingerprint, "created_at": created_at, "payload": payload}

    def decisions(self, limit: int | None = None) -> list[dict]:
        with self.lock:
            query = "SELECT * FROM advisor_decisions ORDER BY recorded_at DESC"
            return [dict(row) for row in self.db.execute(query + (" LIMIT ?" if limit else ""),
                                                        (limit,) if limit else ())]

    def decision_for(self, run_id: str) -> dict | None:
        with self.lock:
            row = self.db.execute("SELECT * FROM advisor_decisions WHERE run_id=?", (run_id,)).fetchone()
            return dict(row) if row else None

    def save_decision(self, value: dict) -> dict:
        with self.lock, self.db:
            self.db.execute("""INSERT INTO advisor_decisions
                            (run_id,choice_action,choice_kind,ticker,sector,suggested_value,
                             response,reason,recorded_at,remind_at,reminder_sent)
                            VALUES (?,?,?,?,?,?,?,?,?,?,0)
                            ON CONFLICT(run_id) DO UPDATE SET response=excluded.response,
                            reason=excluded.reason,recorded_at=excluded.recorded_at,
                            remind_at=excluded.remind_at,reminder_sent=0""",
                            (value["run_id"], value["choice_action"], value["choice_kind"],
                             value["ticker"], value["sector"], value["suggested_value"],
                             value["response"], value["reason"], value["recorded_at"],
                             value["remind_at"]))
        return self.decision_for(value["run_id"])

    def reset_decisions(self) -> None:
        with self.lock, self.db:
            self.db.execute("DELETE FROM advisor_decisions")

    def due_reminders(self, now_iso: str) -> list[dict]:
        with self.lock:
            return [dict(row) for row in self.db.execute(
                """SELECT * FROM advisor_decisions WHERE response='remind' AND
                reminder_sent=0 AND remind_at<=? ORDER BY remind_at""", (now_iso,))]

    def mark_reminder_sent(self, decision_id: int) -> None:
        with self.lock, self.db:
            self.db.execute("UPDATE advisor_decisions SET reminder_sent=1 WHERE id=?", (decision_id,))

    def weekly_digest(self) -> dict | None:
        with self.lock:
            row = self.db.execute("SELECT * FROM weekly_digest WHERE id=1").fetchone()
            return {"week_start": row["week_start"], "created_at": row["created_at"],
                    "payload": json.loads(row["payload"])} if row else None

    def save_weekly_digest(self, week_start: str, payload: dict) -> dict:
        created_at = datetime.now(timezone.utc).isoformat()
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO weekly_digest VALUES (1,?,?,?)",
                            (week_start, created_at, json.dumps(payload, separators=(",", ":"))))
        return self.weekly_digest()

    def monitor_settings(self) -> dict:
        with self.lock:
            row = self.db.execute("SELECT * FROM monitor_settings WHERE id=1").fetchone()
            return {"saved": True, "enabled": bool(row["enabled"]), "channel": row["channel"],
                    "timezone": row["timezone"], "quiet_start": row["quiet_start"],
                    "quiet_end": row["quiet_end"], "max_per_day": row["max_per_day"],
                    "cooldown_hours": row["cooldown_hours"]} if row else {
                    "saved": False, "enabled": False, "channel": "local", "timezone": "America/Chicago",
                    "quiet_start": "22:00", "quiet_end": "08:00", "max_per_day": 2,
                    "cooldown_hours": 24}

    def save_monitor_settings(self, value: dict) -> dict:
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO monitor_settings VALUES (1,?,?,?,?,?,?,?)",
                            (int(value["enabled"]), value["channel"], value["timezone"],
                             value["quiet_start"], value["quiet_end"], value["max_per_day"],
                             value["cooldown_hours"]))
        return self.monitor_settings()

    def monitor_status(self) -> dict:
        with self.lock:
            row = self.db.execute("SELECT * FROM monitor_status WHERE id=1").fetchone()
            return dict(row) if row else {"last_check": None, "outcome": None,
                                          "last_error": None, "last_notification": None}

    def save_monitor_status(self, outcome: str, error: str | None = None,
                            notification_at: str | None = None) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        with self.lock, self.db:
            self.db.execute("""INSERT INTO monitor_status VALUES (1,?,?,?,?)
                            ON CONFLICT(id) DO UPDATE SET last_check=excluded.last_check,
                            outcome=excluded.outcome,last_error=excluded.last_error,
                            last_notification=COALESCE(excluded.last_notification,monitor_status.last_notification)""",
                            (now, outcome, error, notification_at))
        return self.monitor_status()

    def recent_alerts(self, start_utc: str) -> list[dict]:
        with self.lock:
            return [dict(row) for row in self.db.execute(
                "SELECT event_key,ticker_key,sent_at,channel FROM alert_log WHERE sent_at>=? ORDER BY sent_at DESC",
                (start_utc,))]

    def record_alert(self, event_key: str, ticker_key: str, channel: str) -> bool:
        with self.lock, self.db:
            try:
                self.db.execute("INSERT INTO alert_log (event_key,ticker_key,sent_at,channel) VALUES (?,?,?,?)",
                                (event_key, ticker_key, datetime.now(timezone.utc).isoformat(), channel))
                return True
            except sqlite3.IntegrityError:
                return False

    def sync_active_signals(self, current_keys: set[str]) -> dict[str, int]:
        """Advance an episode only when a resolved condition appears again."""
        with self.lock, self.db:
            existing = {row["signal_key"]: (bool(row["active"]), row["episode"])
                        for row in self.db.execute("SELECT * FROM active_signals")}
            for key in existing.keys() - current_keys:
                self.db.execute("UPDATE active_signals SET active=0 WHERE signal_key=?", (key,))
            for key in current_keys:
                if key not in existing:
                    self.db.execute("INSERT INTO active_signals VALUES (?,1,1)", (key,))
                    existing[key] = (True, 1)
                elif not existing[key][0]:
                    episode = existing[key][1] + 1
                    self.db.execute("UPDATE active_signals SET active=1,episode=? WHERE signal_key=?",
                                    (episode, key))
                    existing[key] = (True, episode)
            return {key: existing[key][1] for key in current_keys}
