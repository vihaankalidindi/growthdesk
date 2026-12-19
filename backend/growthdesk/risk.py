"""Independent trade admission. Strategy output never bypasses these checks."""
from __future__ import annotations

from dataclasses import dataclass, field
from math import floor, isfinite


@dataclass
class RiskConfig:
    risk_per_trade: float = 0.01
    daily_loss_limit: float = 0.02
    drawdown_limit: float = 0.10
    max_position: float = 0.10
    max_open_positions: int = 5
    max_options_allocation: float = 0.20
    max_net_short: float = 0.20
    max_spread_bps: float = 50.0
    min_average_volume: int = 1_000_000
    leverage_enabled: bool = False
    max_leverage: float = 2.0
    shorts_enabled: bool = False
    options_enabled: bool = False
    stocks_enabled: bool = True
    etfs_enabled: bool = True
    open_window_enabled: bool = False

    def validate(self):
        for key, default in vars(RiskConfig()).items():
            value = getattr(self, key)
            if isinstance(default, bool):
                if not isinstance(value, bool):
                    raise ValueError(f"{key} must be on or off")
            elif isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
                raise ValueError(f"{key} must be a finite number")
        fractions = (self.risk_per_trade, self.daily_loss_limit, self.drawdown_limit,
                     self.max_position, self.max_options_allocation, self.max_net_short)
        if any(not isfinite(value) or value <= 0 or value > 1 for value in fractions):
            raise ValueError("Risk fractions must be between zero and one")
        if self.risk_per_trade > 0.01 or self.daily_loss_limit > 0.02:
            raise ValueError("Risk per trade and daily loss caps cannot exceed hard system limits")
        if not isinstance(self.max_open_positions, int) or not 1 <= self.max_open_positions <= 50:
            raise ValueError("Invalid open-position limit")
        if self.max_net_short > 0.20:
            raise ValueError("Net short exposure cannot exceed 20%")
        if self.max_leverage < 1 or self.max_leverage > 2:
            raise ValueError("Leverage cannot exceed 2x")
        if self.max_spread_bps <= 0 or self.min_average_volume <= 0:
            raise ValueError("Invalid liquidity limits")


@dataclass
class RiskState:
    peak_equity: float
    day: str
    day_start_equity: float
    halted: bool = False
    halt_reason: str = ""
    blocked_today: bool = False
    last_equity: float | None = None
    absolute_loss_floor: float | None = None

    def observe(self, today: str, equity: float, config: RiskConfig) -> None:
        if not isfinite(equity) or equity <= 0:
            self.halted = True
            self.halt_reason = "Account equity is invalid"
            return
        if today != self.day:
            baseline = self.last_equity if self.last_equity is not None else equity
            self.day, self.day_start_equity, self.blocked_today = today, baseline, False
        self.last_equity = equity
        self.peak_equity = max(self.peak_equity, equity)
        if self.absolute_loss_floor is not None and equity <= self.absolute_loss_floor:
            self.halted = True
            self.halt_reason = "Maximum acceptable live loss reached"
        if equity <= self.peak_equity * (1 - config.drawdown_limit):
            self.halted = True
            self.halt_reason = "Portfolio drawdown kill switch"
        if equity <= self.day_start_equity * (1 - config.daily_loss_limit):
            self.blocked_today = True

    def review_and_resume(self, equity: float, acknowledged: bool) -> None:
        if not acknowledged or equity <= 0 or not isfinite(equity):
            raise ValueError("Explicit review and a valid equity mark are required")
        if self.absolute_loss_floor is not None and equity <= self.absolute_loss_floor:
            raise ValueError("Equity is still at or below the configured live loss floor")
        self.halted = False
        self.halt_reason = ""
        self.peak_equity = equity
        self.last_equity = equity


@dataclass(frozen=True)
class Portfolio:
    equity: float
    cash: float
    gross_exposure: float
    position_values: dict[str, float] = field(default_factory=dict)
    options_allocation: float = 0.0
    net_short: float = 0.0


@dataclass(frozen=True)
class TradeIntent:
    symbol: str
    asset_type: str  # stock, etf, option
    direction: str  # long, short
    price: float
    atr: float
    stop: float
    limit: float
    bid: float
    ask: float
    average_daily_volume: int
    order_type: str = "limit"
    minutes_after_open: int = 60
    earnings_today: bool = False
    strategy_open_approved: bool = False
    event_strategy_approved: bool = False
    option_structure: str | None = None
    option_max_loss: float | None = None
    collateral_sufficient: bool = False


@dataclass(frozen=True)
class RiskDecision:
    allowed: bool
    units: int
    reasons: tuple[str, ...]
    risk_dollars: float = 0.0
    sizing_reason: str = ""


def assess_and_record(intent: TradeIntent, portfolio: Portfolio, config: RiskConfig,
                      state: RiskState, today: str, record) -> RiskDecision:
    decision = assess(intent, portfolio, config, state, today)
    record("risk_decision", "Approved" if decision.allowed else "; ".join(decision.reasons),
           {"symbol": intent.symbol, "allowed": decision.allowed, "units": decision.units,
            "reasons": decision.reasons, "sizing": decision.sizing_reason})
    return decision


