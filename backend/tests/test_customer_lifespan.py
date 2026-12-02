"""Customer Lifespan (#69) — definitions, the hourly v4 mirror, the router, the 4-place mirror.

The maths tests pin hand-computed numbers on a 3-customer fixture. The sync tests
drive ``sync_from_datalake`` with stub pools that answer the EXPORTED statements
(never a paraphrase — cron-job-debug §1b). The live layer at the bottom EXPLAINs
the gold statements when ``SAVINGS_DATABASE_URL`` is set.
"""
from __future__ import annotations

import os
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.routers import customer_lifespan as rt
from app.services import customer_lifespan_core as core
from app.services import customer_lifespan_scope as sc
from app.services import customer_lifespan_store as store
from app.services import customer_lifespan_trends as tr
from tools import load_customer_lifespan_excel as loader

ROOT = Path(__file__).resolve().parents[2]
AS_OF = date(2024, 12, 31)
USER = {"sub": "t", "email": "t@local", "roles": ["admin"]}


def _m(cid, month, first, last, division="CORP", loads=1, revenue=1000.0, margin=100.0, name=None):
    return {"customer_id": cid, "month": month, "division": division, "loads": loads,
            "revenue": revenue, "margin": margin, "first_ship": first, "last_ship": last,
            "name": name or f"Cust {cid}"}


ROWS = [
    # A: Jan–Feb, silent 187 days, back in Aug, then quiet → lost (window 90)
    _m("A", date(2024, 1, 1), date(2024, 1, 5), date(2024, 1, 20), loads=2),
    _m("A", date(2024, 2, 1), date(2024, 2, 10), date(2024, 2, 10)),
    _m("A", date(2024, 8, 1), date(2024, 8, 15), date(2024, 8, 20), revenue=500.0, margin=-50.0),
    # B: Nov CORP, Dec CORP + DFW → active, two divisions
    _m("B", date(2024, 11, 1), date(2024, 11, 3), date(2024, 11, 28)),
    _m("B", date(2024, 12, 1), date(2024, 12, 2), date(2024, 12, 2)),
    _m("B", date(2024, 12, 1), date(2024, 12, 30), date(2024, 12, 30), division="DFW",
       name="Cust B renamed"),
    # C: one October load, 77 days quiet → at risk
    _m("C", date(2024, 10, 1), date(2024, 10, 15), date(2024, 10, 15), division="DFW"),
]


def _customers(division="all", window=90, as_of=AS_OF):
    return {c.customer_id: c for c in core.build_customers(core.merge_rows(ROWS, division), as_of, window)}


# ------------------------------------------------------------------ core


def test_lifespan_status_and_reactivations():
    cs = _customers()
    a, b, c = cs["A"], cs["B"], cs["C"]
    assert (a.lifespan_months, a.active_months, a.reactivations, a.status) == (7, 3, 1, "lost")
    assert a.days_since_last == 133 and a.loads == 4 and a.margin == 150.0
    assert (b.status, b.lifespan_months, b.divisions, b.name) == ("active", 1, ("CORP", "DFW"), "Cust B renamed")
    assert (c.status, c.lifespan_months, c.days_since_last) == ("at_risk", 0, 77)


def test_window_moves_status_not_lifespan():
    assert _customers(window=180)["A"].status == "at_risk"
    assert _customers(window=180)["A"].reactivations == 1          # 187-day gap still > 180
    assert _customers(window=60)["C"].status == "lost"
    assert _customers(window=60)["C"].lifespan_months == 0


def test_status_thresholds():
    assert core.status_of(30, 90) == "active"
    assert core.status_of(31, 90) == "at_risk"
    assert core.status_of(90, 90) == "at_risk"
    assert core.status_of(91, 90) == "lost"


def test_division_scope_filters_and_all_merges_one_month():
    corp = _customers("corp")
    assert set(corp) == {"A", "B"} and corp["B"].last_ship == date(2024, 12, 2)
    dfw = _customers("dfw")
    assert set(dfw) == {"B", "C"} and dfw["B"].first_ship == date(2024, 12, 30)
    merged = [m for m in core.merge_rows(ROWS, "all") if m.customer_id == "B" and m.month.month == 12]
    assert len(merged) == 1 and merged[0].loads == 2 and merged[0].divisions == frozenset({"CORP", "DFW"})
    with pytest.raises(ValueError):
        core.merge_rows(ROWS, "mx")


