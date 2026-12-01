"""Ops Portal "Cust Credit" tab (PDF "space -- Ops Portal Updates" 2026-11-30 R1).

Offline: stub pools capture SQL + params. What is pinned here:
  * the PDF filters (is_active='Y', the six teams) with PADDED team ids — the
    literal list matches zero rows on the live table (team_id is 'TEAM3   ');
  * the scope narrowing per portal (user decision: follow the portal);
  * a DFW TM resolves to its customers on gold and FAILS CLOSED (never widens);
  * an unset CASHFLOW_DATABASE_URL is a 503, not an empty table.
"""

from __future__ import annotations

import asyncio
import types
from datetime import datetime
from decimal import Decimal

import pytest
from fastapi import HTTPException

import importlib

cc = importlib.import_module("app.routers.ops_portal_overview.customer_credit")
from app.routers.ops_portal_overview._scope import ALL_SCOPE, CORP_SCOPE, DFW_SCOPE

CORP5 = ["TEAM1", "TEAM2", "TEAM3", "TEAM4", "TEAM5"]


class _Pool:
    def __init__(self, rows=None, fail: bool = False) -> None:
        self.rows = rows or []
        self.fail = fail
        self.calls: list[tuple[str, tuple]] = []

    async def fetch(self, sql, *params):
        self.calls.append((sql, params))
        if self.fail:
            raise ConnectionError("boom")
        return self.rows


def _request(scope=None):
    state = types.SimpleNamespace()
    if scope is not None:
        state.opp_scope = scope
    return types.SimpleNamespace(app=types.SimpleNamespace(state=types.SimpleNamespace()), state=state)


def _run(monkeypatch, *, scope=None, team=None, customer=None, cash=None, gold=None):
    cash = cash if cash is not None else _Pool()
    gold = gold if gold is not None else _Pool()
    monkeypatch.setattr(cc, "get_cashflow_pool", lambda request: cash)
    monkeypatch.setattr(cc, "get_datalake_gold_pool", lambda request: gold)
    out = asyncio.run(cc.customer_credit_board(
        request=_request(scope), team=team, customer=customer, _user={},
    ))
    return out, cash, gold


# ---------------------------------------------------------------- scope ----

@pytest.mark.parametrize("scope,team,expected", [
    (CORP_SCOPE, None, CORP5),
    (CORP_SCOPE, "TEAM2", ["TEAM2"]),
    (CORP_SCOPE, "team3", ["TEAM3"]),
    (CORP_SCOPE, "TEAM-DFW", CORP5),       # foreign team widens, never empties
    (DFW_SCOPE, None, ["TEAM-DFW"]),
    (DFW_SCOPE, "TM1", ["TEAM-DFW"]),      # TM narrows by customer, not team
    (DFW_SCOPE, "TEAM1", ["TEAM-DFW"]),
    (ALL_SCOPE, None, CORP5 + ["TEAM-DFW"]),
    (ALL_SCOPE, "TEAM-DFW", ["TEAM-DFW"]),
])
def test_credit_teams_follow_the_portal_inside_the_pdf_list(scope, team, expected):
    assert cc.credit_teams(scope, team) == expected


def test_every_scope_stays_inside_the_pdf_team_list():
    for scope in (CORP_SCOPE, DFW_SCOPE, ALL_SCOPE):
        assert set(cc.credit_teams(scope, None)) <= set(cc.CUST_CREDIT_TEAMS)


# ------------------------------------------------------------------ SQL ----

def test_sql_carries_the_pdf_filters_with_padded_team_ids():
    sql, params = cc.build_credit_sql(["TEAM3"], None, None)
    assert "ci.is_active = 'Y'" in sql
    assert "ci.team_id = ANY($1)" in sql
    # McLeod stores 'TEAM3   ' (varchar(8)); the bare literal matched 0 rows.
    assert "TEAM3" in params[0] and "TEAM3   " in params[0]
    assert "OILTEX" in sql
    assert params[-1] == cc._ROW_CAP and f"LIMIT ${len(params)}" in sql


def test_sql_reads_the_three_pdf_columns():
    sql, _ = cc.build_credit_sql(CORP5, None, None)
    for col in ("customer_name", "available_credit", "balance_available_credit"):
        assert col in sql
    assert "FROM public.customer_info ci" in sql


def test_customer_filter_and_tm_ids_bind_as_arrays():
    sql, params = cc.build_credit_sql(["TEAM-DFW"], ["ABCD", "EFGH"], ["ACME", ""])
    assert "TRIM(ci.id) = ANY($2)" in sql
    assert "ci.customer_name = ANY($3)" in sql
    assert params[1] == ["ABCD", "EFGH"]
    assert params[2] == ["ACME"]           # blanks dropped = "All", never "none"


