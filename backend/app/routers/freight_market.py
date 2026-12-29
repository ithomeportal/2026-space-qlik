"""Code-made report: Freight Market Intelligence (CEO request 2026-12-28).

The interactive twin of the Monday "Weekly Freight Market Intelligence" e-mail. The n8n
workflow stores one JSON snapshot per week in ``automations_db.freight_brief_snapshot``,
built from the SAME facts as the e-mail; this route only reads the newest one, so page and
e-mail cannot disagree. Company totals only: no customer, no lane, no vendor lane rate.

Spec: docs/SPEC-FREIGHT-MARKET.md. Payload written by /BOT/n8n-mcp freight-brief-snapshot-lib.js.
"""
from __future__ import annotations

import json
import logging
from datetime import date
from typing import Any

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Request

from app.clock import cst_today
from app.routers.deps import get_automations_pool, require_report_access

logger = logging.getLogger(__name__)

REPORT_KEY = "freight-market"
SCHEMA_VERSION = 1
STALE_AFTER_DAYS = 8  # weekly, Monday 10:00: a week plus one day of grace

router = APIRouter(tags=[REPORT_KEY], prefix=f"/custom/{REPORT_KEY}")
_ACCESS = Depends(require_report_access(REPORT_KEY))

SNAPSHOT_SQL = """
SELECT week_start, schema_version, payload, updated_at
  FROM public.freight_brief_snapshot
 ORDER BY week_start DESC
 LIMIT 1
"""

_UNAVAILABLE = "Freight market data unavailable"


async def _latest(pool: asyncpg.Pool) -> dict[str, Any]:
    try:
        row = await pool.fetchrow(SNAPSHOT_SQL)
    except Exception as exc:  # a dead source must read as an error, never as an empty report
        logger.error("freight-market snapshot query failed: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail=_UNAVAILABLE) from exc
    if row is None:
        raise HTTPException(status_code=503, detail="No weekly snapshot has been stored yet")
    if row["schema_version"] != SCHEMA_VERSION:
        logger.error("freight-market snapshot schema %s, expected %s", row["schema_version"], SCHEMA_VERSION)
        raise HTTPException(status_code=503, detail=_UNAVAILABLE)
    return dict(row)


def _shape(row: dict[str, Any], today: date) -> dict[str, Any]:
    raw = row["payload"]
    payload = json.loads(raw) if isinstance(raw, str) else raw
    return {
        **payload,
        "stored_at": row["updated_at"].isoformat(),
        "stale": (today - row["week_start"]).days > STALE_AFTER_DAYS,
    }


@router.get("/summary")
async def summary(request: Request, _user: dict = _ACCESS) -> dict[str, Any]:
    """The newest weekly snapshot, as the e-mail printed it."""
    row = await _latest(get_automations_pool(request))
    return {"success": True, "data": _shape(row, cst_today())}