def assess(intent: TradeIntent, portfolio: Portfolio, config: RiskConfig,
           state: RiskState, today: str) -> RiskDecision:
    config.validate()
    state.observe(today, portfolio.equity, config)
    reasons = []
    if state.halted:
        reasons.append(state.halt_reason)
    if state.blocked_today:
        reasons.append("Daily loss cap reached")
    if intent.asset_type not in ("stock", "etf", "option"):
        reasons.append("Unsupported asset type")
    if intent.asset_type == "stock" and not config.stocks_enabled:
        reasons.append("Stocks disabled")
    if intent.asset_type == "etf" and not config.etfs_enabled:
        reasons.append("ETFs disabled")
    if intent.asset_type == "option" and not config.options_enabled:
        reasons.append("Options disabled")
    if intent.direction not in ("long", "short"):
        reasons.append("Unsupported direction")
    if intent.direction == "short" and not config.shorts_enabled:
        reasons.append("Shorts disabled")
    if intent.order_type not in ("limit", "stop_limit"):
        reasons.append("Limit or stop-limit order required")
    prices = (intent.price, intent.atr, intent.stop, intent.limit, intent.bid, intent.ask)
    exposures = (portfolio.gross_exposure, portfolio.options_allocation, portfolio.net_short)
    if (any(not isfinite(value) or value <= 0 for value in prices) or
        any(not isfinite(value) or value < 0 for value in exposures) or
        not isfinite(portfolio.cash) or any(not isfinite(value) for value in portfolio.position_values.values())):
        return RiskDecision(False, 0, tuple(reasons + ["Invalid price, ATR, stop, quote, or account exposure"]))
    if (not isfinite(intent.average_daily_volume) or intent.average_daily_volume < config.min_average_volume
        or intent.ask < intent.bid):
        reasons.append("Insufficient liquidity or invalid quote")
    elif (intent.ask - intent.bid) / ((intent.ask + intent.bid) / 2) * 10_000 > config.max_spread_bps:
        reasons.append("Bid-ask spread too wide")
    if intent.minutes_after_open < 15 and not (config.open_window_enabled and intent.strategy_open_approved):
        reasons.append("First 15 minutes blocked")
    if intent.earnings_today and not intent.event_strategy_approved:
        reasons.append("Earnings-day entry blocked")
    if intent.symbol not in portfolio.position_values and len(portfolio.position_values) >= config.max_open_positions:
        reasons.append("Open-position limit reached")
    entry = max(intent.price, intent.limit) if intent.direction == "long" else min(intent.price, intent.limit)
    if intent.direction == "long" and intent.stop >= min(intent.price, intent.limit):
        reasons.append("Long position requires a stop below entry")
    if intent.direction == "short" and intent.stop <= max(intent.price, intent.limit):
        reasons.append("Short position requires a stop above entry")
    distance = abs(entry - intent.stop)
    if intent.atr > 0 and not (1.5 <= distance / intent.atr <= 2.5):
        reasons.append("Stop must be 1.5–2.5 ATR from entry")
    if intent.asset_type == "option":
        allowed_structures = {"vertical", "iron_condor", "covered_call", "cash_secured_put"}
        if intent.option_structure not in allowed_structures or not intent.collateral_sufficient:
            reasons.append("Defined-risk option structure and collateral required")
        if not intent.option_max_loss or not isfinite(intent.option_max_loss) or intent.option_max_loss <= 0:
            reasons.append("Known maximum option loss required")
    if intent.direction == "short" and intent.asset_type == "option":
        reasons.append("Naked short options forbidden")
    if reasons:
        return RiskDecision(False, 0, tuple(reasons))

    budget = portfolio.equity * config.risk_per_trade
    per_unit_risk = intent.option_max_loss if intent.asset_type == "option" else distance
    units = floor(budget / per_unit_risk)
    position_capacity = max(0, portfolio.equity * config.max_position -
                            abs(portfolio.position_values.get(intent.symbol, 0)))
    unit_exposure = max(intent.price, intent.limit)
    units = min(units, floor(position_capacity / unit_exposure))
    if intent.asset_type == "option":
        option_capacity = max(0, portfolio.equity * config.max_options_allocation - portfolio.options_allocation)
        units = min(units, floor(option_capacity / intent.option_max_loss),
                    floor(portfolio.cash / intent.option_max_loss))
    elif intent.direction == "short":
        short_capacity = max(0, portfolio.equity * config.max_net_short - portfolio.net_short)
        units = min(units, floor(short_capacity / unit_exposure))
    elif not (config.leverage_enabled and intent.asset_type == "etf"):
        units = min(units, floor(max(0, portfolio.cash) / intent.limit))
    if config.leverage_enabled and intent.asset_type != "etf":
        # Enabling leverage never grants it to stocks or options.
        gross_limit = portfolio.equity
    else:
        gross_limit = portfolio.equity * (config.max_leverage if config.leverage_enabled else 1)
    units = min(units, floor(max(0, gross_limit - portfolio.gross_exposure) / unit_exposure))
    if units < 1:
        return RiskDecision(False, 0, ("Risk, cash, exposure, or allocation budget permits no whole unit",))
    return RiskDecision(True, units, (), units * per_unit_risk,
                        f"{units} units at up to {config.risk_per_trade:.2%} equity risk and a "
                        f"{distance / intent.atr:.1f} ATR stop, capped by exposure and cash")