def test_future_departures_wait_for_their_day():
    assert "ship_date <= (now() AT TIME ZONE 'America/Chicago')::date" in core.CUSTOMER_MONTHS_SQL


def test_pct_needs_a_positive_base():
    assert core.pct(-50, 500) == -10.0
    assert core.pct(50, -500) is None and core.pct(1, 0) is None


def test_summary_counts_one_population():
    s = core.summary(list(_customers().values()), AS_OF, 90)
    assert (s["customers_total"], s["base"], s["active"], s["at_risk"], s["lost"]) == (3, 2, 1, 1, 1)
    assert s["base"] == s["active"] + s["at_risk"]
    assert s["new_period"] == 3 and s["lost_period"] == 1 and s["reactivated_period"] == 1
    assert s["avg_lifespan_lost"] == 7 and s["median_lifespan_lost"] == 7
    assert s["first_ship"] == date(2024, 1, 5)


def test_a_customer_lost_and_won_back_counts_as_both():
    """Review 2026-10-29: the tile showed Lost 0 but "1 came back"."""
    rows = [_m("Z", date(2025, 11, 1), date(2025, 11, 1), date(2025, 11, 1)),
            _m("Z", date(2026, 8, 1), date(2026, 8, 15), date(2026, 8, 15))]
    as_of = date(2026, 8, 20)
    cs = core.build_customers(core.merge_rows(rows, "all"), as_of, 90)
    s = core.summary(cs, as_of, 90)
    assert cs[0].status == "active" and (s["lost_period"], s["reactivated_period"]) == (1, 1)
    assert core.flow_events(cs[0], 90) == ([date(2025, 11, 1)], [date(2026, 8, 15)])


def test_customer_detail_is_zero_filled_to_as_of():
    d = core.customer_detail(_customers()["A"], AS_OF)
    assert [p["month"] for p in d["series"]][:3] == ["2024-01", "2024-02", "2024-03"]
    assert len(d["series"]) == 12 and d["series"][2]["revenue"] == 0.0
    assert d["series"][7]["margin_pct"] == -10.0 and d["months_active"] == ["2024-01", "2024-02", "2024-08"]
    assert len(d["spark_24m"]) == 24 and d["spark_24m"][-1] == 0.0


# ------------------------------------------------------------------ trends


def _by_period(rows):
    return {r["period"]: r for r in rows}


def test_monthly_flow_counts_confirmed_losses_only():
    t = _by_period(tr.trend(list(_customers().values()), AS_OF, 90, "month"))
    assert t["2024-01"]["new"] == 1 and t["2024-01"]["active"] == 1
    assert t["2024-02"]["lost"] == 1                                  # silence before August
    assert (t["2024-08"]["lost"], t["2024-08"]["reactivated"]) == (1, 1)
    assert t["2024-10"]["lost"] == 0                                  # C is at risk, not lost
    assert t["2024-03"]["base"] == 1 and t["2024-05"]["base"] == 0    # 50 vs 111 days quiet
    assert t["2024-12"]["base"] == 2 and t["2024-12"]["active"] == 1
    assert t["2024-08"]["margin_pct"] == -10.0


def test_quarter_grain_sums_flows_and_flags_partial():
    q = _by_period(tr.trend(list(_customers().values()), AS_OF, 90, "quarter"))
    assert (q["2024 Q1"]["new"], q["2024 Q1"]["lost"]) == (1, 1)
    assert (q["2024 Q4"]["new"], q["2024 Q4"]["active"], q["2024 Q4"]["base"]) == (2, 2, 2)
    assert q["2024 Q4"]["avg_monthly_active"] == 1.0 and not q["2024 Q4"]["partial"]
    mid = date(2024, 12, 30)
    q2 = _by_period(tr.trend(list(_customers(as_of=mid).values()), mid, 90, "quarter"))
    assert q2["2024 Q4"]["partial"]
    with pytest.raises(ValueError):
        tr.trend([], AS_OF, 90, "week")


