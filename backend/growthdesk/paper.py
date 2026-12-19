"""Auditable simulated orders and isolated paper account storage."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from random import Random
import json
import sqlite3
from .data import Bar


@dataclass(frozen=True)
class PaperOrder:
    order_id: str
    strategy: str
    signal: str
    decision_date: str
    symbol: str
    side: str
    units: float
    limit_price: float
    stop_loss: float | None
    target_price: float | None
    sizing_reason: str
    atr: float
    spread_bps: float = 6.0


@dataclass(frozen=True)
class PaperFill:
    order_id: str
    strategy: str
    signal: str
    decision_date: str
    fill_date: str
    symbol: str
    side: str
    requested_units: float
    filled_units: float
    price: float
    stop_loss: float | None
    target_price: float | None
    sizing_reason: str
    assumed_slippage: float
    commission: float
    regulatory_fee: float
    partial: bool
    realized_pnl: float | None = None
    holding_sessions: int | None = None


@dataclass
class PaperPosition:
    units: float
    cost_basis: float
    stop_loss: float
    entry_date: str
    strategy: str
    target_price: float | None = None


@dataclass
class PaperAccount:
    starting_cash: float = 100_000.0
    cash: float = 100_000.0
    positions: dict[str, PaperPosition] = field(default_factory=dict)
    fills: list[PaperFill] = field(default_factory=list)
    equity_curve: list[tuple[str, float]] = field(default_factory=list)
    peak_equity: float = 100_000.0
    max_drawdown: float = 0.0
    halted: bool = False
    comparison_curves: dict[str, list] = field(default_factory=dict)

    def equity(self, prices: dict[str, float]) -> float:
        return self.cash + sum(position.units * prices[symbol] for symbol, position in self.positions.items())

    def mark(self, day: str, prices: dict[str, float]) -> float:
        value = self.equity(prices)
        self.peak_equity = max(self.peak_equity, value)
        self.max_drawdown = max(self.max_drawdown, 1 - value / self.peak_equity)
        self.equity_curve.append((day, value))
        return value

    def apply_fill(self, fill: PaperFill) -> None:
        units = fill.filled_units
        fee = fill.commission + fill.regulatory_fee
        if fill.side == "buy":
            total = units * fill.price + fee
            if total > self.cash + 1e-7:
                raise ValueError("Paper order exceeds available cash")
            existing = self.positions.get(fill.symbol)
            if existing:
                basis = (existing.cost_basis * existing.units + total) / (existing.units + units)
                existing.cost_basis = basis
                existing.units += units
                existing.stop_loss = max(existing.stop_loss, fill.stop_loss or 0)
            else:
                if fill.stop_loss is None:
                    raise ValueError("Every new position needs a stop")
                self.positions[fill.symbol] = PaperPosition(units, total / units, fill.stop_loss,
                                                            fill.fill_date, fill.strategy, fill.target_price)
            self.cash -= total
        elif fill.side == "sell":
            existing = self.positions.get(fill.symbol)
            if existing is None or units > existing.units + 1e-8:
                raise ValueError("Cannot sell more than held paper units")
            self.cash += units * fill.price - fee
            existing.units -= units
            if existing.units < 1e-8:
                del self.positions[fill.symbol]
        else:
            raise ValueError("Unsupported paper side")
        self.fills.append(fill)


class PaperExecutionModel:
    """At an eligible daily bar, 10% of orders fill partially, seeded for replayability."""
    def __init__(self, seed: int = 1):
        self.random = Random(seed)

    def try_fill(self, order: PaperOrder, bar: Bar) -> PaperFill | None:
        if order.units <= 0 or order.limit_price <= 0 or order.atr <= 0:
            raise ValueError("Invalid paper order")
        if order.side == "buy":
            eligible = bar.low <= order.limit_price
        elif order.side == "sell":
            eligible = bar.high >= order.limit_price
        else:
            raise ValueError("Unsupported paper side")
        if not eligible:
            return None
        partial = self.random.random() < 0.10
        partial = partial and order.units >= 2
        filled = max(1, int(order.units * self.random.uniform(0.2, 0.8))) if partial else order.units
        # Fill at the submitted limit. This grants no price improvement even if the bar
        # trades through it. Intraday queue position and latency are unavailable.
        price = order.limit_price
        half_spread = price * order.spread_bps / 20_000
        assumed_slippage = filled * (half_spread + 0.05 * order.atr)
        commission = 0.0  # US stock/ETF commission assumption for this model.
        regulatory_fee = filled * price * 0.00001 if order.side == "sell" else 0.0
        return PaperFill(order.order_id, order.strategy, order.signal, order.decision_date,
                         bar.date, order.symbol, order.side, order.units, filled, price,
                         order.stop_loss, order.target_price, order.sizing_reason,
                         assumed_slippage, commission, regulatory_fee, partial)


class PaperJournal:
    def __init__(self, path: Path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS paper_accounts (
                id TEXT PRIMARY KEY, epoch INTEGER NOT NULL, state_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS paper_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT, account_id TEXT NOT NULL,
                epoch INTEGER NOT NULL, recorded_at TEXT NOT NULL,
                event_date TEXT NOT NULL, kind TEXT NOT NULL, payload_json TEXT NOT NULL
            );
        """)

    def load(self, account_id: str) -> tuple[int, PaperAccount] | None:
        row = self.db.execute("SELECT epoch,state_json FROM paper_accounts WHERE id=?", (account_id,)).fetchone()
        if not row:
            return None
        raw = json.loads(row[1])
        raw["positions"] = {symbol: PaperPosition(**value) for symbol, value in raw["positions"].items()}
        raw["fills"] = [PaperFill(**value) for value in raw["fills"]]
        raw["equity_curve"] = [tuple(point) for point in raw["equity_curve"]]
        return row[0], PaperAccount(**raw)

    def commit(self, account_id: str, account: PaperAccount, kind: str, event_date: str,
               details: dict, *, reset: bool = False) -> None:
        if not account_id or len(account_id) > 80:
            raise ValueError("Invalid paper account id")
        prior = self.db.execute("SELECT epoch FROM paper_accounts WHERE id=?", (account_id,)).fetchone()
        epoch = (prior[0] + 1 if reset else prior[0]) if prior else 1
        now = datetime.now(timezone.utc).isoformat()
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO paper_accounts VALUES (?,?,?)",
                            (account_id, epoch, json.dumps(asdict(account), allow_nan=False)))
            self.db.execute("INSERT INTO paper_events (account_id,epoch,recorded_at,event_date,kind,payload_json) VALUES (?,?,?,?,?,?)",
                            (account_id, epoch, now, event_date, kind, json.dumps(details, allow_nan=False)))

    def events(self, account_id: str) -> list[dict]:
        rows = self.db.execute(
            "SELECT epoch,recorded_at,event_date,kind,payload_json FROM paper_events WHERE account_id=? ORDER BY id",
            (account_id,),
        ).fetchall()
        return [dict(epoch=row[0], recorded_at=row[1], event_date=row[2], kind=row[3],
                     details=json.loads(row[4])) for row in rows]

    def commit_batch(self, account_id: str, account: PaperAccount,
                     events: list[tuple[str, str, dict]], *, reset: bool = False) -> None:
        if not account_id or len(account_id) > 80:
            raise ValueError("Invalid paper account id")
        prior = self.db.execute("SELECT epoch FROM paper_accounts WHERE id=?", (account_id,)).fetchone()
        epoch = (prior[0] + 1 if reset else prior[0]) if prior else 1
        now = datetime.now(timezone.utc).isoformat()
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO paper_accounts VALUES (?,?,?)",
                            (account_id, epoch, json.dumps(asdict(account), allow_nan=False)))
            self.db.executemany(
                "INSERT INTO paper_events (account_id,epoch,recorded_at,event_date,kind,payload_json) VALUES (?,?,?,?,?,?)",
                [(account_id, epoch, now, day, kind, json.dumps(details, allow_nan=False))
                 for kind, day, details in events],
            )

    def close(self):
        self.db.close()
