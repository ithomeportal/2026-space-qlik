"""Pins "space -- Admin Aging Update.pdf" (2026-12-04).

R1  Category dropdown on "Delivered but not billed" + "Ready to bill but not
    billed" — stored in the HUB (``aging_order_category``), merged in Python,
    FAIL SOFT when the hub is unreachable.
R2  "Projected" on Avg Days Del → Bill.
R3  "Projected" on Avg Days BOL → Bill.

Projected = the headline's population PLUS unbilled loads whose clock started,
counted at (today CST − start). Measured live 2026-12-04 on November:
Del→Bill 2.23 → 2.56 d (101 pending > 3 d), BOL→Bill 1.12 → 1.22 d.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.routers import admin_cashflow as ac
from app.routers import admin_cashflow_category as cat

USER = {"sub": "t", "email": "Clerk@Unilinkportal.com", "roles": ["admin"]}
TS = datetime(2026, 11, 2, 9, 30)  # noqa: DTZ001 — gold timestamps are naive CST


# ---------------------------------------------------------------------------
# Stubs
# ---------------------------------------------------------------------------


class _AnyRow(dict):
    """fetchrow result where every column the SQL names exists (0 / None)."""

    def __missing__(self, key):
        return None


class _GoldPool:
    def __init__(self, rows=None, row=None):
        self.sql: list[str] = []
        self.params: list[tuple] = []
        self._rows = rows or []
        self._row = row or _AnyRow()

    async def fetch(self, sql, *params):
        self.sql.append(sql)
        self.params.append(params)
        return self._rows

    async def fetchrow(self, sql, *params):
        self.sql.append(sql)
        self.params.append(params)
        return self._row


class _HubPool:
    def __init__(self, rows=None, fail=False):
        self.calls: list[tuple] = []
        self._rows = rows or []
        self._fail = fail

    async def fetch(self, sql, *params):
        self.calls.append(("fetch", sql, params))
        if self._fail:
            raise ConnectionError("hub down")
        return self._rows

    async def fetchrow(self, sql, *params):
        self.calls.append(("fetchrow", sql, params))
        return {"updated_at": datetime(2026, 12, 4, 18, 0, tzinfo=timezone.utc)}

    async def execute(self, sql, *params):
        self.calls.append(("execute", sql, params))
        return "OK"


def _req(gold, hub=None):
    class _R:
        class app:
            class state:
                pass

    _R.app.state.savings_pool = gold
    _R.app.state.pool = hub
    return _R


def _common(**kw):
    return dict(
        range="mtd", start_date=None, end_date=None, teams=None, companies=None,
        customer=None, customers=None, customer_mode="include", contract_type=None,
        **kw,
    )


DELIVERED_ROW = {
    "id": "0352397 ", "ship_date": TS, "dest_actual_arrival": TS,
    "customer_name": "ACME", "carrier_name": "X", "blnum": None,
    "team_id": "TEAM1 ", "company_id": "TMS ", "total_charge": 1200,
    "days_since_delivery": 9, "total_count": 2, "total_revenue": 2000,
}
DELIVERED_ROW_2 = {**DELIVERED_ROW, "id": "0352398", "total_charge": 800}
READY_ROW = {
    "id": "0351107", "ship_date": TS, "bol_recv_date": TS, "status": "D",
    "customer_name": "BETA", "carrier_name": None, "blnum": None,
    "team_id": "TEAM1 ", "company_id": "TMS ", "total_charge": 800,
    "days_since_bol_recv": 4, "total_count": 1, "total_revenue": 800,
}
HUB_ROW = {
    "company_id": "TMS", "order_id": "0352397", "category": "POD_NOT_SUBMITTED",
    "updated_by": "clerk@unilinkportal.com",
    "updated_at": datetime(2026, 12, 4, 18, 0, tzinfo=timezone.utc),
}


# ---------------------------------------------------------------------------
# R2 / R3 — Projected averages
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_kpis_carries_both_projected_averages(monkeypatch) -> None:
    monkeypatch.setattr(ac, "cst_today", lambda: date(2026, 12, 4))
    row = _AnyRow(
        avg_days_del_bill=0.8, avg_days_bol_bill=0.5,
        avg_days_del_bill_projected=1.9, del_pending_count=91, del_pending_over3=12,
        avg_days_bol_bill_projected=None, bol_pending_count=0, bol_pending_over3=0,
    )
    gold = _GoldPool(row=row)
    out = await ac.kpis(_req(gold), _user=USER, **_common())
    d = out["data"]
    assert d["avg_days_del_bill"] == 0.8  # headline untouched
    assert d["avg_days_del_bill_projected"] == 1.9
    assert d["del_pending_count"] == 91 and d["del_pending_over3"] == 12
    assert d["avg_days_bol_bill_projected"] is None  # nothing in scope ≠ 0 days
    assert d["bol_pending_count"] == 0
    # The pending clock is TODAY in CST, bound as a parameter (never now()).
    assert date(2026, 12, 4) in gold.params[0]


def test_projected_sql_is_the_headline_population_plus_pending() -> None:
    sql = ac._PROJECTED_SQL.format(
        start="dest_actual_departure", today="$9", scope=ac._DEL_SCOPE, name="del"
    )
    # Billed arm = the headline's own day count.
    assert "THEN bill_date::date - dest_actual_departure::date" in sql
    # Pending arm = days elapsed so far, never negative.
    assert "GREATEST($9::date - dest_actual_departure::date, 0)" in sql
    # Same scope as the headline Avg Del → Bill (status D/P + arrival + departure).
    assert "status IN ('D','P')" in sql
    assert "dest_actual_arrival > '2000-01-01'::date" in sql
    assert "dest_actual_departure > '2000-01-01'::date" in sql
    # Pending = the sentinel the unbilled tables use; the projected AVG takes
    # billed OR unbilled (a NULL bill_date is neither and stays out).
    assert "bill_date < '2000-01-01'::date" in sql
    assert "(bill_date > '2000-01-01'::date OR bill_date < '2000-01-01'::date)" in sql
    assert f"> {ac.PENDING_OVER_DAYS})" in sql and ac.PENDING_OVER_DAYS == 3


def test_bol_projected_has_no_status_filter_like_its_headline() -> None:
    sql = ac._PROJECTED_SQL.format(start="bol_recv_date", today="$9", scope="TRUE", name="bol")
    assert "status IN" not in sql
    assert "bol_recv_date > '2000-01-01'::date" in sql
    assert "AS avg_days_bol_bill_projected" in sql


# ---------------------------------------------------------------------------
# R1 — Category
# ---------------------------------------------------------------------------


def test_the_ten_options_in_the_pdf_order() -> None:
    labels = [label for _, label, _ in cat.CATEGORY_OPTIONS]
    assert labels == [
        "POD NOT SUBMITTED",
        "CARRIER UNRESPONSIVE",
        "CUSTOMER REVIEW PENDING",
        "SPOT RATE NOT SUBMITTED",
        "MILES TBD",
        "MISSING ON BTF REPORT",
        "OPS ACTION NEEDED",
        "NOT ON INVOICED REPORT (GM)",
        "CUSTOMER CODE CONFIRMATION NEEDED",
        "ADDITIONAL CHARGES APPROVAL NEEDED",
    ]
    hints = {c: h for c, _, h in cat.CATEGORY_OPTIONS if h}
    assert hints == {
        "OPS_ACTION_NEEDED": (
            "Applicable when Operations needs to complete or close an item in another portal"
        )
    }


@pytest.mark.asyncio
async def test_delivered_rows_get_their_category_by_trimmed_key() -> None:
    gold = _GoldPool([DELIVERED_ROW, DELIVERED_ROW_2])
    hub = _HubPool([HUB_ROW])
    out = await ac.delivered_not_billed(
        _req(gold, hub), sort="delivered_asc", page=1, limit=25,
        order_q=None, customer_q=None, _user=USER, **_common(),
    )
    first, second = out["data"]
    assert first["category"] == "POD_NOT_SUBMITTED"
    assert first["category_by"] == "clerk@unilinkportal.com"
    assert first["category_at"].startswith("2026-12-04")
    assert second["category"] is None and second["category_by"] is None
    assert out["meta"]["categories_available"] is True
    assert out["meta"]["category_options"][0]["code"] == "POD_NOT_SUBMITTED"
    # ONE hub round-trip, keyed on TRIMMED (company, order).
    (_, _, params), = hub.calls
    assert params == (["TMS", "TMS"], ["0352397", "0352398"])


@pytest.mark.asyncio
async def test_ready_rows_share_the_same_category_store() -> None:
    gold = _GoldPool([READY_ROW])
    hub = _HubPool([{**HUB_ROW, "order_id": "0351107", "category": "MILES_TBD"}])
    out = await ac.ready_not_billed(
        _req(gold, hub), sort="ship_asc", page=1, limit=25,
        order_q=None, customer_q=None, _user=USER, **_common(),
    )
    assert out["data"][0]["category"] == "MILES_TBD"


@pytest.mark.asyncio
async def test_hub_outage_keeps_the_board_and_says_so() -> None:
    gold = _GoldPool([DELIVERED_ROW])
    out = await ac.delivered_not_billed(
        _req(gold, _HubPool(fail=True)), sort="delivered_asc", page=1, limit=25,
        order_q=None, customer_q=None, _user=USER, **_common(),
    )
    assert out["data"][0]["category"] is None
    assert out["data"][0]["total_charge"] == 1200
    assert out["meta"]["categories_available"] is False


@pytest.mark.asyncio
async def test_empty_page_does_not_query_the_hub() -> None:
    hub = _HubPool([HUB_ROW])
    out = await ac.delivered_not_billed(
        _req(_GoldPool([]), hub), sort="delivered_asc", page=1, limit=25,
        order_q=None, customer_q=None, _user=USER, **_common(),
    )
    assert hub.calls == []
    assert out["meta"]["categories_available"] is True  # {} = "none set", not "unknown"


@pytest.mark.asyncio
async def test_csv_exports_carry_the_category_label_last() -> None:
    gold = _GoldPool([DELIVERED_ROW])
    resp = await ac.delivered_not_billed_csv(
        _req(gold, _HubPool([HUB_ROW])), sort="delivered_asc",
        order_q=None, customer_q=None, _user=USER, **_common(),
    )
    header, first = resp.body.decode().splitlines()[:2]
    assert header.endswith("Revenue (USD),Category")
    assert first.endswith(",POD NOT SUBMITTED")

    gold = _GoldPool([READY_ROW])
    resp = await ac.ready_not_billed_csv(
        _req(gold, _HubPool(fail=True)), sort="ship_asc",
        order_q=None, customer_q=None, _user=USER, **_common(),
    )
    header, first = resp.body.decode().splitlines()[:2]
    assert header.endswith("Revenue (USD),Category")
    assert first.endswith(",")  # hub down ⇒ blank, never an error


def test_retired_code_still_prints_as_itself() -> None:
    assert cat.category_label("OLD_CODE") == "OLD_CODE"
    assert cat.category_label(None) == ""


# --- write model -----------------------------------------------------------


def test_update_model_validates_keys_and_category() -> None:
    ok = cat.CategoryUpdate(company_id=" TMS ", order_id="0352397 ", category="MILES_TBD")
    assert (ok.company_id, ok.order_id) == ("TMS", "0352397")
    assert cat.CategoryUpdate(company_id="TMS", order_id="1", category="").category is None
    assert cat.CategoryUpdate(company_id="TMS", order_id="1").category is None
    with pytest.raises(ValidationError):
        cat.CategoryUpdate(company_id="TMS", order_id="1", category="MILES TBD")  # label ≠ code
    with pytest.raises(ValidationError):
        cat.CategoryUpdate(company_id="TMS", order_id="1'; DROP", category=None)


def test_model_is_module_level() -> None:
    # A Pydantic model built inside a factory 500s /openapi.json.
    assert cat.CategoryUpdate.__qualname__ == "CategoryUpdate"


# --- PUT through TestClient (deps overridden) -------------------------------


def _client(hub: _HubPool, user=USER) -> TestClient:
    app = FastAPI()
    app.include_router(cat.router, prefix="/api")
    app.state.pool = hub
    # The write gate's inner dependency is the one require_user feeds.
    from app.routers import deps

    app.dependency_overrides[deps.require_user] = lambda: user
    return TestClient(app)


def test_put_upserts_with_the_lowercased_editor() -> None:
    hub = _HubPool()
    r = _client(hub).put(
        "/api/custom/admin-cashflow/category",
        json={"company_id": "TMS", "order_id": "0352397", "category": "OPS_ACTION_NEEDED"},
    )
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["category"] == "OPS_ACTION_NEEDED"
    assert body["category_by"] == "clerk@unilinkportal.com"
    kind, sql, params = hub.calls[-1]
    assert kind == "fetchrow" and "ON CONFLICT (company_id, order_id)" in sql
    assert params == ("TMS", "0352397", "OPS_ACTION_NEEDED", "clerk@unilinkportal.com")


def test_put_null_clears_the_row() -> None:
    hub = _HubPool()
    r = _client(hub).put(
        "/api/custom/admin-cashflow/category",
        json={"company_id": "TMS", "order_id": "0352397", "category": None},
    )
    assert r.status_code == 200
    kind, sql, params = hub.calls[-1]
    assert kind == "execute" and sql.startswith("DELETE FROM aging_order_category")
    assert params == ("TMS", "0352397")


def test_put_rejects_an_unknown_category() -> None:
    hub = _HubPool()
    r = _client(hub).put(
        "/api/custom/admin-cashflow/category",
        json={"company_id": "TMS", "order_id": "0352397", "category": "WHATEVER"},
    )
    assert r.status_code == 422
    assert hub.calls == []


def test_put_is_refused_without_report_access(monkeypatch) -> None:
    from app.routers import deps

    async def _no_roles(pool, key):
        return frozenset({"finance"})

    monkeypatch.setattr(deps, "get_allowed_roles_for_report", _no_roles)
    hub = _HubPool()
    r = _client(hub, user={"sub": "x", "email": "x@unilinkportal.com", "roles": ["Sales"]}).put(
        "/api/custom/admin-cashflow/category",
        json={"company_id": "TMS", "order_id": "0352397", "category": "MILES_TBD"},
    )
    assert r.status_code == 403
    assert hub.calls == []


# ---------------------------------------------------------------------------
# Frontend guards (no JS test runner — read the TSX)
# ---------------------------------------------------------------------------

from pathlib import Path

_FE = Path(__file__).resolve().parents[2] / "frontend" / "app" / "reports" / "admin-cashflow"


@pytest.mark.parametrize("card", ["DeliveredNotBilledCard.tsx", "ReadyNotBilledCard.tsx"])
def test_category_column_sits_right_after_revenue(card: str) -> None:
    src = (_FE / card).read_text()
    rev = src.index('label="$ Revenue"')
    cat_th = src.index(">Category</th>")
    assert rev < cat_th and src[rev:cat_th].count("<SortableTh") == 0
    assert "colSpan={8}" not in src and src.count("colSpan={9}") == 2
    # Inline card AND Expand pop-up both feed the meta through.
    assert src.count("categoriesAvailable={data?.meta?.categories_available ?? false}") == 2


def test_both_avg_days_cards_show_projected() -> None:
    src = (_FE / "KpiStrip.tsx").read_text()
    assert 'projectedFrom(kpis, "del")' in src
    assert 'projectedFrom(kpis, "bol")' in src
