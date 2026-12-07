"""Collections Settlement Forecast — the Cash Flow table (request 2026-12-07).

Finance's PDF "Cashflow Nov 30" restructures the 13-week tab:

  Cash In  = Promise to Pay + Other Incomes (Ramp Rewards, CD Interest,
             Aircraft, Sweep) + Manual Adjustments
  Cash Out = Settlements + Accounts Payable (Sandbox-projected vendors
             excluded) + Payroll + Loans + Shareholder Distribution + Loan to
             SEEK + Analysis service charge + Allie & Ollie + Manual Adjustments
  Net = Cash In − Cash Out;  Cumulative = running sum of Net

**Projected** (everything paid strictly on its due date) is shown as a
reference only — it never enters Cash In or Net.

Projected and Promise to Pay are UNLK-Financial's AR Collections → Weekly
Review columns, rebuilt from the same tables with the same rules (engine
``buildWeeklySummary`` / ``buildPromisedIndex``; UNLK §17), extended from 5 to
13 weeks with the same rules. Every Monday the current week's Projected,
Promise, Settlements and AP are LOCKED (``cash_forecast_lock``) and the locked
values replace the live ones for that week.

Pure functions; unknown is ``None`` and poisons every total it feeds (§93).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from typing import Optional

from app.services.cash_forecast import (
    CATCH_UP_DAYS,
    Sources,
    _r,
    add_known,
    forecast_week_offset,
    pay_date,
    week_at,
    week_index,
)
from app.services.cash_forecast_pnl import CASH_IN_COLUMNS, CASH_OUT_COLUMNS

LOCKED_FIELDS = ("projected", "promise_to_pay", "settlements", "ap")


def projected_by_week(src: Sources, weeks: int) -> Optional[list[float]]:
    """Weekly Review "Projected": open balance by terms week (past due folds
    into this week) + this week's cash on the due week of the order it paid."""
    if src.ar_orders is None or src.ar_snapshot is None or src.due_week_receipts is None:
        return None
    offset = forecast_week_offset(src.ar_snapshot, src.week)
    if offset is None:
        return None
    out = [0.0] * weeks
    for o in src.ar_orders:
        k = max(o.week_n - offset, 0)
        if k < weeks:
            out[k] += o.balance
    for r in src.due_week_receipts:
        k = 0 if r.when is None else max(week_index(r.when, src.week), 0)
        if k < weeks:
            out[k] += r.amount
    return out


def promise_by_week(src: Sources, weeks: int) -> Optional[list[float]]:
    """Weekly Review "Promise to pay": the open balance of every order with an
    open promise, on its earliest promised date (earlier dates fold into this
    week). Promises on orders no longer open are dropped (paid / credited)."""
    if src.ar_orders is None or src.promises is None:
        return None
    balance: dict[str, float] = defaultdict(float)
    for o in src.ar_orders:
        balance[o.order_id] += o.balance
    out = [0.0] * weeks
    for order_id, promised in src.promises.items():
        if order_id not in balance:
            continue
        k = max(week_index(promised, src.week), 0)
        if k < weeks:
            out[k] += balance[order_id]
    return out


def ap_cashflow_in_week(src: Sources, k: int) -> Optional[float]:
    """AP (Sandbox-projected vendors excluded) on its pay date; week 0 also
    carries past due up to 4 weeks (same rule as ``ap_in_week``)."""
    if src.ap_cashflow is None:
        return None
    wk = week_at(src.week, k)
    floor = src.week.start - timedelta(days=CATCH_UP_DAYS) if k == 0 else wk.start
    return sum(r.amount for r in src.ap_cashflow
               if (d := pay_date(r.when)) is not None and floor <= d <= wk.end)


def _manual(adjustments: Optional[list[dict]], week_start: str, direction: str
            ) -> tuple[Optional[float], list[dict]]:
    if adjustments is None:
        return None, []
    items = [a for a in adjustments if a["week_start"] == week_start and a["direction"] == direction]
    return round(sum(a["amount"] for a in items), 2), items


