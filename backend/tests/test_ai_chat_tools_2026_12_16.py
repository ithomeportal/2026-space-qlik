"""AI chat tools, 2026-12-16: unbilled backlog, customer hints, footer attribution."""

from __future__ import annotations

import asyncio
import json
from datetime import date

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request

from app.routers.deps import require_user
from app.services import ai_chat_tools
from app.services.ai_chat_tools import (
    SECTION_ALLOWLIST,
    ToolSession,
    open_inprocess_client,
)

SECRET = "proxy-secret"
IDENTITY = {"sub": "u-1", "email": "a@unilinktransportation.com", "name": "A", "roles": ["corp"]}
CATALOG = {"ops-portal-overview": "Ops Portal - Overview", "ops-managers-portal-dfw": "Ops Managers Portal – DFW",
           "ceo-executive": "CEO Executive", "hd-spot": "HD Spot"}


class _Pool:
    def __init__(self, keys):
        self.keys = keys

    async def fetch(self, sql, *args):
        return [{"custom_path": f"/reports/{k}", "title": CATALOG[k], "description": "", "roles": ["corp"]}
                for k in self.keys]


def _app(seen, dfw_status=200):
    app = FastAPI()

    def hold(n, revenue):
        async def endpoint(request: Request, over_days: int | None = None, limit: int = 500,
                           user: dict = Depends(require_user)):
            seen.append((request.url.path, dict(request.query_params)))
            if revenue == 124144.5 and dfw_status != 200:
                raise HTTPException(dfw_status)
            return {"success": True, "data": [{"order_id": "1", "lane": "x" * 7000}], "meta": {
                "total": n, "unbilled_from": "2022-01-01", "over_days": over_days,
                "totals": {"n_orders": n, "revenue": revenue, "carrier_cost": 1.0, "profit": 10.1}}}
        return endpoint

    app.get("/api/custom/ops-portal-overview/hold")(hold(100, 185555.0))
    app.get("/api/custom/ops-portal-overview-dfw/hold")(hold(67, 124144.5))

    @app.get("/api/custom/ceo-executive/customers")
    async def customers(customer: str | None = None, user: dict = Depends(require_user)):
        rows = [] if customer else [{"customer": "HOME DEPOT", "loads": 592, "profit": 184470.0}]
        return {"success": True, "data": {"by_customer": rows, "pad": "y" * 7000}}

    @app.get("/api/custom/ceo-executive/customer-search")
    async def search(q: str, user: dict = Depends(require_user)):
        seen.append(("search", {"q": q}))
        hit = {"customer": "GM C/O CTSI", "customer_id": "RYDERMI", "matched_on": "customer_id"}
        return {"success": True, "data": {"query": q, "match_count": 1, "matches": [hit]}}

    @app.get("/api/custom/hd-spot/summary")
    async def spot(user: dict = Depends(require_user)):
        return {"success": True, "data": {"profit": 777123}}

    @app.get("/api/custom/hd-spot/freshness")
    async def spot_fresh(user: dict = Depends(require_user)):
        return {"success": True, "data": {"spot": "2026-12-01T09:00:00"}}

    return app


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    monkeypatch.setattr(ai_chat_tools.settings, "PROXY_SHARED_SECRET", SECRET, raising=False)
    monkeypatch.setattr(ai_chat_tools, "cst_today", lambda: date(2026, 12, 16))


def _run(calls, keys=tuple(CATALOG), **app_args):
    """Execute the tool calls in one session: (session, [outcomes], endpoint log)."""
    seen: list = []
    app = _app(seen, **app_args)

    async def go():
        async with open_inprocess_client(app) as client:
            session = ToolSession(app=app, identity=IDENTITY, pool=_Pool(keys), client=client)
            return session, [await session.execute(name, args) for name, args in calls]

    session, outcomes = asyncio.run(go())
    return session, outcomes, seen


# ---------------------------------------------------------------- unbilled


def test_unbilled_backlog_quotes_both_boards_and_adds_them_in_code():
    session, (out,), seen = _run([("unbilled_backlog", {"over_days": 2})])
    body = json.loads(out.content)
    assert [(d["division"], d["loads"], d["revenue"]) for d in body["divisions"]] == [
        ("CORP", 100, 185555.0), ("DFW", 67, 124144.5)]
    assert body["total"] == {"loads": 167, "revenue": 309699.5}
    assert body["over_days"] == 2 and "more than 2 days ago" in body["definition"]
    assert [q for _p, q in seen] == [{"over_days": "2", "limit": "1"}] * 2, "totals, never a capped list"
    assert set(session.reports_used) == {"ops-portal-overview", "ops-managers-portal-dfw"}
    assert session.data_results


