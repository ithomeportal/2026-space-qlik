"""Ops Portal - Overview: the "Cust Credit" tab of the By Order container.

Request "space -- Ops Portal Updates" (PDF 2026-11-30) R1. Three columns from
McLeod's customer master, verbatim from the PDF:

    customer_name            -> "Customer"
    available_credit         -> "Available Credit"
    balance_available_credit -> "Balance"

filtered ``is_active = 'Y'`` and ``team_id IN (TEAM1..TEAM5, TEAM-DFW)``.

Source — NOT Aiven
------------------
``customer_info`` lives in ``cashflow_prod`` on the shared
``unilink-apps-postgres`` host (the McLeod cash-flow mirror UNLK-Financial
already reads). It is a different server from every other pool in this app, so
it has its own URL (``CASHFLOW_DATABASE_URL``) and its own read-only role
(``spaceqlik_cashflow_ro``, SELECT on ``customer_info`` only). The PDF calls it
"cash_prod"; there is no such database — measured 2026-11-30.

⚠ ``team_id`` is ``varchar(8)`` and stored PADDED (``'TEAM3   '``)
-----------------------------------------------------------------
The PDF's literal ``team_id IN ('TEAM1', …)`` matches **zero** rows. It goes
through ``pad_variants`` like every McLeod key in this package (§156).

Scope — follows the portal (user decision 2026-11-30)
-----------------------------------------------------
The PDF's six teams are the OUTER bound; each portal narrows within it:

  * CORP (and the CORP T1..T4 clones) -> TEAM1..TEAM5, or the pinned team;
  * DFW -> TEAM-DFW; ALL (Executive OPS) -> all six, or the picked team;
  * DFW TM1..TM5 (pill or a TM-locked clone): ``customer_info`` carries no TM
    column, so a TM is resolved to the customers that shipped under it on v4
    in the last 365 days (gold, ``customer_id``). That cross-DB step FAILS
    CLOSED (503) — a TM-locked portal must never widen to the whole division.

The DFW revenue-code marker (§134) is a LOAD rule; this is the customer master,
so a customer is filed under its master ``team_id`` here even when some of its
MX loads count as DFW on the load-level boards. Stated, not a bug.

⚠ MX duplicates are real: a customer billed from both McLeod companies has a
``TMS`` row and a ``TMS3`` row (the MX one carries $0 credit on every row,
measured 2026-11-30). Both are kept — the PDF filters on neither company nor
duplicates — and the wire carries ``company_id`` so the UI can tell them apart.

Freshness: McLeod republishes the credit figures every 6 h
(``credit_limit_report_dt`` 00/06/12/18 CST). Returned as ``meta.as_of`` so the
tab can say how old the numbers are (datalake-table-health).
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import List, Optional

from fastapi import Depends, HTTPException, Query, Request

from app.clock import cst_today
from app.datalake import pad_variants
from app.routers.deps import (
    get_cashflow_pool,
    get_datalake_gold_pool,
    require_report_access,
)

from ._constants import CORP_COMPANIES, router
from ._metrics import _safe_float
from ._scope import DivisionScope, division_member_sql, scope_of, sub_team_of
from ._sql import CustomerScope, _customer_any, _sub_team_param, _team_id_col

logger = logging.getLogger(__name__)

# The PDF's team list, verbatim — the outer bound under every scope.
CUST_CREDIT_TEAMS: tuple[str, ...] = (
    "TEAM1", "TEAM2", "TEAM3", "TEAM4", "TEAM5", "TEAM-DFW",
)

# How far back a DFW TM's customers are looked up on v4 (a TM has no column on
# the customer master). Rolling, so the tab never empties out on January 1st.
TM_CUSTOMER_LOOKBACK_DAYS = 365

# Hard cap — the filtered table is ~470 rows (2026-11-30).
_ROW_CAP = 2000


def credit_teams(scope: DivisionScope, team: Optional[str]) -> list[str]:
    """The ``team_id`` values this request may see — PDF list ∩ the portal.

    A ``team`` that is one of the scope's own ``team_id`` values (CORP / ALL
    pills, the CORP team clones) narrows to it. Anything else — a DFW TM, a
    stale value from another view — leaves the division whole here; a TM is
    narrowed by customer instead (``_tm_customer_ids``).
    """
    allowed = [t for t in scope.base_teams if t in CUST_CREDIT_TEAMS]
    picked = sub_team_of(scope, team) if scope.padded_sub_teams else None
    if picked and picked in allowed:
        return [picked]
    return allowed


async def _tm_customer_ids(request: Request, scope: DivisionScope, tm: str) -> list[str]:
    """McLeod customer codes that shipped under DFW sub-team ``tm`` on v4.

    ⚠ FAILS CLOSED: any error raises 503. Returning [] or None here would
    either blank the tab or widen a TM-locked portal to every DFW customer.
    """
    since = cst_today() - timedelta(days=TM_CUSTOMER_LOOKBACK_DAYS)
    params: list = [
        pad_variants(scope.base_teams, width=8),
        pad_variants(CORP_COMPANIES, width=4),
        _sub_team_param(scope, [tm]),
        since,
    ]
    sql = f"""
        SELECT DISTINCT TRIM(br4.customer_id) AS customer_id
        FROM public.mcleod_gld_budget_report_v4 br4
        WHERE {division_member_sql(scope, "br4", "$1")}
          AND br4.company_id = ANY($2)
          AND {_team_id_col("br4", scope)} = ANY($3)
          AND br4.origin_actual_departure >= $4
          AND br4.status <> 'V'
          AND br4.customer_id IS NOT NULL
    """
    try:
        pool = get_datalake_gold_pool(request)
        rows = await pool.fetch(sql, *params)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001 — logged, then fail closed
        logger.error("cust-credit TM lookup failed (%s): %s", tm, type(e).__name__)
        raise HTTPException(status_code=503, detail="Team customer lookup unavailable")
    return [r["customer_id"] for r in rows if r["customer_id"]]


def build_credit_sql(
    teams: list[str],
    customer_ids: Optional[list[str]],
    customers: CustomerScope,
) -> tuple[str, list]:
    """The one SELECT — PDF filters + scope + the page's Customer filter."""
    params: list = [pad_variants(teams, width=8)]
    parts = [
        "ci.is_active = 'Y'",
        "ci.team_id = ANY($1)",
        # Every board on this page excludes the OILTEX affiliate; the PDF did
        # not ask for it, but one TEAM5 row would be the page's only OILTEX.
        "UPPER(COALESCE(ci.customer_name,'')) NOT LIKE '%OILTEX%'",
    ]
    if customer_ids is not None:
        params.append(customer_ids)
        # `id` is varchar(8) and 18 active rows are padded (2026-11-30).
        parts.append(f"TRIM(ci.id) = ANY(${len(params)})")
    # Names are never padded here (0 of the active rows, 2026-11-30), so the
    # package's shared bare-column predicate applies unchanged.
    cust_pred = _customer_any("ci.customer_name", customers, params)
    if cust_pred:
        parts.append(cust_pred)
    params.append(_ROW_CAP)
    sql = f"""
        SELECT TRIM(ci.id)            AS customer_id,
               TRIM(ci.customer_name) AS customer_name,
               TRIM(ci.team_id)       AS team_id,
               TRIM(ci.company_id)    AS company_id,
               ci.available_credit,
               ci.balance_available_credit,
               MAX(ci.credit_limit_report_dt) OVER () AS as_of
        FROM public.customer_info ci
        WHERE {" AND ".join(parts)}
        ORDER BY ci.available_credit DESC NULLS LAST, ci.customer_name
        LIMIT ${len(params)}
    """
    return sql, params


