"""Collections Settlement Forecast — Space-owned tables (analytics_hub).

* ``cash_forecast_adjustment`` — Finance's Manual Adjustments / Other Cash In
  and Out (request 2026-12-07): itemised lines (amount + description) per Sat–Fri
  week that sum into the cell. Soft-deleted (``deleted_at``) so who removed what
  stays answerable.
* ``cash_forecast_week_lock`` — the Monday historical snapshot: the week's
  Projected, Promise to Pay, Settlements and AP captured once and NEVER updated
  (``ON CONFLICT DO NOTHING``), so a past week keeps its baseline while its
  invoices get paid. ``row`` keeps the whole week as it stood when locked.

Each DDL runs in its own ``try`` in ``main.lifespan`` (a failed CREATE must
cost only this report's history, never the hub pool).
"""
from __future__ import annotations

import json
from datetime import date, datetime
from typing import Optional

ADJUSTMENT_DDL = """
CREATE TABLE IF NOT EXISTS cash_forecast_adjustment (
  id           BIGSERIAL     PRIMARY KEY,
  week_start   DATE          NOT NULL,
  direction    TEXT          NOT NULL CHECK (direction IN ('in', 'out')),
  amount       NUMERIC(18,2) NOT NULL CHECK (amount <> 0),
  description  TEXT          NOT NULL CHECK (length(description) BETWEEN 1 AND 500),
  created_by   TEXT          NOT NULL,
  created_at   TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
  deleted_at   TIMESTAMPTZ,
  deleted_by   TEXT
);
CREATE INDEX IF NOT EXISTS ix_cash_forecast_adjustment_week
  ON cash_forecast_adjustment (week_start) WHERE deleted_at IS NULL;
"""

LOCK_DDL = """
CREATE TABLE IF NOT EXISTS cash_forecast_week_lock (
  week_start      DATE          PRIMARY KEY,
  projected       NUMERIC(18,2) NOT NULL,
  promise_to_pay  NUMERIC(18,2) NOT NULL,
  settlements     NUMERIC(18,2) NOT NULL,
  ap              NUMERIC(18,2) NOT NULL,
  row_json        JSONB         NOT NULL,
  freshness       JSONB,
  locked_at       TIMESTAMPTZ   NOT NULL DEFAULT NOW()
)
"""

ADJUSTMENTS_READ_SQL = """
    SELECT id, week_start, direction, amount, description, created_by, created_at
      FROM cash_forecast_adjustment
     WHERE deleted_at IS NULL AND week_start BETWEEN $1 AND $2
     ORDER BY week_start, created_at, id
"""

ADJUSTMENT_INSERT_SQL = """
    INSERT INTO cash_forecast_adjustment (week_start, direction, amount, description, created_by)
    VALUES ($1, $2, $3, $4, $5)
    RETURNING id, created_at
"""

ADJUSTMENT_DELETE_SQL = """
    UPDATE cash_forecast_adjustment
       SET deleted_at = NOW(), deleted_by = $2
     WHERE id = $1 AND deleted_at IS NULL
    RETURNING id
"""

LOCKS_READ_SQL = """
    SELECT week_start, projected, promise_to_pay, settlements, ap, row_json, locked_at
      FROM cash_forecast_week_lock
     WHERE week_start BETWEEN $1 AND $2
"""

LOCK_INSERT_SQL = """
    INSERT INTO cash_forecast_week_lock
      (week_start, projected, promise_to_pay, settlements, ap, row_json, freshness)
    VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7::jsonb)
    ON CONFLICT (week_start) DO NOTHING
    RETURNING week_start
"""

HAS_LOCK_SQL = "SELECT 1 FROM cash_forecast_week_lock WHERE week_start = $1"


def _iso(v) -> Optional[str]:
    return v.isoformat() if isinstance(v, (date, datetime)) else v


async def read_adjustments(hub, first: date, last: date) -> list[dict]:
    rows = await hub.fetch(ADJUSTMENTS_READ_SQL, first, last)
    return [
        {"id": int(r["id"]), "week_start": r["week_start"].isoformat(), "direction": r["direction"],
         "amount": float(r["amount"]), "description": r["description"],
         "created_by": r["created_by"], "created_at": _iso(r["created_at"])}
        for r in rows
    ]


async def add_adjustment(hub, week_start: date, direction: str, amount: float,
                         description: str, who: str) -> dict:
    row = await hub.fetchrow(ADJUSTMENT_INSERT_SQL, week_start, direction, amount, description, who)
    return {"id": int(row["id"]), "created_at": _iso(row["created_at"])}


async def delete_adjustment(hub, adjustment_id: int, who: str) -> bool:
    return await hub.fetchval(ADJUSTMENT_DELETE_SQL, adjustment_id, who) is not None


async def read_locks(hub, first: date, last: date) -> dict[str, dict]:
    rows = await hub.fetch(LOCKS_READ_SQL, first, last)
    out = {}
    for r in rows:
        stored = r["row_json"]
        out[r["week_start"].isoformat()] = {
            "projected": float(r["projected"]), "promise_to_pay": float(r["promise_to_pay"]),
            "settlements": float(r["settlements"]), "ap": float(r["ap"]),
            "row": json.loads(stored) if isinstance(stored, str) else dict(stored),
            "locked_at": _iso(r["locked_at"]),
        }
    return out


async def has_lock(hub, week_start: date) -> bool:
    return await hub.fetchval(HAS_LOCK_SQL, week_start) is not None


async def insert_lock(hub, week_start: date, payload: dict, freshness: dict) -> bool:
    """True when THIS call created the lock (a second call is a no-op)."""
    created = await hub.fetchval(
        LOCK_INSERT_SQL, week_start, payload["projected"], payload["promise_to_pay"],
        payload["settlements"], payload["ap"], json.dumps(payload["row"], default=str),
        json.dumps(freshness, default=str),
    )
    return created is not None
