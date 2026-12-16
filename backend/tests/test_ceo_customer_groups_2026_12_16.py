"""Customer groups, owner decision 2026-12-16 + customer search by name or id.

PCA now INCLUDES Central Texas Corrugated (CTC), with both subtotals always shown;
HOME_DEPOT and GM (billed through Ryder, id RYDERMI) are groups too; several groups
compare in one call and CODE names the best and the worst, never the model.
"""

from __future__ import annotations

import datetime as dt
import json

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
from app.routers import ceo_executive_groups as router_mod
from app.routers.ceo_executive_groups import compare_groups, search_customers
from app.routers.deps import invalidate_report_access_cache
from tests.test_ceo_customer_groups import PROXY, _AppPool, _auth, _row

ROWS = {
    "PCA": [_row("PCA WACO", 149, "152303", "132305", "19998"), _row("PCA PHOENIX", 92, "96896", "77312", "19584"),
            _row("CENTRAL TEXAS CORRUGATED", 304, "450715", "351868", "98847"),
            _row(None, 545, "699914", "561485", "138429", total=True)],
    "HOME_DEPOT": [_row("HOME DEPOT", 592, "1794613", "1610143", "184470"),
                   _row(None, 592, "1794613", "1610143", "184470", total=True)],
    "GM": [_row("GM C/O CTSI", 182, "575705", "519894", "55811"),
           _row(None, 182, "575705", "519894", "55811", total=True)],
}
CUSTOMERS = [
    {"customer": "GM C/O CTSI", "customer_id": "RYDERMI", "last_ship": dt.date(2026, 12, 16)},
    {"customer": "HOME DEPOT", "customer_id": "HOMEDEGA", "last_ship": dt.date(2026, 12, 16)},
    {"customer": "CENTRAL TEXAS CORRUGATED", "customer_id": "CENTRATX", "last_ship": dt.date(2026, 12, 16)},
    {"customer": "PCA WACO", "customer_id": "PCAWACTX", "last_ship": dt.date(2026, 12, 15)},
    {"customer": "NEWELL BRANDS C/O RYDER", "customer_id": "NEWELLM2", "last_ship": dt.date(2025, 9, 3)},
]


class _Gold:
    def __init__(self):
        self.calls = []

    async def fetch(self, sql, *args):
        self.calls.append((sql, args))
        if "last_ship" in sql:
            return CUSTOMERS
        if "PCA %" in args:
            return ROWS["PCA"]
        return ROWS["HOME_DEPOT"] if ["HOME DEPOT"] in args else ROWS["GM"]


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, "PROXY_SHARED_SECRET", PROXY, raising=False)
    invalidate_report_access_cache()
    app = FastAPI()
    app.state.pool, app.state.savings_pool = _AppPool(), _Gold()
    app.include_router(router_mod.router, prefix="/api")
    yield TestClient(app)
    invalidate_report_access_cache()


def _groups(client, **params):
    resp = client.get("/api/custom/ceo-executive/customer-groups", params=params, headers=_auth(["CEO"]))
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


# ---------------------------------------------------------------- membership


def test_verified_members_2026_12_16():
    assert CUSTOMER_GROUPS["PCA"].extra_names == ("CENTRAL TEXAS CORRUGATED",)
    assert CUSTOMER_GROUPS["HOME_DEPOT"].extra_names == ("HOME DEPOT",)
    gm = CUSTOMER_GROUPS["GM"]
    assert gm.extra_names == ("GM C/O CTSI",) and gm.customer_ids == ("RYDERMI",)
    assert "Ryder" in gm.note


@pytest.mark.parametrize("value,key", [
    ("pca", "PCA"), ("Home Depot", "HOME_DEPOT"), ("home_depot", "HOME_DEPOT"), ("HD", "HOME_DEPOT"),
    ("general motors", "GM"), ("Ryder", "GM"), ("gm", "GM"),
])
def test_aliases(value, key):
    assert resolve_group(value) is CUSTOMER_GROUPS[key]


def test_a_group_without_a_prefix_never_matches_everything():
    params: list = []
    sql = group_predicate_sql("b", CUSTOMER_GROUPS["GM"], params)
    assert "LIKE" not in sql
    assert params == [["GM C/O CTSI"], ["RYDERMI"]]
    assert "customer_id" in sql and " OR " in sql
    with pytest.raises(ValueError):
        group_predicate_sql("b", CustomerGroup("X", "x"), [])


# ---------------------------------------------------------------- subtotals


def test_pca_always_shows_plants_ctc_and_the_combined_margin(client):
    data = _groups(client, group="PCA")
    (pca,) = data["groups"]
    plants, ctc = pca["subtotals"]
    assert (plants["segment"], plants["member_count"], plants["loads"], plants["profit"]) == ("PCA plants", 2, 241, 39582.0)
    assert (ctc["segment"], ctc["loads"], ctc["profit"]) == ("CTC (Central Texas Corrugated)", 304, 98847.0)
    assert pca["total"]["loads"] == 545 == plants["loads"] + ctc["loads"]
    assert pca["total"]["margin_pct"] == round(138429 / 699914 * 100, 2)
    assert {m["customer"]: m.get("segment", "") for m in pca["members"]}["CENTRAL TEXAS CORRUGATED"].startswith("CTC")
    assert "comparison" not in data


