"""Code-made report: Collections Settlement Forecast (request 2026-10-27).

"What are we expecting to collect and to pay this week, are we cash-flow
positive?" — and the 13 weeks after it. Definitions: ``services/cash_forecast``
(this week) and ``services/cash_forecast_weeks`` (weeks, customers, accuracy);
spec: docs/SPEC-COLLECTIONS-SETTLEMENT-FORECAST.md.

Every section reads ONE cached ``Sources`` load (60 s per CST week), so the four
tabs of one page view cost one round of UNLK-Financial reads, and the Teams AI
reading /this-week sees the same numbers as the page.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from app.clock import cst_today
from app.routers.deps import (
    get_financial_pool,
    require_report_access,
    require_report_write,
)
from app.services.cash_forecast import Sources, finance_week
from app.services.cash_forecast_snapshot import accuracy_since, read_snapshots
from app.services.cash_forecast_sources import freshness, load_sources
from app.services.cash_forecast_store import add_adjustment, delete_adjustment
from app.services.cash_forecast_table import ADJUSTABLE_BACK_WEEKS, load_cashflow
from app.services.cash_forecast_weeks import (
    compute_accuracy,
    compute_all,
    compute_by_customer,
)

logger = logging.getLogger(__name__)

REPORT_KEY = "collections-settlement-forecast"
CACHE_TTL_SECONDS = 60.0

router = APIRouter(tags=[REPORT_KEY], prefix=f"/custom/{REPORT_KEY}")

_cache: dict[str, tuple[float, Sources, dict]] = {}
_lock = asyncio.Lock()
#: The Cash Flow table (13-week tab) — its own cache: it also waits on the
#: P&L Sandbox (UNLK HTTPS), which the other tabs must not wait for.
_table_cache: dict[str, tuple[float, dict]] = {}
_table_lock = asyncio.Lock()


async def _load(request: Request) -> tuple[Sources, dict]:
    """Today's sources + ``compute_all``, cached ``CACHE_TTL_SECONDS``.

    The lock makes concurrent tabs share ONE read instead of stampeding the
    UNLK-Financial pool (max 3 connections).
    """
    pool = get_financial_pool(request)
    gold = getattr(request.app.state, "savings_pool", None)
    today = cst_today()
    key = today.isoformat()
    async with _lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_TTL_SECONDS:
            return hit[1], hit[2]
        src = await load_sources(pool, gold, finance_week(today), today)
        result = compute_all(src)
        _cache.clear()
        _cache[key] = (time.monotonic(), src, result)
        return src, result


async def _load_table(request: Request) -> tuple[Sources, dict]:
    src, _ = await _load(request)
    key = src.today.isoformat()
    async with _table_lock:
        hit = _table_cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_TTL_SECONDS:
            return src, hit[1]
        table = await load_cashflow(src, getattr(request.app.state, "pool", None))
        _table_cache.clear()
        _table_cache[key] = (time.monotonic(), table)
        return src, table


def invalidate_cache() -> None:
    """Drop both caches (an adjustment write, or the Monday lock job)."""
    _cache.clear()
    _table_cache.clear()


_invalidate = invalidate_cache


def _envelope(data, src: Sources, **meta) -> dict:
    return {"success": True, "data": data, "meta": {"freshness": freshness(src), **meta}}


@router.get("/this-week")
async def this_week(request: Request, _user: dict = Depends(require_report_access(REPORT_KEY))):
    """Cash in (collected / due / past due; committed vs expected) vs out (settlements + AP)."""
    src, result = await _load(request)
    return _envelope(result["this_week"], src)


@router.get("/weeks")
async def weeks(request: Request, _user: dict = Depends(require_report_access(REPORT_KEY))):
    """The Cash Flow table: locked past weeks + this week + 12 (request 2026-12-07).

    Cash In = Promise to Pay + Other Incomes + Manual; Cash Out = Settlements +
    AP + the P&L Sandbox lines + Manual; Projected is a reference column only.
    """
    src, table = await _load_table(request)
    _, result = await _load(request)
    return _envelope(table["rows"], src, **table["meta"],
                     this_week_committed_in=result["meta"]["this_week_committed_in"],
                     typical_week=result["meta"]["typical_week"])


@router.get("/by-customer")
async def by_customer(request: Request, _user: dict = Depends(require_report_access(REPORT_KEY))):
    """Bruce's per-customer expected collections, this week + 4, with open AR."""
    src, result = await _load(request)
    rows = compute_by_customer(src, result["forecasts"])
    if rows is None:
        raise HTTPException(status_code=503, detail="Shipped revenue or average pay days could not be read")
    return _envelope(rows, src, total=len(rows))


