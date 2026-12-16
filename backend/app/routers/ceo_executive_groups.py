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

2026-12-16: PCA includes CTC with both subtotals; several groups in one call return a
code-made `comparison` (best / worst per metric) INSTEAD of the member lists, so the
whole answer fits the assistant's 6000-char preview. `/customer-search` finds a customer
by any part of its name or McLeod id ("Ryder" -> GM C/O CTSI, id RYDERMI).
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterable
from datetime import date
from difflib import SequenceMatcher
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.customer_groups import (
    CUSTOMER_GROUPS,
    CustomerGroup,
    group_predicate_sql,
    resolve_group,
)
from app.routers.ceo_executive import CUSTOM_MIN, _resolve_range, _scope_where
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


_FIGURE_COLUMNS = ("loads", "revenue", "carrier_pay", "profit")


def _subtotal(segment: str, rows: list) -> dict[str, Any]:
    """Exact sum of one segment's member rows (same query as the total, §96)."""
    summed = {c: sum((r[c] or 0) for r in rows) for c in _FIGURE_COLUMNS}
    return {"segment": segment, "member_count": len(rows), **_figures(summed)}


def shape_group(group: CustomerGroup, rows: list) -> dict[str, Any]:
    """Split the GROUPING SETS rows into the group total, its subtotals and its members (by loads)."""
    total_row = next((r for r in rows if r["is_total"]), None)
    member_rows = [r for r in rows if not r["is_total"]]
    segments = [group.segment_of(r["customer"]) for r in member_rows]
    # 30 plants must fit the assistant's preview: no per-load average per member, and only the
    # members outside the main segment carry their segment's name.
    members = sorted(
        ({"customer": r["customer"], **({"segment": s} if s in group.segments[1:] else {}),
          **{k: v for k, v in _figures(r).items() if k != "avg_profit_per_load"}}
         for r, s in zip(member_rows, segments, strict=True)),
        key=lambda m: (-m["loads"], -m["profit"], m["customer"] or ""),
    )
    empty = _figures(dict.fromkeys(_FIGURE_COLUMNS, 0))
    shaped: dict[str, Any] = {
        "group": group.key,
        "label": group.label,
        "membership": group.rule,
        **({"note": group.note} if group.note else {}),
        "member_count": len(members),
        "total": _figures(total_row) if total_row is not None and members else empty,
    }
    if group.segments:
        shaped["subtotals"] = [
            _subtotal(name, [r for r, s in zip(member_rows, segments, strict=True) if s == name])
            for name in group.segments
        ]
    return {**shaped, "members": members}


# Higher is better for every one of these.
COMPARED_METRICS = ("loads", "revenue", "profit", "margin_pct", "avg_profit_per_load")


def compare_groups(groups: list[dict[str, Any]]) -> dict[str, Any]:
    """Best and worst group per metric, ties listed together. Done here so the model never ranks."""
    out: dict[str, Any] = {}
    for metric in COMPARED_METRICS:
        values = {g["group"]: g["total"][metric] for g in groups if g["total"][metric] is not None}
        missing = [g["group"] for g in groups if g["group"] not in values]
        entry: dict[str, Any] = {"not_compared": missing} if missing else {}
        if len(values) < 2:
            out[metric] = {**entry, "note": "needs at least two groups with a value"}
            continue
        for name, extreme in (("best", max(values.values())), ("worst", min(values.values()))):
            entry[name] = {"groups": [k for k, v in values.items() if v == extreme], "value": extreme}
        out[metric] = entry
    return out


def _select_groups(requested: list[str] | None) -> list[CustomerGroup]:
    """Groups for the `group` parameter (repeated and / or comma-separated); 422 on an unknown one."""
    names = [n.strip() for item in requested or [] for n in item.split(",") if n.strip()]
    if not names:
        return [CUSTOMER_GROUPS[k] for k in sorted(CUSTOMER_GROUPS)]
    found = {n: resolve_group(n) for n in names}
    unknown = [n[:40] for n, g in found.items() if g is None]
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"unknown group {', '.join(unknown)}; available: {', '.join(sorted(CUSTOMER_GROUPS))}. "
                   "For a single customer use section customers with its exact name (customer-search finds it).",
        )
    return list({g.key: g for g in found.values() if g is not None}.values())


