"""Local settings and append-only decision log. Every attempted toggle is recorded."""
from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from statistics import mean, stdev
from math import sqrt, isfinite
import re
import csv
import io
import json
import sqlite3
from threading import RLock
from uuid import uuid4
from .gate import GateEvidence, TRADE_TYPES, auto_gate, live_gate
from .feeds import SOURCE_BY_ID
from .risk import RiskConfig, RiskState

VALIDATED_PAPER = {"dual_momentum", "etf_trend"}
ALL_STRATEGIES = ("dual_momentum", "cross_sectional_momentum", "quality_profitability",
                  "etf_trend", "etf_mean_reversion")


def defaults() -> dict:
    return {
        "mode": "paper", "broker": "alpaca", "direction": "long_only",
        "ibkr_paper_account_id": None,
        "monitor_enabled": False, "live_etfs_enabled": False,
        "assets": {"stocks": True, "etfs": True, "options": False},
        "strategies": {name: name == "dual_momentum" for name in ALL_STRATEGIES},
        "paper_approval": {kind: "manual" for kind in TRADE_TYPES},
        "live_approval": {kind: "manual" for kind in TRADE_TYPES},
        "risk": asdict(RiskConfig()),
        "live_capital": None, "max_acceptable_loss": None,
        "warning_read": False, "paper_report_seen": False,
        "performance_override": False, "live_enabled_by_user": False,
        "ai_sources": [], "ai_auto_refresh": True, "stock_watchlist": [],
        "manual_cash": None, "manual_portfolio_complete": False,
    }