def test_cohorts_and_retention():
    (row,) = tr.cohorts(list(_customers().values()), AS_OF)
    assert (row["cohort"], row["new"], row["base_now"], row["active_now"], row["lost"]) == (2024, 3, 2, 1, 1)
    assert row["retained_pct"] == 66.67
    assert row["retention"] == [{"year": 2024, "customers": 3, "pct": 100.0}]


def test_survival_censors_customers_still_in_the_base():
    s = tr.survival(list(_customers().values()), AS_OF)
    pts = {p["month"]: p for p in s["points"]}
    assert pts[7]["survival"] == 100.0 and pts[8]["survival"] == 0.0
    assert pts[1]["at_risk"] == 3 and pts[2]["at_risk"] == 2 and pts[8]["at_risk"] == 1
    assert s["median_months"] == 8


def test_lifespan_buckets_split_by_status():
    b = {x["bucket"]: x for x in tr.lifespan(list(_customers().values()), AS_OF)["buckets"]}
    assert b["1 month"]["at_risk"] == 1 and b["2–6 months"]["active"] == 1
    assert b["7–12 months"]["lost"] == 1


# ------------------------------------------------------------------ Excel loader


def _mv(order, ship, rev, sp="CORP", cust="RUANTRIA - Ruan Transport Corporation"):
    return {"Order": order, "Ship date": ship, "Customer": cust, "Salesperson": sp,
            "Total revenue": rev, "Carrier total pay": "100", "Margin $": "10"}


def test_movements_collapse_to_orders():
    orders = {o.order_id: o for o in loader.collapse_movements([
        _mv("0033280", "2016-01-05", "39.42"),
        _mv("0033280", "2016-01-04", "1105.58"),
        _mv("0033281", "2016-01-04", "", sp="TEAM-DFW"),
        _mv("0033282", datetime(2016, 1, 4, 0, 0), 5.0, sp="", cust="OILTEXTX - Oiltex Corp LLC"),
        _mv("", "2016-01-04", "1"),
    ])}
    o = orders["0033280"]
    assert (o.ship_date, round(o.revenue, 2), o.movements, o.margin) == (date(2016, 1, 4), 1145.0, 2, 20.0)
    assert (o.customer_id, o.customer_name, o.division) == ("RUANTRIA", "Ruan Transport Corporation", "CORP")
    assert orders["0033281"].division == "DFW" and orders["0033281"].revenue == 0.0
    assert orders["0033282"].division == "CORP" and orders["0033282"].ship_date == date(2016, 1, 4)
    assert len(orders) == 3
    assert o.record()[0] == store.COMPANY_ID and o.record()[-1] == "excel"


def test_loader_refuses_the_wrong_sheet():
    with pytest.raises(SystemExit):
        list(loader._dicts(["Month", "Customer"], [["2016 M01", "X"]]))


# ------------------------------------------------------------------ store / sync


def test_v4_sql_applies_the_dfw_marker_rule():
    assert "TM4" in store.V4_ORDERS_SQL and "TEAM-DFW" in store.V4_ORDERS_SQL
    where = store.V4_ORDERS_SQL.split("\n WHERE v4.company_id", 1)[1]
    assert "TRIM(v4.company_id)" not in where and "TRIM(v4.team_id)" not in where   # sargable (pad variants)
    assert where.startswith(" = ANY($1::text[])")
    assert store.division_of("TEAM-DFW") == "DFW" and store.division_of("TEAM3") == "CORP"
    assert store.division_of("TEAM5   ") == "CORP"
    assert store.division_of("TEAM9") == "OTHER" and store.division_of(None) == "OTHER"
    assert "TRIM(v4.customer_id) <> ''" in store.V4_ORDERS_SQL
    rec = store.v4_records([{"company_id": "TMS3", "order_id": "1", "ship_date": date(2026, 9, 2),
                             "customer_id": "C", "customer_name": "N", "division_team": "TEAM-DFW",
                             "revenue": 1, "carrier_pay": 0, "margin": 1}])
    assert rec == [("TMS3", "1", date(2026, 9, 2), "C", "N", "DFW", 1, 0, 1)]
    assert len(rec[0]) == len(store.STAGE_COLUMNS)


