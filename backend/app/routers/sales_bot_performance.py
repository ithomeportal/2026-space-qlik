"""Code-made report: Sales-Bot Performance (request 2026-12-01, "BOT Dashboard.pdf").

Outreach activity of the AI sales agent (/BOT/seamless-pipedrive) and what it
became in Pipedrive. READ-ONLY: it reads the agent's ``sales_agent`` database
through its own role ``spaceqlik_salesagent_ro`` (column-level SELECT, never a
message body, never the suppression list) and writes nothing anywhere.

ONE company-grain read per window feeds every card and table; filtering and
aggregation are pure Python (``services/sales_bot_core``), so no filter value a
user types ever reaches SQL, and the cards, the tables and the Companies tab can
never disagree about the population. Definitions: ``sales_bot_core`` docstring.
Spec: docs/SPEC-SALES-BOT-PERFORMANCE.md.

Sections: ``/summary`` (cards, industry, per exec, status) · ``/companies`` ·
``/action-needed`` (prospect e-mail addresses — denied to the AI assistant).
"""
from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.clock import cst_today
from app.routers.deps import get_sales_agent_pool, require_report_access
from app.services import sales_bot_core as core

logger = logging.getLogger(__name__)

REPORT_KEY = "sales-bot-performance"
CACHE_TTL_SECONDS = 120.0
MAX_CACHED = 24
SNAPSHOT_STALE_HOURS = 48

router = APIRouter(tags=[REPORT_KEY], prefix=f"/custom/{REPORT_KEY}")
_ACCESS = Depends(require_report_access(REPORT_KEY))

# Window bounds are CENTRAL days; the DB runs in GMT. `::date::timestamp AT TIME
# ZONE` is midnight in Chicago — a bare `::date AT TIME ZONE` starts 10 h early (§112).
COMPANIES_SQL = """
WITH sent AS (
    SELECT c.company_id, count(*)::int AS emails
      FROM messages m
      JOIN enrollments e ON e.id = m.enrollment_id
      JOIN contacts c ON c.id = e.contact_id
     WHERE m.status = 'SENT'
       AND ($1::date IS NULL OR m.sent_at >= $1::date::timestamp AT TIME ZONE 'America/Chicago')
       AND ($2::date IS NULL OR m.sent_at < ($2::date + 1)::timestamp AT TIME ZONE 'America/Chicago')
     GROUP BY c.company_id
), ct AS (
    SELECT company_id, count(*)::int AS n FROM contacts GROUP BY company_id
)
SELECT co.id, co.name, co.domain, co.industry, co.revenue_usd, co.employee_band, co.state,
       co.sourced_on, co.assigned_rep, co.pipedrive_deal_id,
       ds.status AS deal_status, ds.pipeline_name, ds.stage_name,
       COALESCE(s.emails, 0) AS emails, COALESCE(ct.n, 0) AS contacts
  FROM companies co
  LEFT JOIN sent s ON s.company_id = co.id
  LEFT JOIN ct ON ct.company_id = co.id
  LEFT JOIN deal_snapshots ds ON ds.company_id = co.id
 WHERE s.company_id IS NOT NULL
    OR (($1::date IS NULL OR co.sourced_on >= $1::date)
        AND ($2::date IS NULL OR co.sourced_on <= $2::date))
"""

# Every reply whose console work item (REPLY_RECEIVED) is still open. Whether the
# rep already moved the deal on is decided in core.action_needed.
ACTION_SQL = """
SELECT me.company_id, me.rep, me.received_at, me.recipient_domain, c.email,
       co.name, co.domain, co.industry, co.state, co.assigned_rep,
       co.pipedrive_deal_id AS deal_id,
       ds.status AS deal_status, ds.pipeline_name, ds.stage_name
  FROM mailbox_events me
  JOIN refusals r ON r.id = me.refusal_id
  LEFT JOIN contacts c ON c.id = me.contact_id
  LEFT JOIN companies co ON co.id = me.company_id
  LEFT JOIN deal_snapshots ds ON ds.company_id = me.company_id
 WHERE me.kind = 'REPLY' AND r.resolved_at IS NULL
"""

