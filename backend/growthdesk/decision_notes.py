"""Plain-language paper decision trail, with outcomes kept separate from forecasts."""
from __future__ import annotations

from .paper import PaperFill


def historical_decision_notes(fills: list[PaperFill]) -> list[dict]:
    notes = []
    for fill in fills:
        if fill.side == "buy":
            notes.append({
                "id": fill.order_id, "symbol": fill.symbol, "date": fill.fill_date,
                "kind": "entry", "status": "outcome pending",
                "explanation": (
                    f"The paper rule chose {fill.symbol} because {fill.signal}. "
                    "It sized the entry around an ATR stop and the independent risk limits. "
                    "This historical fill does not predict the next trade."),
                "review": "Wait for a completed exit before judging the outcome.",
                "lesson": "Keep the rule fixed and compare many later trades before adjusting it.",
            })
        elif fill.side == "sell":
            pnl = fill.realized_pnl
            if pnl is None:
                outcome = "The completed exit has no reliable profit figure."
            elif pnl >= 0:
                outcome = f"This completed paper exit gained ${pnl:,.2f} after modeled fees."
            else:
                outcome = f"This completed paper exit lost ${abs(pnl):,.2f} after modeled fees."
            lesson = ("Check whether stop exits repeatedly overshoot during gaps on later data."
                      if "stop" in fill.signal.lower() else
                      "Compare rule-driven exits with later unseen periods before changing the rule.")
            notes.append({
                "id": fill.order_id, "symbol": fill.symbol, "date": fill.fill_date,
                "kind": "exit", "status": "closed paper trade",
                "explanation": (
                    f"The paper rule exited {fill.symbol} because {fill.signal}. "
                    "The fill and any stop slippage came from the historical paper model. "
                    "No Fidelity order was placed."),
                "review": (f"{outcome} One outcome alone cannot show that the decision was smart; "
                           f"the next useful check is to test the same rule across unseen trades. {lesson}"),
                "lesson": lesson,
                "realized_pnl": pnl,
                "holding_sessions": fill.holding_sessions,
            })
    return notes