def test_v4_mirror_reads_tms_and_tms3_as_attrition_to_ops_does():
    """Iris 2026-12-02: Coppel / Intl Paper MX / Nissan (TMS3) were missing."""
    from app.routers import sales_attrition_to_ops as att

    assert set(store.COMPANIES) == set(att.COMPANIES) == {"TMS", "TMS3"}
    assert store.V4_FROM == date(2020, 12, 1) and store.EXCEL_UNTIL == date(2021, 1, 1)


def test_effective_view_is_v4_from_2021_and_the_workbook_before():
    v = store.EFFECTIVE_VIEW_DDL
    assert v.count("UNION ALL") == 2
    assert "e.ship_date < DATE '2021-01-01'" in v
    # a workbook order v4 also holds counts once, from v4
    assert "WHERE x.company_id = e.company_id AND x.order_id = e.order_id" in v
    # the legacy branch only while the mirror is empty — never both families
    assert v.count("NOT EXISTS (SELECT 1 FROM customer_lifespan_v4_orders)") == 1
    assert v.count("AND EXISTS (SELECT 1 FROM customer_lifespan_v4_orders)") == 1
    for alias in ("v", "e", "l"):
        assert f"UPPER(COALESCE({alias}.customer_name, '')) NOT LIKE '%UNILINK%'" in v
        assert f"UPPER(COALESCE({alias}.customer_name, '')) NOT LIKE '%OILTEX%'" in v
    assert store.DDL[-1] == store.EFFECTIVE_VIEW_DDL            # after both tables exist


def test_every_read_goes_through_the_effective_view():
    from app.services import customer_lifespan_board as board

    for sql in (core.CUSTOMER_MONTHS_SQL, core.CUSTOMER_MONTHS_RANGE_SQL, board.RECENT_SQL, rt.SOURCES_SQL):
        assert "FROM customer_lifespan_effective" in sql
        assert "customer_lifespan_orders" not in sql


def test_a_load_is_an_order_with_revenue():
    """Attrition to OPs counts COUNT(id) FILTER (total_charge <> 0); GM C/O CTSI had 1,418 $0 orders."""
    from app.services import customer_lifespan_board as board

    for sql in (core.CUSTOMER_MONTHS_SQL, core.CUSTOMER_MONTHS_RANGE_SQL):
        assert "COUNT(*) FILTER (WHERE revenue <> 0)::int              AS loads" in sql
        assert "MAX(ship_date)" in sql and "SUM(margin)" in sql       # activity + margin keep $0 orders
    assert "ship_date > $1::date - 30 AND revenue <> 0" in board.RECENT_SQL
    assert "ship_date <= $1::date - 30 AND revenue <> 0" in board.RECENT_SQL


def test_upsert_writes_only_changed_rows_and_delete_removes_gone_orders():
    assert "ON CONFLICT (company_id, order_id) DO UPDATE" in store.UPSERT_V4_SQL
    assert "IS DISTINCT FROM" in store.UPSERT_V4_SQL
    assert "FROM pg_temp.customer_lifespan_v4_stage" in store.UPSERT_V4_SQL
    assert "NOT EXISTS (SELECT 1 FROM pg_temp.customer_lifespan_v4_stage" in store.DELETE_GONE_V4_SQL
    assert store._rowcount("INSERT 0 12") == 12 and store._rowcount("DELETE 3") == 3
    assert store._rowcount(None) == 0


def test_reconciliation_keeps_the_page_shape():
    r = store.reconciliation({"excel_orders": 10, "matched": 8, "excel_revenue": 100.4,
                              "datalake_revenue": 100.0, "off_over_1usd": 1, "month_moved": 2,
                              "missing_sample": ["3", "4"], "gap_orders": 5, "gap_revenue": 20.0})
    assert r["window"] == ["2021-01-01", "2026-08-31"]
    assert (r["excel_orders"], r["matched"], r["missing_in_datalake"], r["voided_in_datalake"]) == (10, 8, 2, 0)
    assert r["revenue_diff"] == -0.4 and r["missing_sample"] == ["3", "4"]
    assert (r["orders_revenue_off_over_1usd"], r["orders_ship_month_moved"]) == (1, 2)
    assert (r["gap_fill_orders"], r["gap_fill_revenue"]) == (5, 20.0)


