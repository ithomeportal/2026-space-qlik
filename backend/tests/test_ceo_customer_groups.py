"""CEO Executive /customer-groups — PCA's plants rolled up by SQL (2026-12-01).

The CEO asked for loads + total margin "for all the different PCAs"; the assistant
could only filter one exact customer name. These pin the section that answers it:
the membership rule (prefix "PCA " + CTC — owner decision 2026-12-16, test file of that date), the SAME
scope as every CEO Executive panel, one population for members + total (§96), no
cap on members, and the report gate.
"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import settings
from app.customer_groups import (
    CUSTOMER_GROUPS,
    CustomerGroup,
    group_predicate_sql,
    resolve_group,
)
from app.routers import ceo_executive_groups as groups_router
from app.routers.deps import invalidate_report_access_cache
from app.services.ai_chat_tools import SECTION_ALLOWLIST

PROXY = "proxy-secret-for-groups"


def _auth(roles):
    ident = {"sub": "u-1", "email": "ceo@unilinktransportation.com", "name": "C", "roles": roles}
    return {"Authorization": "Bearer " + json.dumps(ident), "X-Proxy-Secret": PROXY}


class _AppPool:
    """App DB: report access lookups. `ceo-executive` is granted to role 'exec-viewers'."""

    async def fetch(self, sql, *args):
        if "role_report_access" in sql and args and args[0] == "/reports/ceo-executive":
            return [{"name": "exec-viewers"}]
        return []

    async def fetchrow(self, sql, *args):
        return None


class _GoldPool:
    def __init__(self, rows):
        self.rows = rows
        self.calls: list[tuple[str, tuple]] = []

    async def fetch(self, sql, *args):
        self.calls.append((sql, args))
        return self.rows


def _row(customer, loads, revenue, carrier_pay, profit, total=False):
    return {"is_total": 1 if total else 0, "customer": None if total else customer, "loads": loads,
            "revenue": Decimal(revenue), "carrier_pay": Decimal(carrier_pay), "profit": Decimal(profit)}


PCA_ROWS = [
    _row("PCA PHOENIX", 92, "120000.00", "100400.00", "19600.00"),
    _row("PCA WACO", 153, "180000.10", "157500.05", "22500.05"),
    _row("PCA ASHLAND OH", 20, "30000", "26000", "4000"),
    _row(None, 265, "330000.10", "283900.05", "46100.05", total=True),
]


@pytest.fixture
def app_with(monkeypatch):
    monkeypatch.setattr(settings, "PROXY_SHARED_SECRET", PROXY, raising=False)
    invalidate_report_access_cache()

    def build(rows):
        app = FastAPI()
        app.state.pool = _AppPool()
        app.state.savings_pool = _GoldPool(rows)
        app.include_router(groups_router.router, prefix="/api")
        return app, TestClient(app)

    yield build
    invalidate_report_access_cache()


# ---------------------------------------------------------------- membership rule


def test_pca_is_a_name_prefix_with_the_space_plus_ctc():
    pca = CUSTOMER_GROUPS["PCA"]
    assert pca.name_prefix == "PCA "
    assert pca.extra_names == ("CENTRAL TEXAS CORRUGATED",), "owner 2026-12-16: CTC (CENTRATX) IS part of PCA"
    assert "CENTRAL TEXAS" in pca.rule.upper()


def test_resolve_group_is_case_insensitive_and_rejects_unknown():
    assert resolve_group(" pca ") is CUSTOMER_GROUPS["PCA"]
    assert resolve_group("ctc") is None
    assert resolve_group(None) is None


def test_group_predicate_escapes_like_metacharacters_and_appends_params():
    params: list = ["x"]
    sql = group_predicate_sql("b", CustomerGroup("K", "k", "A_B% "), params)
    assert sql == "(UPPER(TRIM(b.customer_name)) LIKE $2)"
    assert params == ["x", "A\\_B\\% %"]


def test_group_predicate_adds_extra_names_as_an_exact_list():
    params: list = []
    sql = group_predicate_sql("b", CustomerGroup("K", "k", "PCA ", ("Central Texas Corrugated",)), params)
    assert "LIKE $1" in sql and "= ANY($2)" in sql and " OR " in sql
    assert params[1] == ["CENTRAL TEXAS CORRUGATED"]


# ---------------------------------------------------------------- endpoint


def test_ceo_gets_members_and_the_combined_total(app_with):
    _app, client = app_with(PCA_ROWS)
    resp = client.get("/api/custom/ceo-executive/customer-groups",
                      params={"group": "PCA", "range": "custom", "start_date": "2026-11-01",
                              "end_date": "2026-11-30"}, headers=_auth(["CEO"]))
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["window"] == {"start": "2026-11-01", "end": "2026-11-30",
                              "date_basis": "origin_actual_departure"}
    (pca,) = data["groups"]
    assert pca["group"] == "PCA" and pca["member_count"] == 3
    assert [m["customer"] for m in pca["members"]] == ["PCA WACO", "PCA PHOENIX", "PCA ASHLAND OH"]
    total = pca["total"]
    assert total["loads"] == 265
    assert total["profit"] == 46100.05
    assert total["revenue"] == 330000.10
    assert total["carrier_pay"] == 283900.05
    assert total["margin_pct"] == round(46100.05 / 330000.10 * 100, 2)
    assert total["avg_profit_per_load"] == round(46100.05 / 265, 2)
    # One population: the total is the sum of exactly the members shown.
    assert sum(m["loads"] for m in pca["members"]) == total["loads"]
    assert round(sum(m["profit"] for m in pca["members"]), 2) == total["profit"]


def test_sql_uses_the_ceo_executive_scope_and_one_grouping_sets_pass(app_with):
    app, client = app_with(PCA_ROWS)
    client.get("/api/custom/ceo-executive/customer-groups",
               params={"group": "PCA", "division": "CORP", "load_type": "spot"}, headers=_auth(["CEO"]))
    (sql, args), = app.state.savings_pool.calls
    flat = " ".join(sql.split())
    assert "GROUP BY GROUPING SETS ((TRIM(br4.customer_name)), ())" in flat
    assert "LIMIT" not in flat.upper(), "members must never be capped"
    for piece in ("br4.company_id = ANY(", "br4.status = ANY(", "NOT LIKE '%OILTEX%'",
                  "NOT LIKE '%UNILINK%'", "contract_type_descr", "UPPER(TRIM(br4.customer_name)) LIKE $"):
        assert piece in flat, piece
    assert "PCA %" in args
    assert "spot" in args
    assert "br4.origin_actual_departure >= $" in flat and "::date + 1)" in flat


def test_unknown_group_is_a_422_naming_the_available_ones(app_with):
    _app, client = app_with([])
    resp = client.get("/api/custom/ceo-executive/customer-groups", params={"group": "CTC"},
                      headers=_auth(["CEO"]))
    assert resp.status_code == 422
    assert "PCA" in resp.json()["detail"]


def test_no_member_shipped_returns_zeros_not_an_error(app_with):
    _app, client = app_with([_row(None, 0, "0", "0", "0", total=True)])
    resp = client.get("/api/custom/ceo-executive/customer-groups", params={"group": "PCA"},
                      headers=_auth(["CEO"]))
    pca = resp.json()["data"]["groups"][0]
    assert pca["member_count"] == 0 and pca["members"] == []
    assert pca["total"]["loads"] == 0 and pca["total"]["margin_pct"] is None


def test_omitting_group_returns_every_group(app_with):
    _app, client = app_with(PCA_ROWS)
    resp = client.get("/api/custom/ceo-executive/customer-groups", headers=_auth(["CEO"]))
    assert [g["group"] for g in resp.json()["data"]["groups"]] == sorted(CUSTOMER_GROUPS)


def test_report_gate_applies(app_with):
    app, client = app_with(PCA_ROWS)
    denied = client.get("/api/custom/ceo-executive/customer-groups", headers=_auth(["CORP"]))
    assert denied.status_code == 403
    assert app.state.savings_pool.calls == [], "no datalake read before the gate"
    granted = client.get("/api/custom/ceo-executive/customer-groups", headers=_auth(["exec-viewers"]))
    assert granted.status_code == 200


def test_the_assistant_can_read_the_section():
    assert "customer-groups" in SECTION_ALLOWLIST


def test_section_is_served_by_the_live_app():
    from app.main import app
    from app.services.ai_chat_tools import get_route_table

    spec = get_route_table(app)["/api/custom/ceo-executive/customer-groups"]
    assert {"group", "range", "start_date", "end_date", "division", "team", "load_type"} <= set(spec.params)
    assert "PCA" in spec.doc
