"""Collections Settlement Forecast — assemble the Cash Flow table + the Monday lock.

Reads that are not UNLK-Financial SQL live here: the P&L Sandbox lines (UNLK
HTTPS), Finance's manual adjustments and the weekly locks (analytics_hub).
Each leg fails on its own into a named gap; the pure maths is in
``cash_forecast_cashflow`` / ``cash_forecast_pnl``.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Optional

from app.services.cash_forecast import HORIZON_WEEKS, Sources, finance_week, week_at
from app.services.cash_forecast_cashflow import build_rows, history_rows, lock_payload
from app.services.cash_forecast_pnl import build_events, place, years_needed
from app.services.cash_forecast_sources import (
    AP_CASHFLOW_EXCLUDED_CODES,
    freshness,
    load_sources,
)
from app.services.cash_forecast_store import (
    has_lock,
    insert_lock,
    read_adjustments,
    read_locks,
)
from app.services.cash_forecast_unlk import load_sandbox
from app.services.cash_forecast_weeks import _settlement_weeks

logger = logging.getLogger(__name__)

#: Locked past weeks shown above the current week.
HISTORY_WEEKS = 4
#: Weeks Finance may enter adjustments for (past history … horizon).
ADJUSTABLE_BACK_WEEKS = HISTORY_WEEKS


async def load_cashflow(src: Sources, hub, weeks: int = HORIZON_WEEKS) -> dict:
    """``{"rows": [history…, week 0…], "meta": {...}}`` for the 13-week tab."""
    fws = [week_at(src.week, k) for k in range(weeks)]
    gaps: list[str] = []
    sandbox, pnl_error = await load_sandbox(years_needed(fws))
    if pnl_error:
        gaps.append(pnl_error)
    cells = place(build_events(sandbox, src.today, fws) if sandbox else [], fws, sandbox is not None)

    adjustments: Optional[list[dict]] = None
    locks: dict[str, dict] = {}
    first = src.week.start - timedelta(weeks=HISTORY_WEEKS)
    if hub is None:
        gaps.append("Manual adjustments and weekly locks unavailable (analytics hub not connected)")
    else:
        try:
            adjustments = await read_adjustments(hub, first, fws[-1].start)
        except Exception as e:  # noqa: BLE001 — that column reads as unknown
            logger.warning("cash forecast: adjustments read failed: %s", e)
            gaps.append("Manual adjustments could not be read")
        try:
            locks = await read_locks(hub, first, src.week.start)
        except Exception as e:  # noqa: BLE001 — live values stand in, said so
            logger.warning("cash forecast: week locks read failed: %s", e)
            gaps.append("Weekly locks could not be read — this week shows live values")
    for name in src.errors:
        gaps.append(f"Source failed: {name}")

    rows = build_rows(src, weeks, _settlement_weeks(src, weeks), cells, adjustments, locks)
    history = history_rows(locks, adjustments, src.week.start.isoformat())
    return {
        "rows": history + rows,
        "meta": {
            "gaps": gaps,
            "this_week_locked": src.week.start.isoformat() in locks,
            "ap_excluded_vendor_codes": list(AP_CASHFLOW_EXCLUDED_CODES),
            "settlements_unplaced": round(src.settlements_future, 2)
            if src.settlements_future is not None else None,
            "adjustable_from": first.isoformat(),
            "adjustable_to": fws[-1].start.isoformat(),
        },
    }


async def capture_week_lock(hub, financial_pool, gold_pool, today: date) -> dict:
    """The Monday snapshot: lock this week's Projected / Promise / Settlements / AP.

    Runs Mon–Fri (Tuesday onward = catch-up when Monday failed); Saturday and
    Sunday the week is still open. Never overwrites a lock. Raises when a
    locked field is unknown so the run is recorded as FAILED and retried — a
    partial baseline must never become the immutable one.
    """
    if hub is None or financial_pool is None:
        raise RuntimeError("hub or FINANCIAL pool not configured")
    if today.weekday() > 4:
        return {"status": "weekend", "today": today.isoformat()}
    week = finance_week(today)
    if await has_lock(hub, week.start):
        return {"status": "exists", "week_start": week.start.isoformat()}
    src = await load_sources(financial_pool, gold_pool, week, today)
    table = await load_cashflow(src, hub)
    row0 = next(r for r in table["rows"] if r["week_offset"] == 0)
    payload = lock_payload(row0)
    if payload is None:
        missing = [f for f in ("projected", "promise_to_pay", "settlements", "ap") if row0.get(f) is None]
        raise RuntimeError(f"week {week.start} not locked — unknown: {', '.join(missing)}")
    created = await insert_lock(hub, week.start, payload, freshness(src))
    return {"status": "locked" if created else "exists", "week_start": week.start.isoformat(),
            **{f: payload[f] for f in ("projected", "promise_to_pay", "settlements", "ap")}}
