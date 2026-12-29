"""Sales-Bot Performance (request 2026-12-01, "BOT Dashboard.pdf").

Offline. Pinned here:
  * the stage bucket on the LIVE spellings ('On HOLD', 'New LEAD', the
    'Deactivated' pipeline) — a literal match would put 1,215 deals in Other;
  * the PDF's formulas (Apparel New Lead 2 ÷ (90 − 5) = 2.4%), reply / DM rate;
  * Central windows, inclusive ends, and the §112 midnight bound in the SQL;
  * the filter bar is Python-only (never reaches SQL), and every card equals
    the row count of the list it describes;
  * Action needed = open REPLY items whose deal the rep has NOT moved on;
  * an unset / failing source is a 503, never zeros; every route is gated.
"""
from __future__ import annotations

import asyncio
import inspect
import re
import types
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.routers import deps
from app.routers import sales_bot_performance as sbp
from app.services import sales_bot_core as core

ROOT = Path(__file__).resolve().parents[2]


def _co(i, rep="iris", industry="Automotive", emails=1, deal=1, status="open",
        pipeline="AUTOBOT", stage="On HOLD", state="Texas", sourced=date(2026, 11, 24), name=None):
    return {
        "id": i, "name": name or f"Co {i}", "domain": f"co{i}.com", "industry": industry,
        "revenue_usd": 1, "employee_band": "201 - 500 employees", "state": state,
        "sourced_on": sourced, "assigned_rep": rep, "pipedrive_deal_id": deal,
        "deal_status": status if deal else None, "pipeline_name": pipeline if deal else None,
        "stage_name": stage if deal else None, "emails": emails, "contacts": 3,
    }


def _bucketed(rows):
    return [{**r, "bucket": core.stage_bucket(r["pipedrive_deal_id"], r["deal_status"], r["pipeline_name"], r["stage_name"])}
            for r in rows]


# ------------------------------------------------------------------ stages
@pytest.mark.parametrize(
    ("deal", "status", "pipeline", "stage", "want"),
    [
        (1, "open", "AUTOBOT", "On HOLD", "onhold"),
        (1, "open", "AUTOBOT", "New LEAD", "newlead"),
        (1, "open", "DEALS", "Reached DM", "reacheddm"),
        (1, "open", "AUTOBOT", "Received lanes to quote", "receivedlanestoquote"),
        (1, "open", "AUTOBOT", "Rate accepted in Business", "rateacceptedinbusiness"),
        (1, "open", "Deactivated", "Deactivated", "other"),
        (1, "open", "AUTOBOT", "Some new column", "other"),
        (1, "deleted", None, None, "other"),
        (1, "won", "DEALS", "Quoted", "won"),
        (1, "lost", "AUTOBOT", "On HOLD", "lost"),
        (None, None, None, None, "other"),
        (1, None, None, None, "other"),
    ],
)
def test_stage_bucket(deal, status, pipeline, stage, want):
    assert core.stage_bucket(deal, status, pipeline, stage) == want


# ------------------------------------------------------------------ window
TODAY = date(2026, 12, 3)  # a Thursday


def test_windows_are_central_days_inclusive():
    assert core.resolve_window("today", None, None, TODAY) == core.Window("today", TODAY, TODAY)
    assert core.resolve_window("week", None, None, TODAY) == core.Window("week", date(2026, 11, 30), TODAY)
    assert core.resolve_window("month", None, None, TODAY) == core.Window("month", date(2026, 12, 1), TODAY)
    assert core.resolve_window("all", None, None, TODAY) == core.Window("all", None, None)
    w = core.resolve_window("custom", date(2026, 11, 1), date(2026, 11, 30), TODAY)
    assert core.in_window(date(2026, 11, 30), w) and not core.in_window(date(2026, 12, 1), w)
    with pytest.raises(ValueError):
        core.resolve_window("custom", date(2026, 12, 2), date(2026, 12, 1), TODAY)


def test_sql_window_bounds_are_chicago_midnight():
    """§112: `$1::date AT TIME ZONE` starts 10 h early; it must go through ::timestamp."""
    assert not re.search(r"::date\s+AT TIME ZONE", sbp.COMPANIES_SQL)
    assert "$1::date::timestamp AT TIME ZONE 'America/Chicago'" in sbp.COMPANIES_SQL
    assert "($2::date + 1)::timestamp AT TIME ZONE 'America/Chicago'" in sbp.COMPANIES_SQL