STATUS_SQL = """
SELECT (SELECT enabled FROM flags WHERE key = 'outreach_enabled') AS enabled,
       (SELECT updated_at FROM flags WHERE key = 'outreach_enabled') AS flag_updated_at,
       (SELECT max(synced_at) FROM deal_snapshots) AS snapshot_at,
       (SELECT max(sent_at) FROM messages WHERE status = 'SENT') AS last_sent_at
"""

RUNS_SQL = """
SELECT DISTINCT ON (stage) stage, status::text AS status, started_at, finished_at
  FROM agent_runs ORDER BY stage, started_at DESC
"""

OPTIONS_SQL = """
SELECT array_agg(DISTINCT industry ORDER BY industry) FILTER (WHERE industry IS NOT NULL) AS industries,
       array_agg(DISTINCT state ORDER BY state) FILTER (WHERE state IS NOT NULL AND state <> '') AS states
  FROM companies
"""

_cache: dict[Any, tuple[float, Any]] = {}


async def _cached(key: Any, load: Callable[[], Awaitable[Any]]) -> Any:
    now = time.monotonic()
    hit = _cache.get(key)
    if hit and now - hit[0] < CACHE_TTL_SECONDS:
        return hit[1]
    value = await load()
    if len(_cache) >= MAX_CACHED:
        _cache.pop(min(_cache, key=lambda k: _cache[k][0]))
    _cache[key] = (now, value)
    return value


async def _fetch(pool: asyncpg.Pool, what: str, sql: str, *args: Any) -> list[dict[str, Any]]:
    try:
        rows = await pool.fetch(sql, *args)
    except Exception as exc:  # a dead source must read as an error, never as zeros
        logger.error("sales-bot %s query failed: %s", what, type(exc).__name__)
        raise HTTPException(status_code=503, detail="Sales agent data unavailable") from exc
    return [dict(r) for r in rows]


def _window(range_: str, start: date | None, end: date | None) -> core.Window:
    try:
        return core.resolve_window(range_, start, end, cst_today())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _filters(search: str, division: str, rep: str, industry: str, state: str, in_pipedrive: str) -> core.Filters:
    return core.Filters(
        search=search.strip(), division=division, rep=rep,
        industry=industry.strip(), state=state.strip(), in_pipedrive=in_pipedrive,
    )


async def _company_rows(pool: asyncpg.Pool, w: core.Window) -> list[dict[str, Any]]:
    async def load() -> list[dict[str, Any]]:
        rows = await _fetch(pool, "companies", COMPANIES_SQL, w.start, w.end)
        return [
            {**r, "bucket": core.stage_bucket(r["pipedrive_deal_id"], r["deal_status"], r["pipeline_name"], r["stage_name"])}
            for r in rows
        ]

    return await _cached(("companies", w.start, w.end), load)


def _iso(v: Any) -> Any:
    return v.isoformat() if hasattr(v, "isoformat") else v


async def _status(pool: asyncpg.Pool) -> dict[str, Any]:
    async def load() -> dict[str, Any]:
        [s] = await _fetch(pool, "status", STATUS_SQL)
        runs = await _fetch(pool, "runs", RUNS_SQL)
        opts = await _fetch(pool, "options", OPTIONS_SQL)
        snap = s["snapshot_at"]
        stale = snap is None or (time.time() - snap.timestamp()) > SNAPSHOT_STALE_HOURS * 3600
        return {
            "bot_active": bool(s["enabled"]),
            "flag_updated_at": _iso(s["flag_updated_at"]),
            "snapshot_at": _iso(snap),
            "snapshot_stale": stale,
            "last_sent_at": _iso(s["last_sent_at"]),
            "runs": [{k: _iso(v) for k, v in r.items()} for r in runs],
            "options": {
                "reps": [{"key": k, "name": n, "division": d} for k, n, d in core.REPS],
                "divisions": list(core.DIVISIONS),
                "industries": list(opts[0]["industries"] or []) if opts else [],
                "states": list(opts[0]["states"] or []) if opts else [],
            },
        }

    return await _cached(("status",), load)


async def _status_soft(pool: asyncpg.Pool) -> dict[str, Any] | None:
    """The badge / as-of line must never take the data sections down with it."""
    try:
        return await _status(pool)
    except HTTPException:
        return None


def _window_out(w: core.Window) -> dict[str, Any]:
    return {"range": w.key, "start": _iso(w.start), "end": _iso(w.end)}