@router.get("/accuracy")
async def accuracy(request: Request, _user: dict = Depends(require_report_access(REPORT_KEY))):
    """Forecast vs actual for the last 12 weeks (stored daily forecasts vs receipts)."""
    src, _ = await _load(request)
    hub = getattr(request.app.state, "pool", None)
    snapshots: list[dict] = []
    if hub is not None:
        try:
            snapshots = await read_snapshots(hub, accuracy_since(src.week.start))
        except Exception as e:  # the history half reads as empty, the receipts half stays
            logger.warning("cash forecast accuracy: snapshot read failed: %s", e)
    rows = compute_accuracy(snapshots, src.receipts_by_week, src.week)
    first = min((s["snapshot_date"] for s in snapshots), default=None)
    return _envelope(rows, src, first_snapshot=first.isoformat() if first else None)


@router.get("/sources")
async def sources(request: Request, _user: dict = Depends(require_report_access(REPORT_KEY))):
    """When each source was last refreshed, and which failed."""
    src, _ = await _load(request)
    return _envelope(freshness(src), src)


class AdjustmentIn(BaseModel):
    """One Manual Adjustment line (module level: a nested model 500s /openapi.json)."""

    week_start: date
    direction: str = Field(pattern="^(in|out)$")
    amount: float = Field(ge=-1_000_000_000, le=1_000_000_000)
    description: str = Field(min_length=1, max_length=500)

    @field_validator("amount")
    @classmethod
    def _non_zero(cls, v: float) -> float:
        if round(v, 2) == 0:
            raise ValueError("amount must not be zero")
        return round(v, 2)

    @field_validator("description")
    @classmethod
    def _text(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("description is required")
        return v

    @field_validator("week_start")
    @classmethod
    def _saturday(cls, v: date) -> date:
        if v.weekday() != 5:
            raise ValueError("week_start must be the Saturday that starts a finance week")
        return v


def _who(user: dict) -> str:
    return (user.get("email") or user.get("sub") or "unknown").strip().lower()


def _hub(request: Request):
    hub = getattr(request.app.state, "pool", None)
    if hub is None:
        raise HTTPException(status_code=503, detail="Analytics hub unavailable")
    return hub


@router.post("/adjustments")
async def create_adjustment(
    body: AdjustmentIn,
    request: Request,
    user: dict = Depends(require_report_write(REPORT_KEY, frozenset())),
):
    """Add a Manual Adjustment line (Other Cash In / Out) to a week."""
    week = finance_week(cst_today())
    first = week.start - timedelta(weeks=ADJUSTABLE_BACK_WEEKS)
    last = week.start + timedelta(weeks=12)
    if not first <= body.week_start <= last:
        raise HTTPException(status_code=422, detail="Week is outside the forecast window")
    try:
        saved = await add_adjustment(_hub(request), body.week_start, body.direction,
                                     body.amount, body.description, _who(user))
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        logger.error("cash forecast: adjustment insert failed: %s", e)
        raise HTTPException(status_code=503, detail="Could not save the adjustment") from e
    _invalidate()
    return {"success": True, "data": saved}


@router.delete("/adjustments/{adjustment_id}")
async def remove_adjustment(
    adjustment_id: int,
    request: Request,
    user: dict = Depends(require_report_write(REPORT_KEY, frozenset())),
):
    """Remove a Manual Adjustment line (soft delete — who/when kept)."""
    try:
        removed = await delete_adjustment(_hub(request), adjustment_id, _who(user))
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        logger.error("cash forecast: adjustment delete failed: %s", e)
        raise HTTPException(status_code=503, detail="Could not remove the adjustment") from e
    if not removed:
        raise HTTPException(status_code=404, detail="Adjustment not found")
    _invalidate()
    return {"success": True, "data": {"id": adjustment_id}}
