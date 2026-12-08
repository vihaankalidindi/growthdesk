"""Transparent, small preference adjustments from explicit decisions only."""
from __future__ import annotations

from collections import Counter
from decimal import Decimal


def learned_profile(decisions: list[dict], declared_risk: str | None) -> dict:
    counted = [row for row in decisions if row["response"] in ("done", "dismiss")]
    actions = {}
    factors = {}
    for kind in ("position", "sector", "hold"):
        rows = [row for row in counted if row["choice_kind"] == kind]
        done = sum(row["response"] == "done" for row in rows)
        total = len(rows)
        rate = round(done / total * 100) if total else None
        actions[kind] = {"done": done, "dismissed": total - done, "acceptance_pct": rate}
        # Small nudge among supported choices; saved risk limits always stay in force.
        # Hold remains the fallback; preference never hides a concentration breach.
        factors[kind] = "1.00" if kind == "hold" else \
            "1.10" if total >= 3 and rate >= 70 else "0.90" if total >= 3 and rate <= 30 else "1.00"
    sector_votes = Counter(row["sector"] for row in counted
                           if row["response"] == "dismiss" and row["reason"] == "prefer_sector"
                           and row["sector"])
    preferred = [name for name, count in sector_votes.most_common() if count >= 2]
    trim_rows = [row for row in counted if row["choice_action"] == "trim"]
    trim_done = sum(row["response"] == "done" for row in trim_rows)
    if len(trim_rows) < 5:
        observed = "Not enough decisions to infer a pattern"
    elif trim_done / len(trim_rows) >= 0.7:
        observed = "Often acts on concentration reviews"
    elif trim_done / len(trim_rows) <= 0.3:
        observed = "Often defers concentration changes"
    else:
        observed = "Mixed response to concentration reviews"
    sizes = [Decimal(row["suggested_value"]) for row in counted
             if row["response"] == "done" and row["choice_action"] == "trim"
             and row["suggested_value"] is not None]
    typical = str((sum(sizes, Decimal(0)) / len(sizes)).quantize(Decimal("0.01"))) if sizes else None
    return {"total_decisions": len(decisions), "counted_decisions": len(counted),
            "by_type": actions, "preferred_sectors": preferred,
            "preferred_sectors_note": "Inferred only after two dismissals marked 'I prefer this sector'.",
            "declared_risk": declared_risk, "observed_style": observed,
            "observed_style_note": "A decision pattern is not a measurement of financial risk tolerance.",
            "typical_suggested_trim_value": typical,
            "typical_value_note": "Average suggested value on choices marked Done; actual trades are not verified.",
            "score_factors": factors,
            "advisor_context": {"by_type": {kind: value["acceptance_pct"] for kind, value in actions.items()},
                                "preferred_sectors": preferred, "observed_style": observed}}