class SettingsStore:
    def __init__(self, path: Path, *, risk_tests_passed: bool = False):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        path.chmod(0o600)
        for suffix in ("-wal", "-shm"):
            companion = path.with_name(path.name + suffix)
            if companion.exists():
                companion.chmod(0o600)
        self.lock = RLock()
        self.risk_tests_passed = risk_tests_passed
        self.paper_admitted = set(VALIDATED_PAPER)
        with self.db:
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS configuration (
                    id INTEGER PRIMARY KEY CHECK(id=1), value_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, recorded_at TEXT NOT NULL,
                    kind TEXT NOT NULL, reason TEXT NOT NULL, payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS forward_marks (
                    date TEXT PRIMARY KEY, equity REAL NOT NULL, spy_close REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS forward_fills (
                    broker_order_id TEXT PRIMARY KEY, fill_date TEXT NOT NULL, trade_type TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS live_manual_days (
                    trade_type TEXT NOT NULL, date TEXT NOT NULL, PRIMARY KEY(trade_type,date)
                );
                CREATE TABLE IF NOT EXISTS risk_breaches (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, trade_type TEXT NOT NULL,
                    date TEXT NOT NULL, reason TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS risk_states (
                    mode TEXT PRIMARY KEY, value_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS global_halt (
                    id INTEGER PRIMARY KEY CHECK(id=1), reason TEXT NOT NULL,
                    recorded_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS proposals (
                    id TEXT PRIMARY KEY, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
                    mode TEXT NOT NULL, status TEXT NOT NULL, payload_json TEXT NOT NULL,
                    response_json TEXT
                );
                CREATE TABLE IF NOT EXISTS report_views (
                    id INTEGER PRIMARY KEY CHECK(id=1), viewed_at TEXT NOT NULL,
                    mark_count INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS manual_holdings (
                    id TEXT PRIMARY KEY, symbol TEXT NOT NULL, quantity TEXT NOT NULL,
                    acquired_on TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS model_research_notes (
                    id TEXT PRIMARY KEY, created_at TEXT NOT NULL, note TEXT NOT NULL,
                    sections_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS broker_accounts (
                    scope TEXT PRIMARY KEY, account_id TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS monitor_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, event_key TEXT NOT NULL UNIQUE,
                    recorded_at TEXT NOT NULL, title TEXT NOT NULL, message TEXT NOT NULL
                );
            """)
            self.db.execute("INSERT OR IGNORE INTO configuration VALUES (1,?)", (json.dumps(defaults()),))
            if "qqq_close" not in {row[1] for row in self.db.execute("PRAGMA table_info(forward_marks)")}:
                self.db.execute("ALTER TABLE forward_marks ADD COLUMN qqq_close REAL")
            if "scope" not in {row[1] for row in self.db.execute("PRAGMA table_info(global_halt)")}:
                self.db.execute("ALTER TABLE global_halt ADD COLUMN scope TEXT")

    def close(self):
        self.db.close()

    def get(self) -> dict:
        with self.lock:
            saved = json.loads(self.db.execute("SELECT value_json FROM configuration WHERE id=1").fetchone()[0])
            config = defaults()
            for key, value in config.items():
                if isinstance(value, dict):
                    value.update({name: saved[key][name] for name in value
                                  if isinstance(saved.get(key), dict) and name in saved[key]})
                elif key in saved:
                    config[key] = saved[key]
            config["ai_sources"] = [source_id for source_id in config.get("ai_sources", [])
                                    if source_id in SOURCE_BY_ID]
            config.setdefault("ai_auto_refresh", True)
            config.setdefault("stock_watchlist", [])
            config.setdefault("manual_cash", None)
            config.setdefault("manual_portfolio_complete", False)
            return config

    def manual_holdings(self) -> list[dict]:
        """Private user-entered lots; never included in model context or broker orders."""
        with self.lock:
            rows = self.db.execute(
                "SELECT id,symbol,quantity,acquired_on FROM manual_holdings "
                "ORDER BY acquired_on DESC,created_at DESC").fetchall()
        return [{"id": row[0], "symbol": row[1], "quantity": row[2],
                 "acquired_on": row[3]} for row in rows]

    def add_manual_holding(self, symbol: str, quantity: str, acquired_on: str) -> dict:
        if not isinstance(symbol, str) or not re.fullmatch(r"[A-Z]{1,6}", symbol):
            raise ValueError("Enter a stock ticker with 1–6 letters, such as AAPL")
        if not isinstance(quantity, str) or not re.fullmatch(r"\d+(?:\.\d{1,8})?", quantity):
            raise ValueError("Enter a positive share count with up to eight decimal places")
        try:
            shares = Decimal(quantity)
        except InvalidOperation:
            raise ValueError("Enter a valid share count") from None
        if not 0 < shares <= Decimal("1000000000"):
            raise ValueError("Share count must be greater than zero and at most one billion")
        if not isinstance(acquired_on, str) or not re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", acquired_on):
            raise ValueError("Enter purchase date as MM.DD.YYYY")
        try:
            purchased = datetime.strptime(acquired_on, "%m.%d.%Y").date()
        except ValueError:
            raise ValueError("Enter a real purchase date as MM.DD.YYYY") from None
        if purchased < date(1900, 1, 1) or purchased > date.today():
            raise ValueError("Purchase date must be between 1900 and today")
        item = {"id": uuid4().hex, "symbol": symbol,
                "quantity": str(shares), "acquired_on": purchased.isoformat()}
        with self.lock, self.db:
            self.db.execute("INSERT INTO manual_holdings VALUES (?,?,?,?,?)",
                            (item["id"], symbol, item["quantity"], item["acquired_on"],
                             datetime.now(timezone.utc).isoformat()))
            self.log("manual_holding_add", "Private manual holding added",
                     {"id": item["id"], "symbol": symbol})
            self.update("manual_portfolio_complete", False)
        return item

    def remove_manual_holding(self, holding_id: str) -> None:
        if not isinstance(holding_id, str) or not re.fullmatch(r"[0-9a-f]{32}", holding_id):
            raise ValueError("Unknown manual holding")
        with self.lock, self.db:
            row = self.db.execute("SELECT symbol FROM manual_holdings WHERE id=?",
                                  (holding_id,)).fetchone()
            if not row:
                raise ValueError("Manual holding was already removed")
            self.db.execute("DELETE FROM manual_holdings WHERE id=?", (holding_id,))
            self.log("manual_holding_remove", "Private manual holding removed",
                     {"id": holding_id, "symbol": row[0]})
            self.update("manual_portfolio_complete", False)

    def model_research_notes(self) -> list[dict]:
        with self.lock:
            rows = self.db.execute(
                "SELECT id,created_at,note,sections_json FROM model_research_notes "
                "ORDER BY created_at DESC LIMIT 30").fetchall()
        return [{"id": row[0], "created_at": row[1], "note": row[2],
                 "sections": json.loads(row[3])} for row in rows]

    def save_model_research_note(self, job_id: str, answer: str, sections: list[str]) -> dict:
        if (not isinstance(job_id, str) or not re.fullmatch(r"[0-9a-f]{32}", job_id) or
            not isinstance(answer, str) or not answer.strip() or len(answer) > 12_000 or
            not isinstance(sections, list) or not sections or
            any(not isinstance(section, str) or len(section) > 30 for section in sections)):
            raise ValueError("Only a completed local model answer with shared research can be saved")
        stamp = datetime.now(timezone.utc).isoformat()
        clipped = answer.strip()[:1200]
        with self.lock, self.db:
            self.db.execute("INSERT OR IGNORE INTO model_research_notes VALUES (?,?,?,?)",
                            (job_id, stamp, clipped, json.dumps(sections)))
            self.log("model_note_save", "Saved local model research note",
                     {"id": job_id, "sections": sections})
            row = self.db.execute("SELECT id,created_at,note,sections_json FROM model_research_notes "
                                  "WHERE id=?", (job_id,)).fetchone()
        return {"id": row[0], "created_at": row[1], "note": row[2],
                "sections": json.loads(row[3])}

    def log(self, kind: str, reason: str, payload: dict) -> None:
        with self.lock, self.db:
            self.db.execute("INSERT INTO events (recorded_at,kind,reason,payload_json) VALUES (?,?,?,?)",
                            (datetime.now(timezone.utc).isoformat(), kind, reason,
                             json.dumps(payload, allow_nan=False)))

    def monitor_event(self, key: str, title: str, message: str) -> None:
        with self.lock, self.db:
            inserted = self.db.execute("INSERT OR IGNORE INTO monitor_events (event_key,recorded_at,title,message) VALUES (?,?,?,?)",
                                       (key, datetime.now(timezone.utc).isoformat(), title, message)).rowcount
            if inserted:
                self.log("monitor_alert", title, {"message": message})

    def monitor_events(self) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT id,recorded_at,title,message FROM monitor_events ORDER BY id DESC LIMIT 30").fetchall()
        return [{"id": row[0], "at": row[1], "title": row[2], "message": row[3]} for row in rows]

    def evidence(self, config: dict | None = None) -> GateEvidence:
        config = config or self.get()
        marks = self.db.execute("SELECT date,equity,spy_close FROM forward_marks ORDER BY date").fetchall()
        report_view = self.db.execute("SELECT mark_count FROM report_views WHERE id=1").fetchone()
        fills = self.db.execute("SELECT COUNT(*) FROM forward_fills").fetchone()[0]
        manual = dict(self.db.execute("SELECT trade_type,COUNT(*) FROM live_manual_days GROUP BY trade_type"))
        breaches = dict(self.db.execute("SELECT trade_type,COUNT(*) FROM risk_breaches GROUP BY trade_type"))
        sharpe = drawdown = account_return = spy_return = None
        if len(marks) >= 2:
            returns = [current[1] / previous[1] - 1 for previous, current in zip(marks, marks[1:])]
            average = mean(returns)
            volatility = stdev(returns) * sqrt(252) if len(returns) > 1 else 0
            sharpe = average * 252 / volatility if volatility else 0
            peak, drawdown = marks[0][1], 0.0
            for _, value, _ in marks:
                peak = max(peak, value)
                drawdown = max(drawdown, 1 - value / peak)
            account_return = marks[-1][1] / marks[0][1] - 1
            spy_return = marks[-1][2] / marks[0][2] - 1
        return GateEvidence(
            forward_paper_days=len(marks), forward_paper_trades=fills,
            paper_sharpe=sharpe, paper_max_drawdown=drawdown,
            paper_return=account_return, spy_return=spy_return,
            paper_report_seen=(config["paper_report_seen"] and bool(report_view) and
                               report_view[0] == len(marks)),
            performance_override=config["performance_override"],
            risk_tests_passed=self.risk_tests_passed,
            live_capital=config["live_capital"], max_acceptable_loss=config["max_acceptable_loss"],
            warning_read=config["warning_read"], live_enabled_by_user=config["live_enabled_by_user"],
            manual_live_days=manual, live_risk_breaches=breaches,
            auto_enabled_by_user={kind: config["live_approval"][kind] == "auto" for kind in TRADE_TYPES},
        )

    def gate_status(self) -> dict:
        with self.lock:
            evidence = self.evidence()
            return {"live_allowed": not live_gate(evidence), "reasons": live_gate(evidence),
                    "auto": {kind: {"allowed": not auto_gate(evidence, kind),
                                    "reasons": auto_gate(evidence, kind)} for kind in TRADE_TYPES},
                    "paper_days": evidence.forward_paper_days,
                    "paper_trades": evidence.forward_paper_trades,
                    "paper_sharpe": evidence.paper_sharpe,
                    "paper_drawdown": evidence.paper_max_drawdown,
                    "paper_return": evidence.paper_return,
                    "spy_return": evidence.spy_return}

    def forward_summary(self) -> dict:
        with self.lock:
            marks = self.db.execute("SELECT date,equity,spy_close,qqq_close FROM forward_marks ORDER BY date").fetchall()
            if not marks:
                return {"message": "No forward Alpaca paper marks yet. Sync the paper account."}
            latest = marks[-1]
            prior = marks[-2] if len(marks) >= 2 else None
            week_start = marks[max(0, len(marks) - 6)]
            start_day = week_start[0]
            fills = self.db.execute("SELECT COUNT(*) FROM forward_fills WHERE fill_date>=?", (start_day,)).fetchone()[0]
            return {"date": latest[0], "equity": latest[1],
                    "daily_return": latest[1] / prior[1] - 1 if prior else None,
                    "week_start": start_day,
                    "week_return": latest[1] / week_start[1] - 1,
                    "spy_week_return": latest[2] / week_start[2] - 1,
                    "qqq_week_return": latest[3] / week_start[3] - 1 if latest[3] and week_start[3] else None,
                    "week_fills": fills,
                    "underperformed_spy_week": latest[1] / week_start[1] < latest[2] / week_start[2]}

    def forward_report(self, *, mark_viewed: bool = False) -> dict:
        with self.lock:
            marks = self.db.execute("SELECT date,equity,spy_close,qqq_close FROM forward_marks ORDER BY date").fetchall()
            fills = self.db.execute("SELECT broker_order_id,fill_date,trade_type FROM forward_fills ORDER BY fill_date").fetchall()
            if mark_viewed:
                with self.db:
                    self.db.execute("INSERT OR REPLACE INTO report_views VALUES (1,?,?)",
                                    (datetime.now(timezone.utc).isoformat(), len(marks)))
                    self.log("forward_report_view", "User opened complete forward paper report",
                             {"paper_days": len(marks), "paper_trades": len(fills)})
            gate = self.gate_status()
            return {"marks": [{"date": day, "equity": equity, "spy_close": spy, "qqq_close": qqq}
                              for day, equity, spy, qqq in marks],
                    "fills": [{"broker_order_id": order_id, "date": day, "trade_type": kind}
                              for order_id, day, kind in fills],
                    "metrics": gate,
                    "underperformed_spy": (gate["paper_return"] is not None and
                                           gate["spy_return"] is not None and
                                           gate["paper_return"] <= gate["spy_return"]),
                    "note": "Alpaca paper does not simulate dividends. This report uses broker equity and adjusted SPY benchmark closes; review that mismatch before a performance override."}

    def update(self, path: str, value) -> tuple[bool, str, dict]:
        with self.lock:
            config = self.get()
            if path == "live_budget":
                capital = value.get("capital") if isinstance(value, dict) else None
                loss = value.get("maximum_loss") if isinstance(value, dict) else None
                if (any(isinstance(amount, bool) or not isinstance(amount, (int, float)) or
                        not isfinite(amount) or amount <= 0 for amount in (capital, loss)) or loss > capital):
                    return self._reject(path, "Enter positive dollar amounts with maximum loss at most the live capital", config)
                config.update(live_capital=capital, max_acceptable_loss=loss)
                with self.db:
                    self.db.execute("UPDATE configuration SET value_json=? WHERE id=1", (json.dumps(config),))
                    self.log("toggle_change", "Saved live budget", {"path": path, "value": value})
                return True, "Saved live capital and maximum loss", config
            parts = path.split(".")
            direct = {"mode", "broker", "direction", "ibkr_paper_account_id", "monitor_enabled", "live_etfs_enabled",
                      "live_capital", "max_acceptable_loss",
                      "warning_read", "paper_report_seen", "performance_override", "live_enabled_by_user",
                      "ai_sources", "ai_auto_refresh", "stock_watchlist",
                      "manual_cash", "manual_portfolio_complete"}
            map_keys = {"assets", "strategies", "paper_approval", "live_approval", "risk"}
            valid = (len(parts) == 1 and parts[0] in direct) or (
                len(parts) == 2 and parts[0] in map_keys and parts[1] in config[parts[0]])
            if not valid:
                self.log("toggle_block", "Unknown setting", {"path": path})
                return False, "Unknown setting", config
            if path in ("live_capital", "max_acceptable_loss"):
                if value is not None and (not isinstance(value, (int, float)) or isinstance(value, bool) or not isfinite(value) or value <= 0):
                    return self._reject(path, "Enter a positive amount", config)
            elif path == "manual_cash":
                if value is not None and (not isinstance(value, (int, float)) or isinstance(value, bool)
                                          or not isfinite(value) or value < 0):
                    return self._reject(path, "Enter available cash as zero or a positive amount", config)
            elif path in ("warning_read", "paper_report_seen", "performance_override", "live_enabled_by_user",
                           "ai_auto_refresh", "manual_portfolio_complete", "monitor_enabled", "live_etfs_enabled"):
                if not isinstance(value, bool):
                    return self._reject(path, "Expected on or off", config)
            elif path == "ai_sources":
                if (not isinstance(value, list) or len(value) > 10 or
                    any(not isinstance(item, str) or item not in SOURCE_BY_ID for item in value) or
                    len(set(value)) != len(value)):
                    return self._reject(path, "Choose unique sources from the ten approved feeds", config)
            elif path == "stock_watchlist":
                if (not isinstance(value, list) or len(value) > 12 or
                    any(not isinstance(item, str) or not re.fullmatch(r"[A-Z]{1,6}", item)
                        for item in value) or len(set(value)) != len(value)):
                    return self._reject(path, "Use up to 12 unique US tickers with 1–6 letters", config)
            elif parts[0] in ("assets", "strategies") and not isinstance(value, bool):
                return self._reject(path, "Expected on or off", config)
            elif parts[0] in ("paper_approval", "live_approval") and value not in ("manual", "auto"):
                return self._reject(path, "Choose manual or auto", config)
            elif path == "mode" and value not in ("paper", "live"):
                return self._reject(path, "Choose paper or live", config)
            elif path == "broker" and value not in ("alpaca", "ibkr", "fidelity"):
                return self._reject(path, "Unknown broker", config)
            elif path == "ibkr_paper_account_id" and (not isinstance(value, str) or
                    not re.fullmatch(r"DU[0-9]{1,16}", value)):
                return self._reject(path, "IBKR paper account must start with DU and contain digits", config)
            elif path == "direction" and value not in ("long_only", "long_short"):
                return self._reject(path, "Choose long-only or long/short", config)
            if len(parts) == 1:
                config[parts[0]] = value
            else:
                config[parts[0]][parts[1]] = value
            if parts[0] == "assets":
                config["risk"][parts[1] + "_enabled"] = value
            if path == "direction":
                config["risk"]["shorts_enabled"] = value == "long_short"
            if path == "risk.shorts_enabled":
                config["direction"] = "long_short" if value else "long_only"
            if parts[0] == "risk":
                try:
                    RiskConfig(**config["risk"]).validate()
                except (ValueError, TypeError) as error:
                    return self._reject(path, str(error), self.get())
            if parts[0] == "strategies" and value and parts[1] not in self.paper_admitted:
                return self._reject(path, "This strategy has not passed the paper admission review", self.get())
            if path == "performance_override" and value and not config["paper_report_seen"]:
                return self._reject(path, "Read the full paper report before overriding performance", self.get())
            if path == "paper_report_seen" and value and not self.evidence(config).paper_report_seen:
                return self._reject(path, "Open the latest full forward paper report first", self.get())
            if path == "performance_override" and value and not self.evidence(config).paper_report_seen:
                return self._reject(path, "Open the latest full forward paper report first", self.get())
            if path in ("live_enabled_by_user", "live_etfs_enabled") and value:
                reasons = live_gate(self.evidence(config))
                if reasons:
                    return self._reject(path, " ".join(reasons), self.get())
            if path == "mode" and value == "live":
                reasons = live_gate(self.evidence(config))
                if reasons or config["broker"] != "alpaca":
                    broker_reason = "Live execution currently requires Alpaca; Fidelity is manual only and IBKR is paper only."
                    return self._reject(path, broker_reason if config["broker"] != "alpaca" else " ".join(reasons), self.get())
            if path == "live_approval.etfs" and value == "auto" and not config["live_etfs_enabled"]:
                return self._reject(path, "Enable live ETFs manually before enabling ETF auto-execution", self.get())
            if path == "broker" and value != "alpaca" and config["mode"] == "live":
                return self._reject(path, "Switch to paper mode before changing the live broker", self.get())
            if parts[0] == "live_approval" and value == "auto":
                reasons = auto_gate(self.evidence(config), parts[1])
                if reasons:
                    return self._reject(path, " ".join(reasons), self.get())
            if path in ("warning_read", "live_enabled_by_user", "live_etfs_enabled") and not value:
                config["live_approval"] = {kind: "manual" for kind in TRADE_TYPES}
                if path != "live_etfs_enabled":
                    config["live_etfs_enabled"] = False
            with self.db:
                self.db.execute("UPDATE configuration SET value_json=? WHERE id=1", (json.dumps(config),))
                self.db.execute("INSERT INTO events (recorded_at,kind,reason,payload_json) VALUES (?,?,?,?)",
                                (datetime.now(timezone.utc).isoformat(), "toggle_change", "Applied",
                                 json.dumps({"path": path, "value": value}, allow_nan=False)))
            return True, "Applied immediately", config

    def _reject(self, path, reason, config):
        self.log("toggle_block", reason, {"path": path})
        return False, reason, config

    def record_forward_mark(self, day: str, equity: float, spy_close: float,
                            qqq_close: float | None = None) -> None:
        if any(not isfinite(value) or value <= 0 for value in (equity, spy_close)) or (
                qqq_close is not None and (not isfinite(qqq_close) or qqq_close <= 0)):
            raise ValueError("Invalid forward paper mark")
        date.fromisoformat(day)
        with self.lock, self.db:
            inserted = self.db.execute("INSERT OR IGNORE INTO forward_marks VALUES (?,?,?,?)",
                                       (day, equity, spy_close, qqq_close)).rowcount
            if inserted:
                self.log("paper_mark", "Broker paper account synced", {"date": day, "equity": equity})

    def record_forward_fill(self, broker_order_id: str, day: str, trade_type: str,
                            client_id: str | None = None) -> None:
        if trade_type not in TRADE_TYPES:
            raise ValueError("Unknown trade type")
        with self.lock, self.db:
            row = self.db.execute("SELECT mode,status FROM proposals WHERE id=?",
                                  (client_id or broker_order_id,)).fetchone()
            if not row or row[0] != "paper" or row[1] not in ("submitted", "unknown", "partially_filled", "filled"):
                return
            date.fromisoformat(day)
            if self.db.execute("INSERT OR IGNORE INTO forward_fills VALUES (?,?,?)",
                               (broker_order_id, day, trade_type)).rowcount:
                self.log("paper_fill", "Broker paper fill synced", {"order_id": broker_order_id, "date": day})

    def bind_account(self, scope: str, account_id: str) -> None:
        """Keep observed equity and fills tied to the account that produced them."""
        if not isinstance(account_id, str) or not account_id:
            raise ValueError("The broker did not identify the account")
        with self.lock, self.db:
            row = self.db.execute("SELECT account_id FROM broker_accounts WHERE scope=?", (scope,)).fetchone()
            if row and row[0] != account_id:
                raise ValueError("This broker account differs from the account used for existing risk and paper records. Reconnect the original account before continuing.")
            if row is None:
                if scope == "alpaca:paper":
                    marks = self.db.execute("SELECT COUNT(*) FROM forward_marks").fetchone()[0]
                    fills = self.db.execute("SELECT COUNT(*) FROM forward_fills").fetchone()[0]
                    if marks or fills:
                        self.db.execute("CREATE TABLE IF NOT EXISTS prior_forward_marks AS SELECT * FROM forward_marks")
                        self.db.execute("CREATE TABLE IF NOT EXISTS prior_forward_fills AS SELECT * FROM forward_fills")
                        self.db.execute("DELETE FROM forward_marks")
                        self.db.execute("DELETE FROM forward_fills")
                        self.db.execute("DELETE FROM report_views")
                        self.log("paper_evidence_archive", "Older evidence lacked a verified account identity", {"days": marks, "fills": fills})
                self.db.execute("INSERT INTO broker_accounts VALUES (?,?)", (scope, account_id))

    def risk_state(self, mode: str, today: str, equity: float, previous_close: float,
                   absolute_floor: float | None = None) -> RiskState:
        with self.lock:
            row = self.db.execute("SELECT value_json FROM risk_states WHERE mode=?", (mode,)).fetchone()
            if row:
                state = RiskState(**json.loads(row[0]))
                if absolute_floor is not None:
                    state.absolute_loss_floor = max(state.absolute_loss_floor, absolute_floor) \
                        if state.absolute_loss_floor is not None else absolute_floor
                if state.day != today:
                    state.day, state.day_start_equity, state.blocked_today = today, previous_close, False
            else:
                state = RiskState(max(equity, previous_close), today, previous_close,
                                  absolute_loss_floor=absolute_floor, last_equity=previous_close)
            halt = self.db.execute("SELECT reason FROM global_halt WHERE id=1").fetchone()
            if halt:
                state.halted, state.halt_reason = True, halt[0]
            return state

    def save_risk_state(self, mode: str, state: RiskState) -> None:
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO risk_states VALUES (?,?)",
                            (mode, json.dumps(asdict(state), allow_nan=False)))
            if state.halted:
                old = self.db.execute("SELECT reason FROM global_halt WHERE id=1").fetchone()
                if not old:
                    self.db.execute("INSERT INTO global_halt VALUES (1,?,?,?)",
                                    (state.halt_reason, datetime.now(timezone.utc).isoformat(), mode))
                    self.log("risk_halt", state.halt_reason, {"mode": mode})

    def halt_status(self) -> dict:
        with self.lock:
            row = self.db.execute("SELECT reason,recorded_at,scope FROM global_halt WHERE id=1").fetchone()
            return {"halted": bool(row), "reason": row[0] if row else "",
                    "since": row[1] if row else None, "scope": row[2] if row else None}

    def review_and_resume(self, mode: str, equity: float, acknowledged: bool) -> dict:
        with self.lock:
            halt = self.halt_status()
            if not halt["halted"]:
                raise ValueError("There is no drawdown halt to review")
            if halt["scope"] is not None and halt["scope"] != mode:
                raise ValueError("Switch to the broker and mode that triggered the halt before reviewing it")
            if not acknowledged:
                raise ValueError("Explicit review is required")
            states = self.db.execute("SELECT mode,value_json FROM risk_states").fetchall()
            with self.db:
                for state_mode, raw in states:
                    state = RiskState(**json.loads(raw))
                    state.review_and_resume(equity if state_mode == mode else state.last_equity or state.peak_equity,
                                            acknowledged=True)
                    self.db.execute("UPDATE risk_states SET value_json=? WHERE mode=?",
                                    (json.dumps(asdict(state)), state_mode))
                self.db.execute("DELETE FROM global_halt WHERE id=1")
                self.log("risk_resume", "User reviewed and re-enabled entries", {"mode": mode})
            return self.halt_status()

    def record_live_manual_fill(self, client_id: str, day: str, trade_type: str) -> None:
        if trade_type not in TRADE_TYPES:
            raise ValueError("Unknown trade type")
        with self.lock:
            row = self.db.execute("SELECT response_json FROM proposals WHERE id=? AND mode='live'",
                                  (client_id,)).fetchone()
            if not row or not row[0] or json.loads(row[0]).get("approval") != "manual":
                return
            with self.db:
                self.db.execute("INSERT OR IGNORE INTO live_manual_days VALUES (?,?)", (trade_type, day))
                self.log("live_manual_fill", "Broker confirmed a manually approved fill",
                         {"id": client_id, "date": day, "trade_type": trade_type})

    def record_risk_breach(self, day: str, trade_type: str, reason: str) -> None:
        if trade_type not in TRADE_TYPES:
            raise ValueError("Unknown trade type")
        with self.lock, self.db:
            self.db.execute("INSERT INTO risk_breaches (trade_type,date,reason) VALUES (?,?,?)",
                            (trade_type, day, reason))
            self.log("risk_breach", reason, {"date": day, "trade_type": trade_type})

    def put_proposal(self, proposal_id: str, created: str, expires: str,
                     mode: str, payload: dict) -> None:
        with self.lock, self.db:
            self.db.execute("INSERT INTO proposals VALUES (?,?,?,?,?,?,NULL)",
                            (proposal_id, created, expires, mode, "pending",
                             json.dumps(payload, allow_nan=False)))
            self.log("order_proposal", "Awaiting approval", {"id": proposal_id,
                                                               "symbol": payload["symbol"], "mode": mode})

    def proposals(self) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT id,created_at,expires_at,mode,status,payload_json,response_json FROM proposals ORDER BY created_at DESC LIMIT 100").fetchall()
        return [dict(id=row[0], created_at=row[1], expires_at=row[2], mode=row[3], status=row[4],
                     proposal=json.loads(row[5]), response=json.loads(row[6]) if row[6] else None)
                for row in rows]

    def claim_proposal(self, proposal_id: str) -> dict:
        with self.lock:
            row = self.db.execute("SELECT expires_at,payload_json FROM proposals WHERE id=? AND status='pending'",
                                  (proposal_id,)).fetchone()
            if not row:
                raise ValueError("Proposal is absent or already processed")
            if datetime.fromisoformat(row[0]) <= datetime.now(timezone.utc):
                with self.db:
                    self.db.execute("UPDATE proposals SET status='expired' WHERE id=?", (proposal_id,))
                    self.log("order_expired", "Unsent proposal timed out", {"id": proposal_id})
                raise ValueError("Proposal expired; generate a new signal")
            with self.db:
                changed = self.db.execute("UPDATE proposals SET status='submitting' WHERE id=? AND status='pending'",
                                          (proposal_id,)).rowcount
            if changed != 1:
                raise ValueError("Proposal was processed concurrently")
            return json.loads(row[1])

    def finish_proposal(self, proposal_id: str, status: str, response: dict) -> None:
        if status not in ("submitted", "unknown", "blocked", "rejected", "needs_confirmation"):
            raise ValueError("Invalid order status")
        with self.lock, self.db:
            self.db.execute("UPDATE proposals SET status=?,response_json=? WHERE id=? AND status='submitting'",
                            (status, json.dumps(response, allow_nan=False), proposal_id))
            self.log("order_" + status, response.get("message", status), {"id": proposal_id})

    def resolve_broker_order(self, client_id: str, status: str, filled_units: float = 0,
                             average_price: float | None = None) -> None:
        if status not in ("partially_filled", "filled", "canceled", "rejected", "expired", "submitted"):
            return
        with self.lock, self.db:
            row = self.db.execute("SELECT status,response_json FROM proposals WHERE id=?", (client_id,)).fetchone()
            if not row or row[0] not in ("submitted", "unknown", "submitting", "partially_filled"):
                return
            response = json.loads(row[1]) if row[1] else {}
            if row[0] == status and response.get("filled_units") == filled_units:
                return
            response.update({"filled_units": filled_units, "average_price": average_price,
                             "message": "Broker status: " + status.replace("_", " ")})
            self.db.execute("UPDATE proposals SET status=?,response_json=? WHERE id=?",
                            (status, json.dumps(response, allow_nan=False), client_id))
            self.log("order_status", response["message"], {"id": client_id, "filled_units": filled_units,
                                                          "average_price": average_price})

    def discard_proposal(self, proposal_id: str) -> dict:
        with self.lock, self.db:
            changed = self.db.execute("UPDATE proposals SET status='discarded' WHERE id=? AND status='pending'",
                                      (proposal_id,)).rowcount
            if not changed:
                raise ValueError("Only unsent proposals can be discarded. Check any submitted order at your broker.")
            self.log("order_discarded", "User discarded an unsent proposal", {"id": proposal_id})
            return {"id": proposal_id, "status": "discarded"}

    def finish_uncertain(self, proposal_id: str) -> None:
        with self.lock, self.db:
            updated = self.db.execute("UPDATE proposals SET status='reviewed' WHERE id=? AND status IN ('unknown','submitting')",
                                      (proposal_id,)).rowcount
            if not updated:
                raise ValueError("Order status changed while reviewing it. Sync the broker again.")
            self.log("order_reviewed", "User and broker check found no working order or matching holding", {"id": proposal_id})

    def has_unresolved_order(self, symbol: str | None, mode: str) -> bool:
        with self.lock, self.db:
            now = datetime.now(timezone.utc).isoformat()
            expired = self.db.execute("UPDATE proposals SET status='expired' WHERE status='pending' AND expires_at<=?", (now,)).rowcount
            if expired:
                self.log("order_expired", "Unsent proposals timed out", {"count": expired})
            rows = self.db.execute("SELECT payload_json FROM proposals WHERE mode=? AND status IN ('pending','submitting','unknown','submitted','partially_filled')",
                                   (mode,)).fetchall()
        return bool(rows) if symbol is None else any(json.loads(row[0]).get("symbol") == symbol for row in rows)

    def export_events(self) -> str:
        with self.lock:
            rows = self.db.execute("SELECT recorded_at,kind,reason,payload_json FROM events ORDER BY id").fetchall()
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["recorded_at", "kind", "reason", "details"])
        writer.writerows(rows)
        return output.getvalue()