@router.get("/customer-groups")
async def customer_groups(
    request: Request,
    group: list[str] | None = Query(None, description="Group keys, e.g. PCA; several compare; omit for every group"),
    range: str | None = Query("mtd"),
    start_date: date | None = Query(None),
    end_date: date | None = Query(None),
    division: str | None = Query(None),
    team: str | None = Query(None),
    load_type: str | None = Query(None),
    _user: dict = Depends(require_report_access("ceo-executive")),
):
    """Customer groups PCA (plants + CTC), HOME_DEPOT, GM (billed via Ryder): totals, subtotals and margin; several groups = comparison.

    One brand that ships as many McLeod customers, rolled up by the portal in one
    query. Same scope rules as the other CEO Executive sections. One group lists its
    members; several groups return best / worst per metric instead.
    """
    selected = _select_groups(group)
    s, e = _resolve_range(range, start_date, end_date)
    pool = get_datalake_gold_pool(request)
    queries = [_group_sql(g, team, division, load_type, s, e) for g in selected]
    fetched = await asyncio.gather(*[pool.fetch(sql, *params) for sql, params in queries])
    groups = [shape_group(g, rows) for g, rows in zip(selected, fetched, strict=True)]
    several = len(groups) > 1
    if several:
        groups = [{k: v for k, v in g.items() if k != "members"} for g in groups]

    return {
        "success": True,
        "data": {
            "window": {"start": s.isoformat(), "end": e.isoformat(), "date_basis": "origin_actual_departure"},
            "scope": {"division": division or "ALL (CORP + DFW)", "team": team or "ALL",
                      "load_type": load_type or "ALL"},
            **({"comparison": compare_groups(groups)} if several else {}),
            "groups": groups,
            "available_groups": sorted(CUSTOMER_GROUPS),
        },
    }


# ---------------------------------------------------------------------------
# /customer-search — find a customer by any part of its name or McLeod id
# ---------------------------------------------------------------------------

MAX_MATCHES = 15
_CLOSE_RATIO = 0.75


def _words(text: str) -> list[str]:
    return re.findall(r"[A-Z0-9]+", text.upper())


def _matched_on(query: str, name: str, customer_id: str) -> tuple[int, str] | None:
    """(rank, reason), lower rank = better; None when the customer does not match."""
    wanted, words = _words(query), _words(name)
    text, flat_name = " ".join(wanted), " ".join(words)
    if not wanted:
        return None
    if text in (flat_name, customer_id):
        return 0, "name" if text == flat_name else "customer_id"
    if all(any(w.startswith(q) for w in words) for q in wanted):
        return 1, "name"
    if len(text) >= 3 and text.replace(" ", "") in customer_id:
        return 2, "customer_id"
    # "CTC" = Central Texas Corrugated; "General Motors" = the GM in "GM C/O CTSI".
    if len(wanted) == 1 and len(text) >= 2 and text == "".join(w[0] for w in words):
        return 3, "initials"
    if len(wanted) > 1 and "".join(q[0] for q in wanted) in words:
        return 3, "initials"
    if SequenceMatcher(None, text, flat_name).ratio() >= _CLOSE_RATIO:
        return 4, "similar name"
    return None


def search_customers(query: str, customers: Iterable[Any]) -> list[dict[str, Any]]:
    """Customers matching ``query``, best match first, most recent shipper first within a rank."""
    found = []
    for row in customers:
        customer_id = (row["customer_id"] or "").upper()
        match = _matched_on(query, row["customer"] or "", customer_id)
        if match is not None:
            found.append((match[0], -row["last_ship"].toordinal(), {
                "customer": row["customer"], "customer_id": customer_id,
                "last_ship": row["last_ship"].isoformat(), "matched_on": match[1]}))
    return [f[2] for f in sorted(found, key=lambda f: (f[0], f[1], f[2]["customer"]))][:MAX_MATCHES]


@router.get("/customer-search")
async def customer_search(
    request: Request,
    q: str = Query(..., min_length=2, max_length=80),
    _user: dict = Depends(require_report_access("ceo-executive")),
):
    """Find a customer by part of its name or its McLeod customer id (any case): returns the exact names to filter by.

    Every CORP + DFW customer since 2024, the universe of the other sections.
    """
    params: list = []
    scope = _scope_where("br4", None, None, params)
    params.append(CUSTOM_MIN)
    rows = await get_datalake_gold_pool(request).fetch(
        f"""
        SELECT TRIM(br4.customer_name) AS customer, TRIM(br4.customer_id) AS customer_id,
               MAX(br4.origin_actual_departure)::date AS last_ship
        FROM public.mcleod_gld_budget_report_v4 br4
        WHERE {scope}
          AND br4.origin_actual_departure >= ${len(params)}
          AND TRIM(COALESCE(br4.customer_name, '')) <> ''
        GROUP BY 1, 2
        """,
        *params,
    )
    matches = search_customers(q, rows)
    return {"success": True, "data": {"query": q, "match_count": len(matches), "matches": matches}}