def test_freshness_never_shows_the_raw_exception():
    row = {"status": "failed", "started_at": None, "finished_at": None, "v4_rows": None,
           "gap_fills": None, "v4_last_write": None,
           "error": "UndefinedTableError: relation spaceqlik_gold_ro.x does not exist"}
    assert rt._public_sync(row)["error"] == "sync error — details in the server log"
    assert rt._public_sync({**row, "error": "RuntimeError: budget_report_v4 is stale"})["error"] == (
        "the datalake stopped updating")
    assert rt._public_sync({**row, "error": None})["error"] is None
    assert rt._public_sync(None) is None


class _Tx:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _HubConn:
    def __init__(self, hub):
        self.hub = hub

    def transaction(self):
        self.hub.calls.append(("tx-begin", "", ()))
        return self.hub.tx

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, sql, *p, timeout=None):
        self.hub.calls.append(("conn", sql, p))
        if sql in (store.UPSERT_V4_SQL, store.DELETE_GONE_V4_SQL):
            assert timeout == store.MERGE_TIMEOUT
        if sql == self.hub.fail_on:
            raise RuntimeError("boom")
        return {store.UPSERT_V4_SQL: "INSERT 0 7",
                store.DELETE_GONE_V4_SQL: f"DELETE {self.hub.removed}"}.get(sql, "OK")

    async def fetchval(self, sql, *p):
        self.hub.calls.append(("conn", sql, p))
        if sql == store.TRY_LOCK_SQL:
            return self.hub.lock_free
        if sql == store.LOG_START_SQL:
            return 42
        assert sql == store.COUNT_V4_SQL
        return self.hub.stored

    async def fetchrow(self, sql, *p):
        assert sql == store.RECON_SQL and p == (store.EXCEL_UNTIL, store.EXCEL_LAST_SHIP)
        if self.hub.recon_fails:
            raise RuntimeError("recon down")
        return {"excel_orders": 3, "matched": 3, "excel_revenue": 1.0, "datalake_revenue": 1.0,
                "off_over_1usd": 0, "month_moved": 0, "missing_sample": [], "gap_orders": 1,
                "gap_revenue": 9.0}

    async def copy_records_to_table(self, table, *, records, columns):
        assert table == store.STAGE_TABLE and columns == store.STAGE_COLUMNS
        if self.hub.fail_on == "copy":
            raise RuntimeError("copy broke")
        self.hub.copied.append(len(records))


class _RecTx:
    def __init__(self):
        self.rolled_back = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, *exc):
        self.rolled_back = exc_type is not None
        return False


class _Hub:
    def __init__(self, stored=0, removed=2, lock_free=True, fail_on=None, recon_fails=False):
        self.calls, self.stored, self.copied = [], stored, []
        self.removed, self.lock_free, self.fail_on, self.recon_fails = removed, lock_free, fail_on, recon_fails
        self.tx = _RecTx()

    def acquire(self):
        return _HubConn(self)

    def sql(self, kind=None):
        return [sql for k, sql, _ in self.calls if kind is None or k == kind]

    def params(self, sql):
        return [p for _, s, p in self.calls if s == sql]


class _Cursor:
    def __init__(self, rows, size):
        self.rows, self.size = list(rows), size

    async def fetch(self, n):
        assert n == store.CHUNK_ROWS
        out, self.rows = self.rows[:self.size], self.rows[self.size:]
        return out


class _GoldConn:
    def __init__(self, gold):
        self.gold = gold

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def transaction(self, readonly=False):
        assert readonly is True
        return _Tx()

    async def cursor(self, sql, *p):
        assert sql == store.V4_ORDERS_SQL
        self.gold.calls.append((sql, p))
        return _Cursor(self.gold.rows, 2)


class _Gold:
    def __init__(self, last_write, rows):
        self.last_write, self.rows, self.calls = last_write, rows, []

    async def fetchval(self, sql, *p):
        assert sql == store.V4_FRESHNESS_SQL
        return self.last_write

    def acquire(self):
        return _GoldConn(self)


NOW = datetime(2026, 10, 29, 3, 30)
V4_ROW = {"company_id": "TMS ", "order_id": "7", "ship_date": date(2026, 9, 3), "customer_id": "C",
          "customer_name": "N", "division_team": "TEAM1", "revenue": 10, "carrier_pay": 5, "margin": 5}