def test_no_message_body_or_suppression_is_read():
    sql = f"{sbp.COMPANIES_SQL} {sbp.ACTION_SQL} {sbp.STATUS_SQL} {sbp.RUNS_SQL} {sbp.OPTIONS_SQL}".lower()
    for banned in ("body", "subject", "suppression", "first_name", "phones"):
        assert banned not in sql


# ------------------------------------------------------------------ PDF formulas
def test_pdf_stage_pct_example_apparel_new_lead():
    rows = [_co(i, industry="Apparel & Fashion", stage="On HOLD") for i in range(83)]
    rows += [_co(100 + i, industry="Apparel & Fashion", stage="New LEAD") for i in range(2)]
    rows += [_co(200 + i, industry="Apparel & Fashion", deal=None) for i in range(5)]
    ind = core.by_industry(_bucketed(rows))
    apparel = ind["rows"][0]
    assert apparel["industry"] == "Apparel & Fashion"
    assert (apparel["contacted"], apparel["other"]) == (90, 5)
    assert apparel["stages"]["newlead"] == 2
    assert apparel["stage_pct"]["newlead"] == 2.4  # 2 ÷ (90 − 5)


def test_cards_reply_and_dm_rates():
    rows = _bucketed([
        _co(1, stage="On HOLD", emails=4),
        _co(2, stage="New LEAD", emails=3),
        _co(3, stage="Reached DM"),
        _co(4, status="won"),
        _co(5, pipeline="Deactivated", stage="Deactivated"),
        _co(6, deal=None),
    ])
    s = core.summary(core.contacted_rows(rows))
    assert s["contacted"] == 6 and s["emails"] == 11
    assert s["active"] == 4  # deactivated + no deal = Other
    assert s["engaged"] == 3  # New Lead, Reached DM, Won
    assert s["reply_rate"] == 75.0  # 3 ÷ 4
    assert s["dm"] == 2 and s["dm_rate"] == 50.0  # Reached DM + Won ÷ 4


def test_zero_active_is_no_rate_not_zero_division():
    s = core.summary(_bucketed([_co(1, deal=None)]))
    assert s["active"] == 0 and s["reply_rate"] is None and s["dm_rate"] is None


def test_industry_total_equals_contacted_and_unpursued_follow():
    rows = _bucketed([_co(1, industry="Agriculture"), _co(2, industry="Automotive"), _co(3, industry="Zinc & Co")])
    ind = core.by_industry(rows)
    names = [r["industry"] for r in ind["rows"]]
    assert names[: len(core.PURSUED_INDUSTRIES)] == list(core.PURSUED_INDUSTRIES)
    assert names[len(core.PURSUED_INDUSTRIES):] == ["Agriculture", "Zinc & Co"]
    assert ind["total"]["contacted"] == 3 == sum(r["contacted"] for r in ind["rows"])


def test_by_exec_rows_respect_rep_and_division_filters():
    rows = _bucketed([_co(1, rep="iris"), _co(2, rep="miguel"), _co(3, rep="patricio")])
    all_ = core.by_exec(rows, core.Filters())
    assert [r["salesperson"] for r in all_["rows"]] == ["Eduardo", "Iris", "Jennifer", "Miguel", "Patricio"]
    assert all_["total"]["contacted"] == 3
    dfw = core.by_exec([r for r in rows if core.matches(r, core.Filters(division="DFW"))], core.Filters(division="DFW"))
    assert [(r["salesperson"], r["division"], r["contacted"]) for r in dfw["rows"]] == [
        ("Iris", "DFW", 1), ("Jennifer", "DFW", 0), ("Patricio", "DFW", 1)]
    assert dfw["total"]["contacted"] == 2


