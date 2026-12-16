"""AI chat `unbilled_backlog` — delivered loads not billed yet, CORP + DFW (2026-12-16).

The CEO asked "how many shipments over 2 days from delivery we haven't billed, and how much
money in total". Each division's Unbilled board (`/hold`) states its own uncapped totals;
nothing stated the company total, and the model may not add CORP and DFW itself. This reads
both boards AS THE USER (each report's own gate decides) and adds them in code, only when
both were read: the two scopes are disjoint (division marker rule), so the sum is the company.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

DIVISIONS: tuple[tuple[str, str], ...] = (
    ("CORP", "ops-portal-overview"),
    ("DFW", "ops-managers-portal-dfw"),
)
SECTION = "hold"
MAX_OVER_DAYS = 3650

UNBILLED_TOOL_DEFINITION: dict[str, Any] = {
    "name": "unbilled_backlog",
    "description": (
        "Loads NOT billed yet: count and revenue for CORP, DFW and the total, added by the portal. "
        "over_days=2 keeps loads delivered more than 2 days ago; omit it for the whole backlog."
    ),
    "input_schema": {
        "type": "object",
        "properties": {"over_days": {"type": "integer", "minimum": 0, "maximum": MAX_OVER_DAYS}},
        "additionalProperties": False,
    },
}


def division_row(division: str, body: dict) -> dict[str, Any]:
    """One division from its board's uncapped ``meta.totals``."""
    totals = body["meta"]["totals"]
    return {"division": division, "loads": totals["n_orders"], "revenue": totals["revenue"],
            "operational_gross_profit": totals["profit"]}


def payload_of(rows: list[dict], missing: list[dict], over_days: int | None,
               unbilled_from: str | None, freshness: dict[str, Any]) -> dict[str, Any]:
    scope = (f"delivered more than {over_days} days ago and not billed" if over_days is not None
             else "not billed yet (delivered or still in progress)")
    total = None
    if len(rows) == len(DIVISIONS):
        total = {"loads": sum(r["loads"] for r in rows),
                 "revenue": float(sum((Decimal(str(r["revenue"])) for r in rows), Decimal(0)))}
    return {
        "definition": f"loads {scope}; revenue = total charges still to invoice",
        "over_days": over_days,
        "total": total,
        "divisions": rows,
        **({"not_shown": missing, "note": "no company total: a division is missing"} if missing else {}),
        "orders_since": unbilled_from,
        "freshness": freshness,
    }