def totals(row: dict) -> dict:
    """Cash In / Cash Out / Net from a row's components (new dict)."""
    other = add_known(*(row[c] for c in CASH_IN_COLUMNS))
    cash_in = add_known(row["promise_to_pay"], other, row["manual_in"])
    cash_out = add_known(row["settlements"], row["ap"], *(row[c] for c in CASH_OUT_COLUMNS),
                         row["manual_out"])
    net = None if cash_in is None or cash_out is None else cash_in - cash_out
    return {**row, "other_incomes": _r(other), "cash_in": _r(cash_in),
            "cash_out": _r(cash_out), "net": _r(net)}


def build_rows(
    src: Sources,
    weeks: int,
    settlements: Optional[list[tuple[float, str]]],
    pnl_cells: list[dict],
    adjustments: Optional[list[dict]],
    locks: dict[str, dict],
) -> list[dict]:
    """The forward weeks (0 … weeks-1). ``locks`` maps week_start ISO → lock row."""
    projected = projected_by_week(src, weeks)
    promised = promise_by_week(src, weeks)
    rows, cumulative, known = [], 0.0, True
    for k in range(weeks):
        wk = week_at(src.week, k)
        start = wk.start.isoformat()
        settle, basis = settlements[k] if settlements else (None, None)
        manual_in, in_items = _manual(adjustments, start, "in")
        manual_out, out_items = _manual(adjustments, start, "out")
        cells = pnl_cells[k]
        row = {
            "week_offset": k, "week_start": start, "week_end": wk.end.isoformat(),
            "history": False, "locked": False, "locked_at": None,
            "projected": _r(projected[k]) if projected else None,
            "promise_to_pay": _r(promised[k]) if promised else None,
            **{c: cells[c]["amount"] for c in CASH_IN_COLUMNS + CASH_OUT_COLUMNS},
            "manual_in": manual_in, "manual_in_items": in_items,
            "settlements": _r(settle), "out_basis": basis,
            "ap": _r(ap_cashflow_in_week(src, k)),
            "manual_out": manual_out, "manual_out_items": out_items,
            "detail": {c: {"carried": cells[c]["carried"], "items": cells[c]["items"]}
                       for c in CASH_IN_COLUMNS + CASH_OUT_COLUMNS},
        }
        lock = locks.get(start)
        if lock is not None:
            row = {**row, **{f: lock[f] for f in LOCKED_FIELDS},
                   "locked": True, "locked_at": lock["locked_at"], "out_basis": "locked"}
        row = totals(row)
        known = known and row["net"] is not None
        cumulative += row["net"] or 0.0
        rows.append({**row, "cumulative": round(cumulative, 2) if known else None})
    return rows


def history_rows(locks: dict[str, dict], adjustments: Optional[list[dict]], before: str) -> list[dict]:
    """Locked PAST weeks, oldest first: the row as it stood when it was locked,
    with the manual adjustments as they are now (they may be added later)."""
    out = []
    for start in sorted(s for s in locks if s < before):
        stored = dict(locks[start]["row"])
        manual_in, in_items = _manual(adjustments, start, "in")
        manual_out, out_items = _manual(adjustments, start, "out")
        row = {**stored, "history": True, "locked": True, "locked_at": locks[start]["locked_at"],
               "manual_in": manual_in, "manual_in_items": in_items,
               "manual_out": manual_out, "manual_out_items": out_items}
        out.append({**totals(row), "cumulative": None})
    return out


def lock_payload(row: dict) -> Optional[dict]:
    """What the Monday job stores for week 0, or None while a locked field is unknown
    (a partial baseline must never become the immutable one)."""
    if any(row.get(f) is None for f in LOCKED_FIELDS):
        return None
    stored = {k: v for k, v in row.items()
              if k not in ("manual_in_items", "manual_out_items", "cumulative")}
    return {**{f: row[f] for f in LOCKED_FIELDS}, "row": stored}