# ------------------------------------------------------------------ filters
def test_filters():
    rows = _bucketed([
        _co(1, rep="eduardo", industry="Automotive", state="Michigan", name="ADAC"),
        _co(2, rep="iris", industry="Food & Beverage", state="Texas", deal=None),
    ])
    pick = lambda f: [r["id"] for r in rows if core.matches(r, f)]
    assert pick(core.Filters()) == [1, 2]
    assert pick(core.Filters(division="CORP")) == [1]
    assert pick(core.Filters(rep="iris")) == [2]
    assert pick(core.Filters(industry="Automotive")) == [1]
    assert pick(core.Filters(state="Texas")) == [2]
    assert pick(core.Filters(in_pipedrive="yes")) == [1]
    assert pick(core.Filters(in_pipedrive="no")) == [2]
    assert pick(core.Filters(search="adac")) == [1]
    assert pick(core.Filters(search="Eduardo")) == [1]  # salesperson display name
    assert pick(core.Filters(search="co2.com")) == [2]  # domain


# ------------------------------------------------------------------ action needed
def _reply(cid, at, email="a@x.com", rep="iris", stage="On HOLD", status="open", pipeline="AUTOBOT", domain="x.com", industry="Automotive"):
    return {
        "company_id": cid, "rep": rep, "received_at": at, "recipient_domain": domain, "email": email,
        "name": f"Co {cid}", "domain": domain, "industry": industry, "state": "Texas", "assigned_rep": rep,
        "deal_id": 1, "deal_status": status, "pipeline_name": pipeline, "stage_name": stage,
    }


def test_action_needed_keeps_unmoved_deals_and_groups_per_address():
    t1 = datetime(2026, 11, 24, 16, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 11, 25, 16, 0, tzinfo=timezone.utc)
    events = [
        _reply(1, t2),
        _reply(1, t1),  # same company + address → one row, oldest wait
        _reply(2, t1, stage="New LEAD"),  # rep already moved it on → not waiting
        _reply(3, t2, email=None, domain="y.com", rep="miguel"),  # colleague reply
        _reply(4, t1, pipeline="Deactivated", stage="Deactivated", rep="patricio"),
    ]
    rows = core.action_needed(events, core.Filters())
    assert [r["company"] for r in rows] == ["Co 1", "Co 4", "Co 3"]
    first = rows[0]
    assert first["replies"] == 2 and first["waiting_since"] == t1.isoformat() and first["last_reply"] == t2.isoformat()
    assert (first["division"], first["salesperson"], first["stage"]) == ("DFW", "Iris", "On Hold")
    assert rows[2]["reply_to"] == "(colleague) @y.com"
    assert [r["company"] for r in core.action_needed(events, core.Filters(division="CORP"))] == ["Co 3"]


# ------------------------------------------------------------------ router
class _Pool:
    def __init__(self, companies=None, fail=False):
        self.companies = companies or []
        self.fail = fail
        self.calls: list[str] = []

    async def fetch(self, sql, *params):
        self.calls.append(sql)
        if self.fail:
            raise ConnectionError("boom")
        if sql is sbp.COMPANIES_SQL:
            return self.companies
        if sql is sbp.STATUS_SQL:
            now = datetime.now(timezone.utc)
            return [{"enabled": True, "flag_updated_at": now, "snapshot_at": now, "last_sent_at": now}]
        if sql is sbp.OPTIONS_SQL:
            return [{"industries": ["Automotive"], "states": ["Texas"]}]
        return []


@pytest.fixture(autouse=True)
def _clear_cache():
    sbp._cache.clear()
    yield
    sbp._cache.clear()


def _req(pool=None):
    return types.SimpleNamespace(app=types.SimpleNamespace(state=types.SimpleNamespace(sales_agent_pool=pool)))


COMMON = {"range": "all", "start": None, "end": None, "search": "", "division": "", "rep": "", "industry": "", "state": "", "in_pipedrive": "", "_user": {}}