def test_ctc_subtotal_is_shown_even_with_no_loads(client, monkeypatch):
    monkeypatch.setitem(ROWS, "PCA", [ROWS["PCA"][0], _row(None, 149, "152303", "132305", "19998", total=True)])
    ctc = _groups(client, group="PCA")["groups"][0]["subtotals"][1]
    assert ctc["loads"] == 0 and ctc["member_count"] == 0 and ctc["margin_pct"] is None


def test_single_segment_groups_have_no_subtotals(client):
    (gm,) = _groups(client, group="GM")["groups"]
    assert "subtotals" not in gm and "Ryder" in gm["note"]


# ---------------------------------------------------------------- comparison


@pytest.mark.parametrize("param", [["PCA", "Home Depot", "GM"], "PCA,HOME_DEPOT,GM"])
def test_several_groups_compare_in_one_call_and_code_ranks_them(client, param):
    data = _groups(client, group=param)
    assert [g["group"] for g in data["groups"]] == ["PCA", "HOME_DEPOT", "GM"]
    best_worst = data["comparison"]
    assert best_worst["loads"]["best"] == {"groups": ["HOME_DEPOT"], "value": 592}
    assert best_worst["profit"]["best"]["groups"] == ["HOME_DEPOT"]
    assert best_worst["margin_pct"]["best"]["groups"] == ["PCA"]
    assert best_worst["margin_pct"]["worst"]["groups"] == ["GM"]
    assert best_worst["avg_profit_per_load"]["worst"]["groups"] == ["PCA"]
    assert all("members" not in g for g in data["groups"]), "a comparison must fit the 6000-char preview"
    assert list(data).index("comparison") < list(data).index("groups")
    assert data["groups"][0]["subtotals"][1]["loads"] == 304


def test_ties_and_missing_margins_are_stated_not_guessed():
    out = compare_groups([
        {"group": "A", "total": {"loads": 5, "revenue": 1.0, "profit": 2.0, "margin_pct": None, "avg_profit_per_load": 1.0}},
        {"group": "B", "total": {"loads": 5, "revenue": 3.0, "profit": 1.0, "margin_pct": 9.0, "avg_profit_per_load": 1.0}},
    ])
    assert out["loads"]["best"]["groups"] == ["A", "B"]
    assert out["margin_pct"] == {"not_compared": ["A"], "note": "needs at least two groups with a value"}


def test_duplicates_collapse_and_one_unknown_group_refuses_the_call(client):
    assert len(_groups(client, group=["PCA", "pca"])["groups"]) == 1
    resp = client.get("/api/custom/ceo-executive/customer-groups", params={"group": ["PCA", "ACME"]},
                      headers=_auth(["CEO"]))
    assert resp.status_code == 422
    assert "ACME" in resp.json()["detail"] and "HOME_DEPOT" in resp.json()["detail"]


def test_a_full_year_of_pca_plants_fits_the_tool_preview():
    from app.services.ai_chat_tools import TOOL_RESULT_MAX_CHARS

    rows = [_row(f"PCA CORRCHOICE PLANT {i:02d}", 1339, "1234567.89", "1034567.89", "200000.00") for i in range(30)]
    total = _row(None, 40170, "37037036.70", "31037036.70", "6000000.00", total=True)
    shaped = router_mod.shape_group(CUSTOMER_GROUPS["PCA"], [*rows, total])
    assert len(json.dumps(shaped, separators=(",", ":"))) < TOOL_RESULT_MAX_CHARS - 700


# ---------------------------------------------------------------- customer search


@pytest.mark.parametrize("query,first", [
    ("central texas corrugated", "CENTRAL TEXAS CORRUGATED"), ("Central Texas", "CENTRAL TEXAS CORRUGATED"),
    ("corrugated texas", "CENTRAL TEXAS CORRUGATED"), ("CTC", "CENTRAL TEXAS CORRUGATED"),
    ("general motors", "GM C/O CTSI"), ("rydermi", "GM C/O CTSI"), ("Home Depo", "HOME DEPOT"),
    ("central texas corugated", "CENTRAL TEXAS CORRUGATED"),
])
def test_search_by_name_id_initials_and_typos(query, first):
    assert search_customers(query, CUSTOMERS)[0]["customer"] == first


def test_ryder_finds_the_gm_account_and_says_why():
    found = {m["customer"]: m["matched_on"] for m in search_customers("Ryder", CUSTOMERS)}
    assert found == {"NEWELL BRANDS C/O RYDER": "name", "GM C/O CTSI": "customer_id"}


def test_search_without_a_match_is_empty():
    assert search_customers("zzzzqq", CUSTOMERS) == []


def test_search_endpoint_is_gated_like_the_report(client):
    url = "/api/custom/ceo-executive/customer-search"
    assert client.get(url, params={"q": "ryder"}, headers=_auth(["CORP"])).status_code == 403
    assert client.app.state.savings_pool.calls == []
    data = client.get(url, params={"q": "ryder"}, headers=_auth(["CEO"])).json()["data"]
    assert {"customer": "GM C/O CTSI", "customer_id": "RYDERMI", "last_ship": "2026-12-16",
            "matched_on": "customer_id"} in data["matches"]
    assert client.get(url, params={"q": ""}, headers=_auth(["CEO"])).status_code == 422
