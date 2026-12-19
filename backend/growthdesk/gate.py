"""Live authorization is derived from forward-paper evidence and explicit user choices."""
from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite

TRADE_TYPES = ("stocks", "etfs", "options", "short_stock")


@dataclass
class GateEvidence:
    forward_paper_days: int = 0
    forward_paper_trades: int = 0
    paper_sharpe: float | None = None
    paper_max_drawdown: float | None = None
    paper_return: float | None = None
    spy_return: float | None = None
    paper_report_seen: bool = False
    performance_override: bool = False
    risk_tests_passed: bool = False
    live_capital: float | None = None
    max_acceptable_loss: float | None = None
    warning_read: bool = False
    live_enabled_by_user: bool = False
    manual_live_days: dict[str, int] = field(default_factory=dict)
    live_risk_breaches: dict[str, int] = field(default_factory=dict)
    auto_enabled_by_user: dict[str, bool] = field(default_factory=dict)


def live_gate(evidence: GateEvidence) -> list[str]:
    reasons = []
    if evidence.forward_paper_days < 60:
        reasons.append(f"Need 60 distinct forward paper days; have {evidence.forward_paper_days}.")
    if evidence.forward_paper_trades < 50:
        reasons.append(f"Need 50 forward paper trades; have {evidence.forward_paper_trades}.")
    figures = (evidence.paper_sharpe, evidence.paper_max_drawdown, evidence.paper_return, evidence.spy_return)
    performance_ok = (all(value is not None and isfinite(value) for value in figures) and
                      evidence.paper_sharpe > 0.5 and 0 <= evidence.paper_max_drawdown < 0.10 and
                      evidence.paper_return > evidence.spy_return)
    if not performance_ok and not (evidence.performance_override and evidence.paper_report_seen):
        reasons.append("Paper performance must beat the gate or you must explicitly override after reading its full report.")
    if not evidence.risk_tests_passed:
        reasons.append("Risk engine tests have not passed.")
    if evidence.live_capital is None or not isfinite(evidence.live_capital) or evidence.live_capital <= 0:
        reasons.append("Set live capital in the app.")
    if (evidence.max_acceptable_loss is None or not isfinite(evidence.max_acceptable_loss) or
        evidence.max_acceptable_loss <= 0 or
        evidence.live_capital is None or evidence.max_acceptable_loss > evidence.live_capital):
        reasons.append("Set a valid maximum acceptable live loss in the app.")
    if not evidence.warning_read:
        reasons.append("Read and acknowledge the live-trading warning.")
    if not evidence.live_enabled_by_user:
        reasons.append("Enable live trading manually.")
    return reasons


def auto_gate(evidence: GateEvidence, trade_type: str) -> list[str]:
    if trade_type not in TRADE_TYPES:
        return ["Unknown trade type."]
    reasons = live_gate(evidence)
    if evidence.manual_live_days.get(trade_type, 0) < 30:
        reasons.append(f"Need 30 distinct days of live manual trading in {trade_type}.")
    if evidence.live_risk_breaches.get(trade_type, 0):
        reasons.append(f"A risk-limit breach occurred in {trade_type} manual trading.")
    if not evidence.auto_enabled_by_user.get(trade_type, False):
        reasons.append(f"Enable {trade_type} auto-execution explicitly.")
    return reasons