@pytest.mark.asyncio
async def test_sync_stages_in_chunks_merges_in_one_transaction_and_logs_ok():
    hub = _Hub(stored=8)                                            # under the 200-row shrink floor
    gold = _Gold(NOW - timedelta(minutes=20), [V4_ROW] * 5)
    out = await store.sync_from_datalake(hub, gold, NOW)
    assert hub.copied == [2, 2, 1]                                  # chunked, never all at once
    assert out["v4_rows"] == 5 and (out["written"], out["removed"]) == (7, 2)
    seq = [sql for k, sql, _ in hub.calls if k in ("conn", "tx-begin")]
    assert seq[:2] == [store.TRY_LOCK_SQL, store.LOG_START_SQL]
    i = seq.index("")                                               # the merge transaction opens…
    assert seq[2:4] == [store.DROP_STAGE_SQL, store.STAGE_DDL]      # …only after the stage is full
    assert store.ANALYZE_STAGE_SQL in seq[:i]
    assert seq[i + 1:i + 3] == [store.UPSERT_V4_SQL, store.DELETE_GONE_V4_SQL]
    assert seq[-3:] == [store.DROP_STAGE_SQL, store.LOG_OK_SQL, store.UNLOCK_SQL]
    args = gold.calls[0][1]
    assert set(args[0]) == {"TMS", "TMS ", "TMS3"}
    assert args[1] == ["D", "P"] and args[2] == datetime(2020, 12, 1)
    assert "TEAM-DFW" in args[3] and "TEAM1   " in args[3]          # Attrition's team list, padded
    ok = hub.params(store.LOG_OK_SQL)
    assert ok and ok[0][0] == 42 and ok[0][3] == 1                  # gap fills from the check


@pytest.mark.asyncio
@pytest.mark.parametrize("last_write,stored,match", [
    (NOW - timedelta(hours=49), 0, "stale"),
    (None, 0, "stale"),
    (NOW - timedelta(minutes=5), 1000, "refusing to shrink"),
])
async def test_sync_refuses_and_records_the_failure(last_write, stored, match):
    hub = _Hub(stored=stored)
    with pytest.raises(RuntimeError, match=match):
        await store.sync_from_datalake(hub, _Gold(last_write, [V4_ROW]), NOW)
    failed = hub.params(store.LOG_FAILED_SQL)
    assert failed and failed[0][0] == 42
    assert store.UPSERT_V4_SQL not in hub.sql() and store.DELETE_GONE_V4_SQL not in hub.sql()
    assert hub.sql()[-1] == store.UNLOCK_SQL


@pytest.mark.asyncio
async def test_a_mass_delete_is_refused_and_rolled_back():
    """A partial gold reload with a fresh updated_dt must not wipe history (review 2026-12-02)."""
    hub = _Hub(stored=100_000, removed=40_000)
    with pytest.raises(RuntimeError, match="would remove 40000"):
        await store.sync_from_datalake(hub, _Gold(NOW, [V4_ROW] * 60_000), NOW)
    assert hub.tx.rolled_back is True and hub.params(store.LOG_FAILED_SQL)


@pytest.mark.asyncio
async def test_a_second_sync_skips_while_one_runs():
    hub = _Hub(lock_free=False)
    assert await store.sync_from_datalake(hub, _Gold(NOW, [V4_ROW]), NOW) == {"skipped": True}
    assert hub.sql() == [store.TRY_LOCK_SQL]                        # no log row, no unlock of a lock not held


@pytest.mark.asyncio
async def test_a_failed_copy_drops_the_stage_and_surfaces_the_real_error():
    hub = _Hub(fail_on="copy")
    with pytest.raises(RuntimeError, match="copy broke"):
        await store.sync_from_datalake(hub, _Gold(NOW, [V4_ROW]), NOW)
    assert store.DROP_STAGE_SQL in hub.sql()[3:] and hub.params(store.LOG_FAILED_SQL)