def test_cards_equal_the_companies_tab_rows():
    pool = _Pool(companies=[
        _co(1), _co(2, rep="eduardo", stage="New LEAD"), _co(3, deal=None),
        _co(4, emails=0),  # sourced, never emailed
    ])
    req = _req(pool)
    for f in ({}, {"division": "DFW"}, {"in_pipedrive": "yes"}, {"search": "co 2"}):
        sbp._cache.clear()
        args = {**COMMON, **f}
        s = asyncio.run(sbp.summary(req, **args))["data"]
        c = asyncio.run(sbp.companies(req, scope="contacted", **args))
        assert s["cards"]["contacted"] == c["meta"]["total"] == s["industry"]["total"]["contacted"]
    sourced = asyncio.run(sbp.companies(req, scope="sourced", **COMMON))
    assert sourced["meta"]["total"] == 4
    status = asyncio.run(sbp.summary(req, **COMMON))["data"]["status"]
    assert status["bot_active"] is True and status["snapshot_stale"] is False


def test_unset_pool_is_503():
    with pytest.raises(HTTPException) as e:
        deps.get_sales_agent_pool(_req(None))
    assert e.value.status_code == 503


def test_failing_query_is_503_not_zeros():
    with pytest.raises(HTTPException) as e:
        asyncio.run(sbp.summary(_req(_Pool(fail=True)), **COMMON))
    assert e.value.status_code == 503


def test_inverted_custom_range_is_422():
    with pytest.raises(HTTPException) as e:
        asyncio.run(sbp.summary(_req(_Pool()), **{**COMMON, "range": "custom", "start": date(2026, 12, 2), "end": date(2026, 12, 1)}))
    assert e.value.status_code == 422


def test_routes_are_read_only_and_gated():
    from app.main import app

    routes = [r for r in app.routes if getattr(r, "path", "").startswith("/api/custom/sales-bot-performance")]
    assert {r.path for r in routes} == {
        "/api/custom/sales-bot-performance/summary",
        "/api/custom/sales-bot-performance/companies",
        "/api/custom/sales-bot-performance/action-needed",
    }
    assert all(r.methods == {"GET"} for r in routes)
    for fn in (sbp.summary, sbp.companies, sbp.action_needed):
        assert inspect.signature(fn).parameters["_user"].default is sbp._ACCESS
    src = (ROOT / "backend/app/routers/sales_bot_performance.py").read_text()
    assert "_ACCESS = Depends(require_report_access(REPORT_KEY))" in src


def test_ai_assistant_never_reads_prospect_addresses():
    from app.services.ai_chat_tools import DENIED_SECTIONS, SECTION_ALLOWLIST

    assert "action-needed" in DENIED_SECTIONS and "action-needed" not in SECTION_ALLOWLIST


def test_four_place_mirror_and_roles():
    from app.services.seed import CUSTOM_REPORTS

    entry = next(r for r in CUSTOM_REPORTS if r["key"] == sbp.REPORT_KEY)
    assert entry["title"] == "Sales-Bot Performance"
    assert set(entry["roles"]) == {"CEO", "admin", "Sales"}
    icons = (ROOT / "frontend/components/ReportIcons.tsx").read_text()
    assert '"Sales-Bot Performance":' in icons
    page = (ROOT / "frontend/app/reports/sales-bot-performance/page.tsx").read_text()
    assert 'reportKey="sales-bot-performance"' in page


def test_exec_total_is_the_sum_of_rows_even_off_roster():
    rows = _bucketed([_co(1, rep="iris"), _co(2, rep="newrep"), _co(3, rep=None)])
    ex = core.by_exec(rows, core.Filters())
    assert ex["rows"][-1]["salesperson"] == "Unassigned / other" and ex["rows"][-1]["contacted"] == 2
    assert sum(r["contacted"] for r in ex["rows"]) == ex["total"]["contacted"] == 3


def test_rep_param_pattern_is_the_roster():
    patterns = [getattr(m, "pattern", None) for m in sbp.REP_Q.metadata]
    assert "^(|" + "|".join(core.REP_KEYS) + ")$" in patterns


class _StatusFails(_Pool):
    async def fetch(self, sql, *params):
        if sql is sbp.STATUS_SQL:
            raise ConnectionError("no grant")
        return await super().fetch(sql, *params)


def test_action_needed_sorts_a_missing_timestamp_last():
    aware = datetime(2026, 12, 1, 15, tzinfo=timezone.utc)
    base = {"rep": "iris", "assigned_rep": "iris", "deal_id": 1, "deal_status": "open",
            "pipeline_name": "AUTOBOT", "stage_name": "On HOLD", "industry": "Automotive", "state": "Texas"}
    events = [{**base, "company_id": 1, "name": "A", "email": "a@a.com", "received_at": None},
              {**base, "company_id": 2, "name": "B", "email": "b@b.com", "received_at": aware}]
    assert [r["company"] for r in core.action_needed(events, core.Filters())] == ["B", "A"]


