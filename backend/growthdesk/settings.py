"""Local settings and append-only decision log. Every attempted toggle is recorded."""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean, stdev
from math import sqrt, isfinite
import csv
import io
import json
import sqlite3
from threading import RLock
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
        "assets": {"stocks": True, "etfs": True, "options": False},
        "strategies": {name: name == "dual_momentum" for name in ALL_STRATEGIES},
        "paper_approval": {kind: "manual" for kind in TRADE_TYPES},
        "live_approval": {kind: "manual" for kind in TRADE_TYPES},
        "risk": asdict(RiskConfig()),
        "live_capital": None, "max_acceptable_loss": None,
        "warning_read": False, "paper_report_seen": False,
        "performance_override": False, "live_enabled_by_user": False,
        "ai_sources": [], "ai_auto_refresh": True,
    }


class SettingsStore:
    def __init__(self, path: Path, *, risk_tests_passed: bool = False):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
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
            """)
            self.db.execute("INSERT OR IGNORE INTO configuration VALUES (1,?)", (json.dumps(defaults()),))

    def close(self):
        self.db.close()

    def get(self) -> dict:
        with self.lock:
            config = json.loads(self.db.execute("SELECT value_json FROM configuration WHERE id=1").fetchone()[0])
            config.setdefault("ai_sources", [])
            config.setdefault("ai_auto_refresh", True)
            return config

    def log(self, kind: str, reason: str, payload: dict) -> None:
        with self.lock, self.db:
            self.db.execute("INSERT INTO events (recorded_at,kind,reason,payload_json) VALUES (?,?,?,?)",
                            (datetime.now(timezone.utc).isoformat(), kind, reason,
                             json.dumps(payload, allow_nan=False)))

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
            marks = self.db.execute("SELECT date,equity,spy_close FROM forward_marks ORDER BY date").fetchall()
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
                    "week_fills": fills,
                    "underperformed_spy_week": latest[1] / week_start[1] < latest[2] / week_start[2]}

    def forward_report(self, *, mark_viewed: bool = False) -> dict:
        with self.lock:
            marks = self.db.execute("SELECT date,equity,spy_close FROM forward_marks ORDER BY date").fetchall()
            fills = self.db.execute("SELECT broker_order_id,fill_date,trade_type FROM forward_fills ORDER BY fill_date").fetchall()
            if mark_viewed:
                with self.db:
                    self.db.execute("INSERT OR REPLACE INTO report_views VALUES (1,?,?)",
                                    (datetime.now(timezone.utc).isoformat(), len(marks)))
                    self.log("forward_report_view", "User opened complete forward paper report",
                             {"paper_days": len(marks), "paper_trades": len(fills)})
            gate = self.gate_status()
            return {"marks": [{"date": day, "equity": equity, "spy_close": spy}
                              for day, equity, spy in marks],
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
            parts = path.split(".")
            direct = {"mode", "broker", "direction", "ibkr_paper_account_id",
                      "live_capital", "max_acceptable_loss",
                      "warning_read", "paper_report_seen", "performance_override", "live_enabled_by_user",
                      "ai_sources", "ai_auto_refresh"}
            map_keys = {"assets", "strategies", "paper_approval", "live_approval", "risk"}
            valid = (len(parts) == 1 and parts[0] in direct) or (
                len(parts) == 2 and parts[0] in map_keys and parts[1] in config[parts[0]])
            if not valid:
                self.log("toggle_block", "Unknown setting", {"path": path})
                return False, "Unknown setting", config
            if path in ("live_capital", "max_acceptable_loss"):
                if value is not None and (not isinstance(value, (int, float)) or isinstance(value, bool) or not isfinite(value) or value <= 0):
                    return self._reject(path, "Enter a positive amount", config)
            elif path in ("warning_read", "paper_report_seen", "performance_override", "live_enabled_by_user", "ai_auto_refresh"):
                if not isinstance(value, bool):
                    return self._reject(path, "Expected on or off", config)
            elif path == "ai_sources":
                if (not isinstance(value, list) or len(value) > 10 or
                    any(not isinstance(item, str) or item not in SOURCE_BY_ID for item in value) or
                    len(set(value)) != len(value)):
                    return self._reject(path, "Choose unique sources from the ten approved feeds", config)
            elif parts[0] in ("assets", "strategies") and not isinstance(value, bool):
                return self._reject(path, "Expected on or off", config)
            elif parts[0] in ("paper_approval", "live_approval") and value not in ("manual", "auto"):
                return self._reject(path, "Choose manual or auto", config)
            elif path == "mode" and value not in ("paper", "live"):
                return self._reject(path, "Choose paper or live", config)
            elif path == "broker" and value not in ("alpaca", "ibkr", "fidelity"):
                return self._reject(path, "Unknown broker", config)
            elif path == "ibkr_paper_account_id" and (not isinstance(value, str) or
                    not value.startswith("DU") or not value[2:].isdigit()):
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
            if path == "live_enabled_by_user" and value:
                reasons = live_gate(self.evidence(config))
                if reasons:
                    return self._reject(path, " ".join(reasons), self.get())
            if path == "mode" and value == "live":
                reasons = live_gate(self.evidence(config))
                if reasons or config["broker"] != "alpaca":
                    broker_reason = "Live execution currently requires Alpaca; Fidelity is manual only and IBKR is paper only."
                    return self._reject(path, broker_reason if config["broker"] != "alpaca" else " ".join(reasons), self.get())
            if path == "broker" and value != "alpaca" and config["mode"] == "live":
                return self._reject(path, "Switch to paper mode before changing the live broker", self.get())
            if parts[0] == "live_approval" and value == "auto":
                reasons = auto_gate(self.evidence(config), parts[1])
                if reasons:
                    return self._reject(path, " ".join(reasons), self.get())
            with self.db:
                self.db.execute("UPDATE configuration SET value_json=? WHERE id=1", (json.dumps(config),))
                self.db.execute("INSERT INTO events (recorded_at,kind,reason,payload_json) VALUES (?,?,?,?)",
                                (datetime.now(timezone.utc).isoformat(), "toggle_change", "Applied",
                                 json.dumps({"path": path, "value": value}, allow_nan=False)))
            return True, "Applied immediately", config

    def _reject(self, path, reason, config):
        self.log("toggle_block", reason, {"path": path})
        return False, reason, config

    def record_forward_mark(self, day: str, equity: float, spy_close: float) -> None:
        if equity <= 0 or spy_close <= 0:
            raise ValueError("Invalid forward paper mark")
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO forward_marks VALUES (?,?,?)", (day, equity, spy_close))
            self.log("paper_mark", "Broker paper account synced", {"date": day, "equity": equity})

    def record_forward_fill(self, broker_order_id: str, day: str, trade_type: str,
                            client_id: str | None = None) -> None:
        if trade_type not in TRADE_TYPES:
            raise ValueError("Unknown trade type")
        with self.lock, self.db:
            row = self.db.execute("SELECT mode,status FROM proposals WHERE id=?",
                                  (client_id or broker_order_id,)).fetchone()
            if not row or row[0] != "paper" or row[1] not in ("submitted", "unknown", "filled"):
                return
            self.db.execute("INSERT OR IGNORE INTO forward_fills VALUES (?,?,?)",
                            (broker_order_id, day, trade_type))
            self.log("paper_fill", "Broker paper fill synced", {"order_id": broker_order_id, "date": day})

    def risk_state(self, mode: str, today: str, equity: float, previous_close: float,
                   absolute_floor: float | None = None) -> RiskState:
        with self.lock:
            row = self.db.execute("SELECT value_json FROM risk_states WHERE mode=?", (mode,)).fetchone()
            if row:
                state = RiskState(**json.loads(row[0]))
                if mode == "live" and state.absolute_loss_floor is None:
                    state.absolute_loss_floor = absolute_floor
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
                self.db.execute("INSERT OR REPLACE INTO global_halt VALUES (1,?,?)",
                                (state.halt_reason, datetime.now(timezone.utc).isoformat()))
                if not old:
                    self.log("risk_halt", state.halt_reason, {"mode": mode})

    def halt_status(self) -> dict:
        with self.lock:
            row = self.db.execute("SELECT reason,recorded_at FROM global_halt WHERE id=1").fetchone()
            return {"halted": bool(row), "reason": row[0] if row else "",
                    "since": row[1] if row else None}

    def review_and_resume(self, mode: str, equity: float, acknowledged: bool) -> dict:
        with self.lock:
            if not self.halt_status()["halted"]:
                raise ValueError("There is no drawdown halt to review")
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
                raise ValueError("Proposal expired; generate a new signal")
            with self.db:
                changed = self.db.execute("UPDATE proposals SET status='submitting' WHERE id=? AND status='pending'",
                                          (proposal_id,)).rowcount
            if changed != 1:
                raise ValueError("Proposal was processed concurrently")
            return json.loads(row[1])

    def finish_proposal(self, proposal_id: str, status: str, response: dict) -> None:
        if status not in ("submitted", "unknown", "blocked"):
            raise ValueError("Invalid order status")
        with self.lock, self.db:
            self.db.execute("UPDATE proposals SET status=?,response_json=? WHERE id=? AND status='submitting'",
                            (status, json.dumps(response, allow_nan=False), proposal_id))
            self.log("order_" + status, response.get("message", status), {"id": proposal_id})

    def resolve_broker_order(self, client_id: str, status: str) -> None:
        if status not in ("filled", "canceled", "rejected", "expired"):
            return
        with self.lock, self.db:
            self.db.execute("UPDATE proposals SET status=? WHERE id=? AND status IN ('submitted','unknown','submitting')",
                            (status, client_id))
            self.log("order_status", status, {"id": client_id})

    def has_unresolved_order(self, symbol: str | None, mode: str) -> bool:
        with self.lock:
            rows = self.db.execute("SELECT payload_json FROM proposals WHERE mode=? AND status IN ('pending','submitting','unknown','submitted')",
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