def test_empty_customer_filter_means_all():
    sql, params = cc.build_credit_sql(CORP5, None, [""])
    assert "customer_name = ANY" not in sql
    assert len(params) == 2


# ------------------------------------------------------------- endpoint ----

def test_rows_map_to_the_wire_with_totals_and_as_of(monkeypatch):
    rows = [
        {"customer_id": "A1", "customer_name": "ACME", "team_id": "TEAM2",
         "company_id": "TMS", "available_credit": Decimal("1000.50"),
         "balance_available_credit": Decimal("200"), "as_of": datetime(2026, 11, 30, 18, 1)},
        {"customer_id": "B2", "customer_name": "BETA", "team_id": "TEAM2",
         "company_id": "TMS3", "available_credit": None,
         "balance_available_credit": Decimal("-50.25"), "as_of": datetime(2026, 11, 30, 18, 1)},
    ]
    out, cash, gold = _run(monkeypatch, team="TEAM2", cash=_Pool(rows))
    assert out["success"] is True
    assert [d["customer_name"] for d in out["data"]] == ["ACME", "BETA"]
    assert out["data"][1]["available_credit"] == 0.0
    assert out["data"][1]["balance"] == -50.25
    assert out["meta"]["totals"] == {"available_credit": 1000.5, "balance": 149.75}
    assert out["meta"]["teams"] == ["TEAM2"]
    assert out["meta"]["as_of"] == "2026-11-30T18:01:00"
    assert gold.calls == []                # CORP never touches gold


def test_corp_scope_never_binds_dfw(monkeypatch):
    _, cash, _ = _run(monkeypatch)
    bound = {str(x).strip() for x in cash.calls[0][1][0]}
    assert bound == set(CORP5)


def test_dfw_tm_is_resolved_to_its_customers_on_gold(monkeypatch):
    gold = _Pool([{"customer_id": "MONDI"}, {"customer_id": "PCAX"}])
    out, cash, gold = _run(monkeypatch, scope=DFW_SCOPE, team="TM1", gold=gold)
    gold_sql, gold_params = gold.calls[0]
    assert "mcleod_gld_budget_report_v4" in gold_sql
    assert any("TM1" in (p if isinstance(p, list) else []) for p in gold_params)
    cash_sql, cash_params = cash.calls[0]
    assert "TRIM(ci.id) = ANY($2)" in cash_sql
    assert cash_params[1] == ["MONDI", "PCAX"]
    assert out["meta"]["sub_team"] == "TM1"


def test_dfw_tm_with_no_customers_shows_nothing_not_everything(monkeypatch):
    out, cash, _ = _run(monkeypatch, scope=DFW_SCOPE, team="TM3", gold=_Pool([]))
    assert cash.calls[0][1][1] == []       # = ANY('{}') → zero rows, never widened


def test_dfw_tm_lookup_failure_fails_closed(monkeypatch):
    with pytest.raises(HTTPException) as e:
        _run(monkeypatch, scope=DFW_SCOPE, team="TM2", gold=_Pool(fail=True))
    assert e.value.status_code == 503


def test_dfw_without_tm_skips_the_gold_lookup(monkeypatch):
    _, cash, gold = _run(monkeypatch, scope=DFW_SCOPE)
    assert gold.calls == []
    assert {str(x).strip() for x in cash.calls[0][1][0]} == {"TEAM-DFW"}


def test_cashflow_query_failure_is_a_503_not_an_empty_table(monkeypatch):
    with pytest.raises(HTTPException) as e:
        _run(monkeypatch, cash=_Pool(fail=True))
    assert e.value.status_code == 503


def test_unset_cashflow_pool_is_a_503():
    from app.routers.deps import get_cashflow_pool

    with pytest.raises(HTTPException) as e:
        get_cashflow_pool(_request())
    assert e.value.status_code == 503


def test_the_endpoint_takes_no_date_params():
    import inspect

    params = set(inspect.signature(cc.customer_credit_board).parameters)
    assert params == {"request", "team", "customer", "_user"}


def test_tm_lookup_ignores_voided_orders(monkeypatch):
    gold = _Pool([])
    _run(monkeypatch, scope=DFW_SCOPE, team="TM1", gold=gold)
    assert "br4.status <> 'V'" in gold.calls[0][0]


def test_truncation_is_flagged_not_silent(monkeypatch):
    row = {"customer_id": "A", "customer_name": "A", "team_id": "TEAM1", "company_id": "TMS",
           "available_credit": 1, "balance_available_credit": 1, "as_of": None}
    monkeypatch.setattr(cc, "_ROW_CAP", 2)
    out, _, _ = _run(monkeypatch, cash=_Pool([row, row]))
    assert out["meta"]["truncated"] is True
