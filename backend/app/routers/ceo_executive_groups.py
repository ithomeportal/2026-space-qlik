"""CEO Executive — /customer-groups: one brand's plants rolled up (2026-12-01).

The CEO asked the Teams analyst "how many loads have we moved for all the
different PCAs across the entire corporation, and what is the total margin
combined" and the assistant could not answer: every CEO Executive section
filters by ONE exact customer name, and the assistant may not add figures up
itself. This section states the combined number, computed by SQL in ONE pass
with the same scope rules as every other CEO Executive panel (`_scope_where`:
CORP + DFW team universe with the DFW-marker rule, company TMS/TMS3, status D/P,
OILTEX / UNILINK excluded, Contract/Spot filter), dated by origin_actual_departure.

Members and the group total come from the same GROUPING SETS query, so the
total is the sum of exactly the member rows shown (one population, §96) — and
it is never capped: every member is returned.

Profit here is operational gross profit (margin_amt), like the rest of Space.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.customer_groups import (
    CUSTOMER_GROUPS,
    CustomerGroup,
    group_predicate_sql,
    resolve_group,
)
from app.routers.ceo_executive import _resolve_range, _scope_where
from app.routers.deps import get_datalake_gold_pool, require_report_access

router = APIRouter(tags=["ceo-executive"], prefix="/custom/ceo-executive")


def _group_sql(group: CustomerGroup, team: str | None, division: str | None,
               load_type: str | None, start: date, end: date) -> tuple[str, list]:
    params: list = []
    scope = _scope_where("br4", team, None, params, division=division, load_type=load_type)
    member = group_predicate_sql("br4", group, params)
    params.extend([start, end])
    window = (
        f"br4.origin_actual_departure >= ${len(params) - 1}"
        f" AND br4.origin_actual_departure < (${len(params)}::date + 1)"
    )
    sql = f"""
        SELECT
          GROUPING(TRIM(br4.customer_name)) AS is_total,
          TRIM(br4.customer_name) AS customer,
          -- loads = rows with a charge (the CEO Executive / ops KPI convention, ceo_executive.py
          -- /customers): a $0 row adds no load but its carrier pay / margin still count.
          COUNT(*) FILTER (WHERE br4.total_charge IS NOT NULL AND br4.total_charge <> 0) AS loads,
          COALESCE(SUM(br4.total_charge), 0)::numeric      AS revenue,
          COALESCE(SUM(br4.total_carrier_pay), 0)::numeric AS carrier_pay,
          COALESCE(SUM(br4.margin_amt), 0)::numeric        AS profit
        FROM public.mcleod_gld_budget_report_v4 br4
        WHERE {scope} AND {member} AND {window}
        GROUP BY GROUPING SETS ((TRIM(br4.customer_name)), ())
    """
    return sql, params


def _figures(row: Any) -> dict[str, Any]:
    loads = int(row["loads"] or 0)
    revenue = float(row["revenue"] or 0)
    profit = float(row["profit"] or 0)
    return {
        "loads": loads,
        "revenue": round(revenue, 2),
        "carrier_pay": round(float(row["carrier_pay"] or 0), 2),
        "profit": round(profit, 2),
        "margin_pct": round(profit / revenue * 100.0, 2) if revenue > 0 else None,
        "avg_profit_per_load": round(profit / loads, 2) if loads > 0 else None,
    }


def shape_group(group: CustomerGroup, rows: list) -> dict[str, Any]:
    """Split the GROUPING SETS rows into the group total and its members (by loads)."""
    total_row = next((r for r in rows if r["is_total"]), None)
    members = sorted(
        ({"customer": r["customer"], **_figures(r)} for r in rows if not r["is_total"]),
        key=lambda m: (-m["loads"], -m["profit"], m["customer"] or ""),
    )
    empty = {"loads": 0, "revenue": 0.0, "carrier_pay": 0.0, "profit": 0.0,
             "margin_pct": None, "avg_profit_per_load": None}
    return {
        "group": group.key,
        "label": group.label,
        "membership": group.rule,
        "member_count": len(members),
        "total": _figures(total_row) if total_row is not None and members else empty,
        "members": members,
    }


@router.get("/customer-groups")
async def customer_groups(
    request: Request,
    group: str | None = Query(None, description="Group key, e.g. PCA; omit for every group"),
    range: str | None = Query("mtd"),
    start_date: date | None = Query(None),
    end_date: date | None = Query(None),
    division: str | None = Query(None),
    team: str | None = Query(None),
    load_type: str | None = Query(None),
    _user: dict = Depends(require_report_access("ceo-executive")),
):
    """Customer groups (e.g. PCA = every PCA plant): loads, revenue, carrier pay and operational gross profit per member plus the combined total.

    One brand that ships as many McLeod customers, rolled up by the portal in one
    query. Same scope rules as the other CEO Executive sections.
    """
    if group is None:
        selected = list(CUSTOMER_GROUPS.values())
    else:
        found = resolve_group(group)
        if found is None:
            raise HTTPException(
                status_code=422,
                detail=f"unknown group; available: {', '.join(sorted(CUSTOMER_GROUPS))}",
            )
        selected = [found]

    s, e = _resolve_range(range, start_date, end_date)
    pool = get_datalake_gold_pool(request)
    groups = []
    for g in selected:
        sql, params = _group_sql(g, team, division, load_type, s, e)
        groups.append(shape_group(g, await pool.fetch(sql, *params)))

    return {
        "success": True,
        "data": {
            "window": {"start": s.isoformat(), "end": e.isoformat(), "date_basis": "origin_actual_departure"},
            "scope": {"division": division or "ALL (CORP + DFW)", "team": team or "ALL",
                      "load_type": load_type or "ALL"},
            "groups": groups,
            "available_groups": sorted(CUSTOMER_GROUPS),
        },
    }