def test_unbilled_without_days_is_the_whole_backlog():
    _s, (out,), seen = _run([("unbilled_backlog", {})])
    assert "over_days" not in seen[0][1]
    assert json.loads(out.content)["over_days"] is None


def test_unbilled_never_adds_up_a_division_the_user_cannot_open():
    _s, (out,), _ = _run([("unbilled_backlog", {"over_days": 2})], keys=("ops-portal-overview",))
    body = json.loads(out.content)
    assert [d["division"] for d in body["divisions"]] == ["CORP"]
    assert body["total"] is None and body["not_shown"] == [{"division": "DFW", "reason": "no access to ops-managers-portal-dfw"}]
    _s, (failed,), _ = _run([("unbilled_backlog", {"over_days": 2})], dfw_status=500)
    assert json.loads(failed.content)["total"] is None


def test_unbilled_with_no_access_at_all_is_not_data():
    session, (out,), _ = _run([("unbilled_backlog", {})], keys=("hd-spot",))
    assert out.content.startswith("no access") and session.data_results == []


@pytest.mark.parametrize("days", [-1, 5000, "two", True, 1.5])
def test_unbilled_rejects_bad_days(days):
    _s, (out,), seen = _run([("unbilled_backlog", {"over_days": days})])
    assert out.is_error and seen == []


def test_meta_comes_before_the_rows_so_the_cut_never_hides_the_totals():
    _s, (out,), _ = _run([("get_report_section", {"report_key": "ops-portal-overview", "section": "hold"})])
    assert "truncated" in out.content and '"n_orders":100' in out.content


# ---------------------------------------------------------------- customer hints


def test_zero_rows_for_a_customer_suggests_the_close_matches():
    _s, (out,), seen = _run([("get_report_section", {"report_key": "ceo-executive", "section": "customers",
                                                     "params": {"customer": "Ryder"}})])
    assert ("search", {"q": "Ryder"}) in seen
    assert "RYDERMI" in out.content and "GM C/O CTSI" in out.content
    assert out.content.index("RYDERMI") < out.content.index("yyy")


def test_compute_that_matches_no_customer_suggests_too():
    _s, (out,), seen = _run([("compute", {"report_key": "ceo-executive", "section": "customers",
                                          "metrics": [{"op": "count"}],
                                          "where": [{"column": "customer", "op": "contains", "value": "Ryder"}]})])
    assert ("search", {"q": "Ryder"}) in seen and "RYDERMI" in out.content


def test_no_suggestion_when_rows_were_found():
    _s, _o, seen = _run([("get_report_section", {"report_key": "ceo-executive", "section": "customers"})])
    assert not [s for s in seen if s[0] == "search"]


def test_customer_search_is_readable_but_is_not_data():
    assert "customer-search" in SECTION_ALLOWLIST
    session, (out,), _ = _run([("get_report_section", {"report_key": "ceo-executive", "section": "customer-search",
                                                       "params": {"q": "ryder"}})])
    assert "RYDERMI" in out.content
    assert session.data_results == [], "a name lookup grounds no figure"


# ---------------------------------------------------------------- footer


BOTH = [("get_report_section", {"report_key": "hd-spot", "section": "summary"}),
        ("get_report_section", {"report_key": "ceo-executive", "section": "customers"})]


def test_footer_lists_only_the_report_the_figures_came_from():
    session, _o, _ = _run(BOTH)
    used = session.reports_for("Home Depot: 592 loads, $184,470")
    assert [r["key"] for r in used] == ["ceo-executive"]
    # hd-spot's old stamp (12-01) must not age an answer that does not use it
    assert session.data_as_of([r["key"] for r in used]) == "2026-12-15"


def test_footer_keeps_a_report_the_answer_names():
    session, _o, _ = _run(BOTH)
    used = session.reports_for("Home Depot: 592 loads, $184,470. HD Spot has no row for it.")
    assert [r["key"] for r in used] == ["ceo-executive", "hd-spot"]


def test_footer_falls_back_to_every_report_read():
    session, _o, _ = _run(BOTH)
    assert {r["key"] for r in session.reports_for("Nothing to report.")} == {"hd-spot", "ceo-executive"}
    assert session.data_as_of() == "2026-12-01T09:00:00"
