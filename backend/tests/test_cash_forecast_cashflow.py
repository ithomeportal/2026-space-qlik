"""Collections Settlement Forecast — the Cash Flow table (request 2026-12-07).

Pins Finance's PDF "Cashflow Nov 30": the P&L Sandbox posting calendar, the
Allie & Ollie net payment (the PDF's own November example, to the cent), the
carry-forward / ALLIEOTX-exclusion decisions, the Monday lock, Manual
Adjustments, and the UNLK cash-lines client. All offline.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from test_cash_forecast_endpoints import USER, _fin, _gold, _Req

from app.routers import collections_settlement_forecast as rt
from app.services import cash_forecast as cf
from app.services import cash_forecast_cashflow as cc
from app.services import cash_forecast_pnl as pnl
from app.services import cash_forecast_sources as cs
from app.services import cash_forecast_store as store
from app.services import cash_forecast_table as tbl
from app.services import cash_forecast_unlk as cu

TODAY = date(2026, 12, 7)                  # Monday
WEEK = cf.finance_week(TODAY)              # Sat 12-05 → Fri 12-11
WEEKS = [cf.week_at(WEEK, k) for k in range(cf.HORIZON_WEEKS)]

# The PDF's November A&O sheet (signs as the GL holds them: ALLIEOTX rows are credits).
AO_DEDUCTIONS = {
    "gl:610010::ALLIEOTX": -92_000.00, "gl:610012::ALLIEOTX": 0.0,
    "gl:610011::ALLIEOTX": -15_000.00, "gl:613002::ALLIEOTX": -4_714.57,
    "gl:614101::ALLIEOTX": -981.05, "gl:614012::ALLIEOTX": -701.00,
    "gl:611007::ALLIEOTX": -127.92, "gl:613001::ALLIEOTX": -647.54,
    "gl:615002::ALLIEOTX": -42.40,
}


def _year(year, accounts=None, overridden=None, vendors=None, vendor_overridden=None, entered=None):
    return pnl.SandboxYear(
        year=year, accounts=accounts or {}, overridden=overridden or {}, vendors=vendors or {},
        vendor_overridden=vendor_overridden or {}, entered_at=entered or {},
    )


def _sandbox() -> pnl.Sandbox:
    y2026 = _year(
        2026,
        accounts={
            pnl.AO_GROSS_KEY: {11: 470_000.0, 12: 10_000.0},
            pnl.AO_NET_KEY: {11: 117_500.0, 12: 2_500.0},
            # Oct closed; Nov still posting on Dec 7 (≤ CLOSE_DAY); Dec partial.
            "gl:610001": {10: 100_000.0, 11: 60_000.0, 12: 30_000.0},
            "gl:610010": {10: 0.0, 11: 0.0},                  # HUMANSMX 92k − ALLIEOTX 92k
            "other_rev:700016": {7: 1_000.0, 8: 1_000.0, 9: 1_000.0},
            "other_rev:700018": {9: 1_000.0, 11: 33_900.0},
            "ltl:210024": {10: 4_000.0, 11: 4_000.0},
            "equity:300003": {11: 23_150.01},
        },
        vendors={**{k: {10: v, 11: v} for k, v in AO_DEDUCTIONS.items()},
                 "other_rev:700004::RAMP REW": {10: 5_000.0, 11: 5_000.0}},
        entered={"other_rev:700018": {9: datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc),
                                      11: datetime(2026, 12, 8, 15, 0, tzinfo=timezone.utc)}},
    )
    y2027 = _year(2027, accounts={"ltl:210024": {1: 9_999.0}}, overridden={"ltl:210024": frozenset({1})})
    y2025 = _year(2025, accounts={"gl:610013": {12: 50_000.0}})
    return {2025: y2025, 2026: y2026, 2027: y2027}


def _cells(sandbox=None, loaded=True):
    sb = _sandbox() if sandbox is None else sandbox
    return pnl.place(pnl.build_events(sb, TODAY, WEEKS), WEEKS, loaded)


def _week_of(d: date) -> int:
    return cf.week_index(cf.pay_date(d), WEEK)


# ------------------------------------------------------------------ P&L calendar

def test_allie_ollie_matches_the_pdf_november_example_to_the_cent():
    cells = _cells()
    k = _week_of(date(2026, 12, 15))                     # paid the 15th of the next month
    ao = cells[k]["allie_ollie"]
    assert ao["amount"] == 238_285.52 and ao["carried"] is False
    assert ao["items"][0]["basis"] == "2026-11"


def test_payroll_biweekly_halves_and_account_excludes_allieotx_rows():
    cells = _cells()
    mid = cells[_week_of(date(2026, 12, 15))]["payroll"]
    # 6100-01: Dec not entered, Nov not closed before the 10th ⇒ October carried (100k).
    # 6100-10: account 0 − ALLIEOTX (−92k) = 92k gross to HUMANSMX, half on the 15th.
    wages = next(i for i in mid["items"] if "6100-01" in i["concept"])
    imss = next(i for i in mid["items"] if "6100-10" in i["concept"])
    assert wages["amount"] == 50_000.0 and wages["carried"] is True
    assert imss["amount"] == 46_000.0
    # Aguinaldo (6100-13, annual December) carries LAST December.
    agui = next(i for i in mid["items"] if "6100-13" in i["concept"])
    assert agui["amount"] == 50_000.0 and agui["basis"] == "2026-12"


def test_weekend_dates_pay_the_friday_before():
    cells = _cells()
    # 2100-24 on the 26th: Sat 2026-12-26 ⇒ Fri 12-25 (week 12-19 … 12-25).
    k = _week_of(date(2026, 12, 25))
    item = cells[k]["loans"]["items"][0]
    assert item["date"] == "2026-12-25" and item["amount"] == 4_000.0
    # Month-end payroll on Sun 2027-01-31 ⇒ Fri 01-29.
    jan = cells[_week_of(date(2027, 1, 29))]["payroll"]["items"]
    assert any(i["date"] == "2027-01-29" for i in jan)


def test_future_override_wins_over_carry():
    cells = _cells()
    item = cells[_week_of(date(2027, 1, 26))]["loans"]["items"][0]
    assert item["amount"] == 9_999.0 and item["carried"] is False


def test_quarterly_cd_interest_carries_the_last_quarter_on_the_15th():
    cells = _cells()
    cd = cells[_week_of(date(2026, 12, 15))]["cd_interest"]
    assert cd["amount"] == 3_000.0 and cd["carried"] is True
    assert cd["items"][0]["basis"] == "2026-Q4"
    assert all(cells[k]["cd_interest"]["amount"] == 0 for k in range(13)
               if k != _week_of(date(2026, 12, 15)) and _week_of(date(2027, 3, 15)) != k)


def test_aircraft_lands_in_the_week_it_was_entered_and_ramp_on_the_first():
    cells = _cells()
    # Nov saved Tue 12-08 + a late September entry saved Wed 12-09 — both this week.
    assert cells[0]["aircraft"]["amount"] == 34_900.0
    ramp = cells[_week_of(date(2027, 1, 1))]["ramp_rewards"]
    assert ramp["amount"] == 5_000.0 and ramp["carried"] is True
    assert cells[0]["shareholder_distribution"]["amount"] == 0.0   # 12-01 is before this week


def test_previous_month_counts_only_after_the_close_day():
    after = date(2026, 12, 12)
    wks = [cf.week_at(cf.finance_week(after), k) for k in range(13)]
    cells = pnl.place(pnl.build_events(_sandbox(), after, wks), wks, True)
    k = cf.week_index(date(2026, 12, 15), cf.finance_week(after))
    wages = next(i for i in cells[k]["payroll"]["items"] if "6100-01" in i["concept"])
    assert wages["amount"] == 30_000.0                     # November closed now: 60k / 2


def test_weekend_first_right_after_the_horizon_is_paid_inside_it():
    today = date(2027, 1, 30)                              # horizon ends Fri 2027-04-30
    wks = [cf.week_at(cf.finance_week(today), k) for k in range(13)]
    sb = {**_sandbox(), 2027: _year(2027, accounts={"equity:300003": {5: 100.0}},
                                    overridden={"equity:300003": frozenset({5})})}
    cells = pnl.place(pnl.build_events(sb, today, wks), wks, True)
    assert cells[-1]["shareholder_distribution"]["amount"] == 100.0   # Sat 05-01 ⇒ Fri 04-30


def test_unloaded_sandbox_is_unknown_never_zero():
    cells = _cells(sandbox={}, loaded=False)
    assert all(cells[k][c]["amount"] is None for k in range(13)
               for c in pnl.CASH_IN_COLUMNS + pnl.CASH_OUT_COLUMNS)
    missing_year = {2026: _sandbox()[2026]}                # 2027 not loaded
    cells = _cells(sandbox=missing_year)
    assert cells[_week_of(date(2027, 1, 26))]["loans"]["amount"] is None


def test_years_needed_and_parse_cash_lines():
    assert pnl.years_needed(WEEKS) == [2025, 2026, 2027]
    parsed = pnl.parse_cash_lines({
        "year": 2026, "accounts": {"gl:610001": {"1": "10.5"}}, "overridden": {"gl:610001": [1]},
        "vendors": {}, "entered_at": {"other_rev:700018": {"9": "2026-09-22T21:44:00"}},
    })
    assert parsed.accounts["gl:610001"][1] == 10.5 and parsed.overridden["gl:610001"] == {1}
    assert parsed.entered_at["other_rev:700018"][9].tzinfo is not None
    with pytest.raises(ValueError):
        pnl.parse_cash_lines({"accounts": {}})


# ------------------------------------------------------------------ table maths

def _src() -> cf.Sources:
    return cf.Sources(
        week=WEEK, today=TODAY, ar_snapshot=TODAY,
        ar_orders=[cf.ArOrder("A", "C1", "C1", 1_000.0, None, None, None, 0),
                   cf.ArOrder("B", "C2", "C2", 400.0, None, None, None, 2)],
        paid_this_week={}, receipts_by_week={},
        settlements=[cf.Dated(WEEK.end, 900.0)], settlements_future=0.0,
        ap=[], ap_cashflow=[cf.Dated(WEEK.end, 50.0)],
        due_week_receipts=[cf.Dated(None, 10.0)], promises={"A": WEEK.start, "B": WEEK.start + timedelta(days=15)},
    )


def _full_cells():
    return [{c: {"amount": 0.0, "carried": False, "items": []}
             for c in pnl.CASH_IN_COLUMNS + pnl.CASH_OUT_COLUMNS} for _ in range(13)]


def test_cash_in_out_net_cumulative_and_projected_is_reference_only():
    cells = _full_cells()
    cells[0]["sweep"]["amount"] = 5.0
    cells[0]["payroll"]["amount"] = 300.0
    adj = [{"id": 1, "week_start": WEEK.start.isoformat(), "direction": "in", "amount": 20.0,
            "description": "x"},
           {"id": 2, "week_start": WEEK.start.isoformat(), "direction": "out", "amount": 7.0,
            "description": "y"}]
    rows = cc.build_rows(_src(), 13, [(900.0, "scheduled")] + [(0.0, "scheduled")] * 12, cells, adj, {})
    w0 = rows[0]
    assert w0["projected"] == 1_010.0 and w0["promise_to_pay"] == 1_000.0
    assert w0["cash_in"] == 1_025.0                       # promise + sweep + manual; projected excluded
    assert w0["cash_out"] == 1_257.0                      # 900 + 50 AP + 300 payroll + 7 manual
    assert w0["net"] == -232.0 and w0["cumulative"] == -232.0
    assert rows[2]["promise_to_pay"] == 400.0 and rows[2]["cumulative"] == 168.0
    assert w0["manual_in_items"][0]["description"] == "x"


def test_unknown_component_poisons_totals_and_cumulative():
    cells = _full_cells()
    cells[1]["loans"]["amount"] = None
    rows = cc.build_rows(_src(), 13, [(0.0, "scheduled")] * 13, cells, [], {})
    assert rows[0]["net"] is not None and rows[1]["cash_out"] is None
    assert rows[1]["cumulative"] is None and rows[5]["cumulative"] is None


def test_lock_overrides_live_values_and_history_keeps_its_row():
    lock = {"projected": 1.0, "promise_to_pay": 2.0, "settlements": 3.0, "ap": 4.0,
            "locked_at": "2026-12-07T13:30:00+00:00", "row": {}}
    rows = cc.build_rows(_src(), 13, [(900.0, "scheduled")] * 13, _full_cells(), [],
                         {WEEK.start.isoformat(): lock})
    w0 = rows[0]
    assert (w0["projected"], w0["promise_to_pay"], w0["settlements"], w0["ap"]) == (1.0, 2.0, 3.0, 4.0)
    assert w0["locked"] and w0["out_basis"] == "locked" and w0["cash_in"] == 2.0
    payload = cc.lock_payload(rows[1])
    assert payload and payload["row"]["week_start"] == rows[1]["week_start"]
    past = (WEEK.start - timedelta(weeks=1)).isoformat()
    hist = cc.history_rows({past: {**lock, "row": payload["row"]}},
                           [{"id": 9, "week_start": past, "direction": "out", "amount": 1.0,
                             "description": "late"}], WEEK.start.isoformat())
    assert len(hist) == 1 and hist[0]["history"] and hist[0]["manual_out"] == 1.0
    assert hist[0]["cumulative"] is None
    assert cc.lock_payload({**rows[1], "ap": None}) is None


def test_ap_cashflow_sql_excludes_every_pdf_vendor_code():
    for code in ("HUMANSMX", "ADPPAYNA", "ERICKMTX", "ALLIEOTX", "BMWGROUP", "BALBOACA", "LEARJENA",
                 "LAMBOPAY", "LEAFBACT", "TXPBRAM1", "MENDOZAI", "SECURITX", "PROSPETX",
                 "AETNAINC",  # AETNAINC: Finance confirmed 2026-12-08 (6100-03 payroll)
                 "CANONFIL"):  # CANONFIL: Canon / Lenovo loan line 2100-48 (2026-12-21)
        assert f"'{code}'" in cs.AP_CASHFLOW_SQL
    assert cs.FINANCIAL_STATEMENTS["promises"] == cs.PROMISES_SQL
    assert "kind = 'promise_to_pay' AND status = 'open'" in cs.PROMISES_SQL


@pytest.mark.asyncio
async def test_ap_without_vendor_codes_is_unknown():
    class P:
        async def fetch(self, sql, *a):
            return [{"due_date": WEEK.end, "amount": 10, "items": 1, "coded": 0}]

    src = cf.Sources(week=WEEK, today=TODAY)
    with pytest.raises(RuntimeError):
        await cs._read_ap_cashflow(P(), src)
    assert src.ap_cashflow is None

    class Partial:
        async def fetch(self, sql, *a):
            return [{"due_date": WEEK.end, "amount": 10, "items": 3, "coded": 2}]

    with pytest.raises(RuntimeError, match="1 voucher"):
        await cs._read_ap_cashflow(Partial(), src)


# ------------------------------------------------------------------ hub: adjustments + locks

class _Hub:
    """analytics_hub stub keyed by the exported store statements."""

    def __init__(self, locks=None, fail=False):
        self.adjustments: list[dict] = []
        self.locks: dict[date, tuple] = dict(locks or {})
        self.fail = fail

    async def fetch(self, sql, *p):
        if self.fail:
            raise RuntimeError("relation does not exist")
        if sql == store.ADJUSTMENTS_READ_SQL:
            return [a for a in self.adjustments if p[0] <= a["week_start"] <= p[1] and not a.get("deleted")]
        if sql == store.LOCKS_READ_SQL:
            return [{"week_start": ws, "projected": v[0], "promise_to_pay": v[1], "settlements": v[2],
                     "ap": v[3], "row_json": v[4], "locked_at": datetime(2026, 12, 7, 13, 30)}
                    for ws, v in self.locks.items() if p[0] <= ws <= p[1]]
        raise AssertionError(sql)

    async def fetchrow(self, sql, *p):
        assert sql == store.ADJUSTMENT_INSERT_SQL
        row = {"id": len(self.adjustments) + 1, "week_start": p[0], "direction": p[1], "amount": p[2],
               "description": p[3], "created_by": p[4], "created_at": datetime(2026, 12, 7)}
        self.adjustments.append(row)
        return row

    async def fetchval(self, sql, *p):
        if sql == store.HAS_LOCK_SQL:
            return 1 if p[0] in self.locks else None
        if sql == store.LOCK_INSERT_SQL:
            if p[0] in self.locks:
                return None
            self.locks[p[0]] = (p[1], p[2], p[3], p[4], p[5])
            return p[0]
        if sql == store.ADJUSTMENT_DELETE_SQL:
            hit = next((a for a in self.adjustments if a["id"] == p[0] and not a.get("deleted")), None)
            if hit:
                hit["deleted"] = True
            return hit and hit["id"]
        raise AssertionError(sql)


@pytest.fixture
def _frozen(monkeypatch):
    monkeypatch.setattr(rt, "cst_today", lambda: TODAY)
    rt._cache.clear()
    rt._table_cache.clear()

    async def _sb(years):
        return _sandbox(), None

    monkeypatch.setattr(tbl, "load_sandbox", _sb)


@pytest.mark.asyncio
async def test_adjustment_endpoints_validate_save_list_and_soft_delete(_frozen):
    hub = _Hub()
    body = rt.AdjustmentIn(week_start=WEEK.start, direction="in", amount=1234.5, description="  Tax  refund ")
    saved = await rt.create_adjustment(body, _Req(_fin(), hub), USER)
    assert saved["data"]["id"] == 1 and hub.adjustments[0]["description"] == "Tax refund"
    assert hub.adjustments[0]["created_by"] == "t@local"
    weeks = await rt.weeks(_Req(_fin(), hub), USER)
    w0 = next(r for r in weeks["data"] if r["week_offset"] == 0)
    assert w0["manual_in"] == 1234.5 and w0["manual_in_items"][0]["description"] == "Tax refund"
    assert w0["allie_ollie"] == 0.0 and w0["aircraft"] == 34_900.0
    await rt.remove_adjustment(1, _Req(_fin(), hub), USER)
    weeks = await rt.weeks(_Req(_fin(), hub), USER)              # the mutation cleared the cache
    assert next(r for r in weeks["data"] if r["week_offset"] == 0)["manual_in"] == 0.0
    with pytest.raises(HTTPException) as e:
        await rt.remove_adjustment(1, _Req(_fin(), hub), USER)
    assert e.value.status_code == 404
    far = rt.AdjustmentIn(week_start=WEEK.start + timedelta(weeks=20), direction="out", amount=1,
                          description="x")
    with pytest.raises(HTTPException) as e:
        await rt.create_adjustment(far, _Req(_fin(), hub), USER)
    assert e.value.status_code == 422


@pytest.mark.parametrize("bad", [
    {"week_start": WEEK.start + timedelta(days=1), "direction": "in", "amount": 1, "description": "x"},
    {"week_start": WEEK.start, "direction": "sideways", "amount": 1, "description": "x"},
    {"week_start": WEEK.start, "direction": "in", "amount": 0.001, "description": "x"},
    {"week_start": WEEK.start, "direction": "in", "amount": 1, "description": "   "},
    {"week_start": WEEK.start, "direction": "in", "amount": 1, "description": "x" * 501},
])
def test_adjustment_model_rejects_bad_input(bad):
    with pytest.raises(ValidationError):
        rt.AdjustmentIn(**bad)


@pytest.mark.asyncio
async def test_monday_lock_captures_once_and_is_shown_as_history(_frozen):
    hub = _Hub()
    result = await tbl.capture_week_lock(hub, _fin(), _gold(), TODAY)
    assert result["status"] == "locked" and WEEK.start in hub.locks
    first = hub.locks[WEEK.start]
    again = await tbl.capture_week_lock(hub, _fin(), _gold(), TODAY + timedelta(days=1))
    assert again["status"] == "exists" and hub.locks[WEEK.start] == first
    assert (await tbl.capture_week_lock(hub, _fin(), _gold(), WEEK.start))["status"] == "weekend"
    # Next week: last week's lock shows as a history row, unchanged.
    hub.locks = {k: (*v[:4], json.loads(v[4])) for k, v in hub.locks.items()}
    nxt = TODAY + timedelta(weeks=1)
    table = await tbl.load_cashflow(cf.Sources(week=cf.finance_week(nxt), today=nxt), hub)
    hist = [r for r in table["rows"] if r["history"]]
    assert len(hist) == 1 and hist[0]["week_start"] == WEEK.start.isoformat()
    assert hist[0]["projected"] == float(first[0])


@pytest.mark.asyncio
async def test_lock_refuses_a_partial_baseline(_frozen):
    with pytest.raises(RuntimeError, match="not locked"):
        await tbl.capture_week_lock(_Hub(), _fin(fail=("promises",)), _gold(), TODAY)
    with pytest.raises(RuntimeError):
        await tbl.capture_week_lock(None, _fin(), _gold(), TODAY)


@pytest.mark.asyncio
async def test_hub_outage_degrades_to_gaps(_frozen):
    table = await tbl.load_cashflow(cf.Sources(week=WEEK, today=TODAY), _Hub(fail=True))
    assert any("adjustments" in g for g in table["meta"]["gaps"])
    assert table["rows"][0]["manual_in"] is None and not table["meta"]["this_week_locked"]


# ------------------------------------------------------------------ UNLK client

@pytest.mark.asyncio
async def test_unlk_client_sends_the_scoped_key_caches_and_never_echoes_errors(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if req.url.params["year"] == "2099":
            return httpx.Response(500, text="secret stack trace")
        return httpx.Response(200, json={"year": int(req.url.params["year"]), "accounts": {}})

    monkeypatch.setattr(cu.settings, "UNLK_API_URL", "https://unlk.test/api/v1/")
    monkeypatch.setattr(cu.settings, "UNLK_SPACE_API_KEY", "k3y")
    monkeypatch.setattr(cu, "_http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    cu.clear_cache()
    sb, err = await cu.load_sandbox([2026])
    assert err is None and 2026 in sb
    assert seen[0].headers[cu.SERVICE_KEY_HEADER] == "k3y"
    assert str(seen[0].url).startswith("https://unlk.test/api/v1/pnl-sandbox/cash-lines")
    await cu.load_sandbox([2026])
    assert len(seen) == 1                                      # cached
    sb, err = await cu.load_sandbox([2026, 2099])
    assert sb is None and "500" in err and "secret" not in err
    monkeypatch.setattr(cu.settings, "UNLK_SPACE_API_KEY", "")
    sb, err = await cu.load_sandbox([2026])
    assert sb is None and "not configured" in err
    cu.clear_cache()


def test_canon_lenovo_loan_line_2026_12_21():
    """Finance 2026-12-21: GL 2100-48 feeds the Loans column, paid on the 10th."""
    from app.services.cash_forecast_pnl import ITEMS
    items = [i for i in ITEMS if i.key == "ltl:210048"]
    assert len(items) == 1
    item = items[0]
    assert (item.column, item.rule, item.day) == ("loans", "day", 10)
    assert item.concept.startswith("CANONFIL")
    assert len({i.key for i in ITEMS}) == len(ITEMS)