# Query params shared by every section. `rep`/`division`/`in_pipedrive` are closed
# sets; the free-text ones are only ever compared in Python, never sent to SQL.
# 🛑 ONE Query() object per PARAMETER NAME. FastAPI writes the first parameter's alias onto
#    the object, so two parameters sharing one read the same query-string key: `industry`
#    and `state` once shared one object — an Industry filter set State too (every count 0)
#    and the State filter was silently ignored (request 2026-12-03).
RANGE_Q = Query(core.DEFAULT_RANGE, pattern="^(today|week|month|all|custom)$")
START_Q = Query(None)
END_Q = Query(None)
SEARCH_Q = Query("", max_length=core.MAX_SEARCH)
DIVISION_Q = Query("", pattern="^(|CORP|DFW)$")
REP_Q = Query("", pattern="^(|" + "|".join(core.REP_KEYS) + ")$")
INDUSTRY_Q = Query("", max_length=100)
STATE_Q = Query("", max_length=100)
PIPEDRIVE_Q = Query("", pattern="^(|yes|no)$")


@router.get("/summary")
async def summary(
    request: Request,
    range: str = RANGE_Q,
    start: date | None = START_Q,
    end: date | None = END_Q,
    search: str = SEARCH_Q,
    division: str = DIVISION_Q,
    rep: str = REP_Q,
    industry: str = INDUSTRY_Q,
    state: str = STATE_Q,
    in_pipedrive: str = PIPEDRIVE_Q,
    _user: dict = _ACCESS,
) -> dict[str, Any]:
    """Cards (incl. Companies Sourced), progress by industry, performance by sales exec, and the bot's status."""
    pool = get_sales_agent_pool(request)
    w = _window(range, start, end)
    f = _filters(search, division, rep, industry, state, in_pipedrive)
    rows = await _company_rows(pool, w)
    contacted = [r for r in core.contacted_rows(rows) if core.matches(r, f)]
    sourced = [r for r in core.sourced_rows(rows, w) if core.matches(r, f)]
    return {
        "success": True,
        "data": {
            "window": _window_out(w),
            "cards": {"sourced": len(sourced), **core.summary(contacted)},
            "industry": core.by_industry(contacted),
            "by_exec": core.by_exec(contacted, f),
            "status": await _status_soft(pool),
        },
    }


@router.get("/companies")
async def companies(
    request: Request,
    range: str = RANGE_Q,
    start: date | None = START_Q,
    end: date | None = END_Q,
    search: str = SEARCH_Q,
    division: str = DIVISION_Q,
    rep: str = REP_Q,
    industry: str = INDUSTRY_Q,
    state: str = STATE_Q,
    in_pipedrive: str = PIPEDRIVE_Q,
    scope: str = Query("contacted", pattern="^(contacted|sourced)$"),
    _user: dict = _ACCESS,
) -> dict[str, Any]:
    """``contacted`` = the Companies Contacted card's rows; ``sourced`` = sourced in the window."""
    pool = get_sales_agent_pool(request)
    w = _window(range, start, end)
    f = _filters(search, division, rep, industry, state, in_pipedrive)
    rows = await _company_rows(pool, w)
    if scope == "contacted":
        picked = core.contacted_rows(rows)
    else:
        picked = core.sourced_rows(rows, w)
    out = [core.company_out(r) for r in picked if core.matches(r, f)]
    out.sort(key=lambda r: (r["salesperson"], str(r["company"] or "").lower()))
    return {"success": True, "data": out, "meta": {"total": len(out), "scope": scope, "window": _window_out(w)}}


@router.get("/action-needed")
async def action_needed(
    request: Request,
    search: str = SEARCH_Q,
    division: str = DIVISION_Q,
    rep: str = REP_Q,
    industry: str = INDUSTRY_Q,
    state: str = STATE_Q,
    _user: dict = _ACCESS,
) -> dict[str, Any]:
    """Replies still waiting on us — any date (an open item stays open), other filters apply."""
    pool = get_sales_agent_pool(request)
    events = await _cached(("action",), lambda: _fetch(pool, "action-needed", ACTION_SQL))
    f = _filters(search, division, rep, industry, state, "")
    rows = core.action_needed(events, f)
    return {"success": True, "data": rows, "meta": {"total": len(rows)}}