@pytest.mark.asyncio
async def test_a_failing_stage_drop_never_masks_the_error():
    hub = _Hub(fail_on=store.DROP_STAGE_SQL)
    with pytest.raises(RuntimeError, match="boom"):              # the FIRST drop, before staging
        await store.sync_from_datalake(hub, _Gold(NOW, [V4_ROW]), NOW)
    failed = hub.params(store.LOG_FAILED_SQL)
    assert failed and "boom" in failed[0][1]


@pytest.mark.asyncio
async def test_a_failed_workbook_check_keeps_the_sync_ok():
    hub = _Hub(recon_fails=True)
    out = await store.sync_from_datalake(hub, _Gold(NOW, [V4_ROW]), NOW)
    assert out["written"] == 7 and out["matched"] is None
    ok = hub.params(store.LOG_OK_SQL)
    assert ok and ok[0][3] is None and ok[0][5] == "null" and not hub.params(store.LOG_FAILED_SQL)


def test_team_scope_and_company_key_match_attrition_to_ops():
    from app.routers import sales_attrition_to_ops as att

    assert set(store.SALES_TEAMS) == set(att.ALL_TEAMS)
    assert "v4.team_id = ANY($4::text[])" in store.V4_ORDERS_SQL
    assert "rpad(TRIM(v4.company_id), 4)         AS company_id" in store.V4_ORDERS_SQL
    assert "LEFT JOIN customer_lifespan_v4_orders o" in store.UPSERT_V4_SQL


@pytest.mark.asyncio
async def test_sync_without_pools_raises():
    with pytest.raises(RuntimeError):
        await store.sync_from_datalake(None, None, NOW)


# ------------------------------------------------------------------ router


class _HubRead:
    def __init__(self, rows):
        self.rows, self.reads = rows, 0

    async def fetch(self, sql, *p):
        if sql == core.CUSTOMER_MONTHS_SQL:
            self.reads += 1
            return self.rows
        assert sql in (sc.TEAMS_SQL, sc.OWNERS_SQL), sql[:60]
        return []

    async def fetchval(self, sql, *p):
        assert sql == sc.OWNERS_EVER_OK_SQL
        return False


class _Req:
    def __init__(self, pool):
        self.app = type("A", (), {"state": type("S", (), {"pool": pool})()})()


@pytest.fixture(autouse=True)
def _fresh_cache():
    rt.invalidate_cache()
    yield
    rt.invalidate_cache()


ALL = rt.Filters(range_key="all")


@pytest.mark.asyncio
async def test_endpoints_share_one_cached_read_and_report_as_of():
    pool = _HubRead(ROWS)
    body = await rt.summary_view(_Req(pool), rt.Division.all, 90, ALL, USER)
    assert body["meta"]["division"] == "all" and body["meta"]["window_days"] == 90
    assert body["meta"]["as_of"] == "2024-12-30" and body["meta"]["data_as_of"] == "2024-12-30"
    assert body["data"]["base"] == 2
    cust = await rt.customers_view(_Req(pool), rt.Division.dfw, 90, ALL, USER)
    assert {r["customer_id"] for r in cust["data"]} == {"B", "C"}
    trend = await rt.trend_view(_Req(pool), rt.Division.corp, 90, "year", ALL, USER)
    assert trend["data"][0]["period"] == "2024"
    assert pool.reads == 1


@pytest.mark.asyncio
async def test_bad_window_grain_customer_and_empty_table():
    pool = _HubRead(ROWS)
    with pytest.raises(HTTPException) as e:
        await rt.summary_view(_Req(pool), rt.Division.all, 45, ALL, USER)
    assert e.value.status_code == 422
    with pytest.raises(HTTPException) as e:
        await rt.trend_view(_Req(pool), rt.Division.all, 90, "week", ALL, USER)
    assert e.value.status_code == 422
    with pytest.raises(HTTPException) as e:
        await rt.customer_view(_Req(pool), rt.Division.corp, "C", 90, ALL, USER)
    assert e.value.status_code == 404
    rt.invalidate_cache()
    with pytest.raises(HTTPException) as e:
        await rt.summary_view(_Req(_HubRead([])), rt.Division.all, 90, ALL, USER)
    assert e.value.status_code == 503