@router.get("/customer-credit")
async def customer_credit_board(  # NOT `customer_credit`: the package
                                  # __init__ import would rebind the submodule
                                  # attribute to this function (see hold.py).
    request: Request,
    team: Optional[str] = Query(None),
    customer: Optional[List[str]] = Query(None),
    _user: dict = Depends(require_report_access("ops-portal-overview")),
):
    """Active customers' available credit and balance, scoped to the portal.

    No date params: the customer master is a point-in-time snapshot, so the
    page's date window does not apply (and is deliberately not accepted).
    """
    scope = scope_of(request)
    teams = credit_teams(scope, team)
    tm = None if scope.padded_sub_teams else sub_team_of(scope, team)
    customer_ids = await _tm_customer_ids(request, scope, tm) if tm else None

    pool = get_cashflow_pool(request)
    sql, params = build_credit_sql(teams, customer_ids, customer)
    try:
        rows = await pool.fetch(sql, *params)
    except Exception as e:  # noqa: BLE001 — logged, surfaced as 503
        logger.error("cust-credit query failed: %s", type(e).__name__)
        raise HTTPException(status_code=503, detail="Customer credit data unavailable")

    data = [
        {
            "customer_id": r["customer_id"],
            "customer_name": r["customer_name"],
            "team_id": r["team_id"],
            "company_id": r["company_id"],
            "available_credit": _safe_float(r["available_credit"]),
            "balance": _safe_float(r["balance_available_credit"]),
        }
        for r in rows
    ]
    as_of = rows[0]["as_of"] if rows else None
    return {
        "success": True,
        "data": data,
        "meta": {
            "total": len(data),
            # ~470 rows today vs a 2000 cap — flagged rather than silently cut.
            "truncated": len(data) >= _ROW_CAP,
            "totals": {
                "available_credit": round(sum(d["available_credit"] for d in data), 2),
                "balance": round(sum(d["balance"] for d in data), 2),
            },
            "teams": teams,
            "sub_team": tm,
            "as_of": as_of.isoformat() if as_of else None,
        },
    }