def test_status_failure_never_blanks_the_data():
    out = asyncio.run(sbp.summary(_req(_StatusFails(companies=[_co(1)])), **COMMON))["data"]
    assert out["status"] is None and out["cards"]["contacted"] == 1


# ------------------------------------------------------------------ HTTP layer (request 2026-12-03)
# 🛑 One `Query()` object shared by two parameters: FastAPI writes the first parameter's alias
#    onto it, so the second reads the FIRST's query string. `industry` and `state` shared
#    TEXT_Q — an Industry filter set State too (every count 0) and a State filter was ignored.
#    Calling the endpoint functions directly (above) cannot see it; only a real request can.
def _client(companies):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(sbp.router, prefix="/api")
    app.state.sales_agent_pool = _Pool(companies=companies)
    app.dependency_overrides[sbp._ACCESS.dependency] = lambda: {}  # noqa: PIE807 — FastAPI inspects the callable; `dict` has no signature
    return TestClient(app)


_HTTP_ROWS = [
    _co(1, industry="Automotive", state="Texas"),
    _co(2, industry="Automotive", state="Ohio"),
    _co(3, industry="Food & Beverage", state="Texas"),
    _co(4, industry="Consumer Goods & Retail", state="Ohio", rep="miguel"),
]


@pytest.mark.parametrize(
    ("query", "want"),
    [
        ("", 4),
        ("industry=Automotive", 2),
        ("state=Texas", 2),
        ("industry=Automotive&state=Ohio", 1),
        ("industry=Consumer%20Goods%20%26%20Retail", 1),
        ("rep=miguel&state=Texas", 0),
    ],
)
def test_industry_and_state_filters_reach_the_right_parameter(query, want):
    c = _client(_HTTP_ROWS)
    base = "/api/custom/sales-bot-performance"
    s = c.get(f"{base}/summary?{query}")
    assert s.status_code == 200, s.text
    assert s.json()["data"]["cards"]["contacted"] == want
    sbp._cache.clear()
    assert c.get(f"{base}/companies?{query}").json()["meta"]["total"] == want


def test_no_query_object_is_shared_between_parameters():
    from fastapi.params import Query as QueryParam

    for fn in (sbp.summary, sbp.companies, sbp.action_needed):
        defaults = [p.default for p in inspect.signature(fn).parameters.values() if isinstance(p.default, QueryParam)]
        assert len(defaults) == len({id(d) for d in defaults}), fn.__name__


# ------------------------------------------------------------------ Companies Sourced card (2026-12-03)
def test_sourced_card_equals_the_all_sourced_list():
    pool = _Pool(companies=[
        _co(1), _co(2, rep="eduardo", stage="New LEAD"),
        _co(3, emails=0),                                 # sourced, never emailed
        _co(4, emails=0, sourced=date(2026, 10, 1)),      # sourced long ago
        _co(5, industry="Food & Beverage", emails=0),
    ])
    req = _req(pool)
    cases = (
        {}, {"industry": "Automotive"}, {"rep": "eduardo"}, {"in_pipedrive": "no"},
        {"range": "custom", "start": date(2026, 11, 23), "end": date(2026, 11, 29)},
    )
    for f in cases:
        sbp._cache.clear()
        args = {**COMMON, **f}
        s = asyncio.run(sbp.summary(req, **args))["data"]
        c = asyncio.run(sbp.companies(req, scope="sourced", **args))
        assert s["cards"]["sourced"] == c["meta"]["total"], f
    sbp._cache.clear()
    week = {**COMMON, "range": "custom", "start": date(2026, 11, 23), "end": date(2026, 11, 29)}
    assert asyncio.run(sbp.summary(req, **week))["data"]["cards"]["sourced"] == 4
    sbp._cache.clear()
    assert asyncio.run(sbp.summary(req, **COMMON))["data"]["cards"]["sourced"] == 5