def test_division_is_a_required_path_segment():
    from app.main import app

    paths = {r.path for r in app.routes if getattr(r, "path", "").startswith("/api/custom/customer-lifespan")}
    assert paths == {
        "/api/custom/customer-lifespan/freshness",
        "/api/custom/customer-lifespan/{division}/filters",
        "/api/custom/customer-lifespan/{division}/summary",
        "/api/custom/customer-lifespan/{division}/board",
        "/api/custom/customer-lifespan/{division}/flow-customers",
        "/api/custom/customer-lifespan/{division}/trend",
        "/api/custom/customer-lifespan/{division}/cohorts",
        "/api/custom/customer-lifespan/{division}/lifespan",
        "/api/custom/customer-lifespan/{division}/customers",
        "/api/custom/customer-lifespan/{division}/customers/{customer_id}",
    }


# ------------------------------------------------------------------ wiring


def test_four_place_mirror_and_roles():
    from app.services.seed import CUSTOM_REPORTS

    entry = next(r for r in CUSTOM_REPORTS if r["key"] == rt.REPORT_KEY)
    assert entry["title"] == "Customer Lifespan"
    for role in ("Executive", "admin", "Sales", "Operations", "CORP", "DFW", "CEO"):
        assert role in entry["roles"]
    icons = (ROOT / "frontend/components/ReportIcons.tsx").read_text()
    assert '"Customer Lifespan":' in icons
    page = (ROOT / "frontend/app/reports/customer-lifespan/page.tsx").read_text()
    assert 'reportKey="customer-lifespan"' in page
    src = (ROOT / "backend/app/routers/customer_lifespan.py").read_text()
    # /freshness + the one shared dependency every /{division}/ route takes.
    assert src.count("require_report_access(REPORT_KEY)") == 2
    assert src.count("_user: dict = _ACCESS") == 9


def test_job_is_scheduled_and_on_the_roster():
    src = (ROOT / "backend/app/main.py").read_text()
    assert 'id="hourly_customer_lifespan_sync"' in src and "daily_customer_lifespan_sync" not in src
    job = src.split('id="hourly_customer_lifespan_sync"', 1)[0].rsplit("scheduler.add_job(", 1)[1]
    assert 'CronTrigger(minute=35, timezone="America/Chicago")' in job
    roster = src.split("EXPECTED_JOBS = {", 1)[1].split("}", 1)[0]
    assert '"hourly_customer_lifespan_sync":' in roster
    catchup = src.split("async def _startup_customer_lifespan_catchup", 1)[1].split("\nasync def ", 1)[0]
    assert "timedelta(hours=2)" in catchup
    body = src.split("async def _scheduled_customer_lifespan_sync", 1)[1].split("\nasync def ", 1)[0]
    assert "raise" in body and "invalidate_cache()" in body


# ------------------------------------------------------------------ live (opt-in)


@pytest.mark.asyncio
@pytest.mark.skipif(not os.getenv("SAVINGS_DATABASE_URL"), reason="live gold datalake not configured")
async def test_live_gold_statements_parse():
    import asyncpg

    conn = await asyncpg.connect(os.environ["SAVINGS_DATABASE_URL"], ssl="require")
    try:
        await conn.execute(f"EXPLAIN {store.V4_ORDERS_SQL}".replace("$3", "'2026-07-01'::timestamp")
                           .replace("$1::text[]", "ARRAY['TMS ']").replace("$2::text[]", "ARRAY['D']"))
        assert await conn.fetchval(store.V4_FRESHNESS_SQL) is not None
    finally:
        await conn.close()


def test_workbook_check_never_uses_not_in():
    """Live replay 2026-12-02: ``NOT IN (subquery)`` over 207k orders ran > 9 minutes."""
    assert "NOT IN (" not in store.RECON_SQL.upper()
    assert store.RECON_SQL.count("NOT EXISTS") == 2


def test_page_says_where_the_rows_come_from():
    bar = (ROOT / "frontend/app/reports/customer-lifespan/DataSourcesBar.tsx").read_text()
    assert "same orders as Sales – Attrition to OPs" in bar and "TMS + TMS3" in bar
    assert "every hour" in bar and "03:30" not in bar
    page = (ROOT / "frontend/app/reports/customer-lifespan/page.tsx").read_text()
    assert "TMS + TMS3 · since 2016" in page
