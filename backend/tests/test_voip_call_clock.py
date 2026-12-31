"""VoIP Calls Logs — every call is read on the Chicago clock (2026-12-31).

``vonage_gld_by_user.start``/``end`` were Chicago time until July 2025 and are
UTC since; 2-16 July 2025 holds both. The report read them all as Chicago time,
so calls showed 5-6 h late and evening calls fell on the next day.
"""

from __future__ import annotations

import re
from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routers import voip_calls as v
from app.routers.deps import require_user

START, END = v._local_clock("start"), v._local_clock('"end"')


class Pool:
    def __init__(self):
        self.sql: list[str] = []

    async def fetch(self, sql, *params):
        self.sql.append(sql)
        return []

    async def fetchrow(self, sql, *params):
        self.sql.append(sql)

    async def fetchval(self, sql, *params):
        self.sql.append(sql)
        return 0


@pytest.fixture
def pool(monkeypatch):
    p = Pool()
    v._TREND_CACHE.clear()
    monkeypatch.setattr(v, "get_datalake_gold_pool", lambda request: p)
    yield p
    v._TREND_CACHE.clear()


@pytest.fixture
def client(pool):
    app = FastAPI()
    app.include_router(v.router, prefix="/api")
    app.dependency_overrides[require_user] = lambda: {"email": "t@x.com"}
    return TestClient(app)


def test_the_clock_is_decided_per_row_not_by_a_date():
    """Two loaders overlapped in July 2025: no cutoff date separates them."""
    assert "start_time = (start - INTERVAL '6 hours')::time" in START
    assert "(start AT TIME ZONE 'UTC') AT TIME ZONE 'America/Chicago'" in START
    assert "ELSE start END" in START
    assert "2025" not in START


@pytest.mark.parametrize(
    "panel", ["summary", "by-direction", "trend-daily", "by-hour", "heatmap", "top-users", "detail"]
)
def test_every_panel_bounds_the_day_on_the_chicago_clock(client, pool, panel):
    assert client.get(f"/api/custom/voip-calls/{panel}").status_code == 200
    assert pool.sql
    for sql in pool.sql:
        assert f"{START} >= $1::timestamp" in sql
        assert f"{START} < $2::timestamp" in sql
        # the raw range keeps the index usable and must reach 6 h past midnight
        assert "start >= $1::timestamp" in sql
        assert "start < $2::timestamp + INTERVAL '6 hours'" in sql


@pytest.mark.parametrize("panel", ["trend-daily", "by-hour", "heatmap", "detail"])
def test_no_bucket_or_column_uses_the_raw_clock(client, pool, panel):
    client.get(f"/api/custom/voip-calls/{panel}")
    rest = pool.sql[0].replace(START, "LOCAL").replace(END, "LOCAL_END")
    assert "LOCAL" in rest.split("FROM public.vonage_gld_by_user")[0]
    assert not re.search(r"start::date|FROM start\)|^\s+start,|ORDER BY start\b", rest, re.M)


def test_detail_shows_and_sorts_the_chicago_clock(client, pool):
    for sort in ("start_desc", "start_asc", "user_asc"):
        pool.sql.clear()
        client.get("/api/custom/voip-calls/detail", params={"sort": sort})
        assert f"{START} AS start_local" in pool.sql[0]
        assert f"{END} AS end_local" in pool.sql[0]
        assert "start_local" in pool.sql[0].split("ORDER BY")[1]


def test_detail_response_keeps_its_field_names(client, pool, monkeypatch):
    row = dict(call_id="1", type="INBOUND", identif="", call_details="", username="A", duration_min=1,
               start_local=datetime(2026, 12, 31, 15, 13), end_local=datetime(2026, 12, 31, 15, 14))

    async def fetch(sql, *params):
        return [row]

    monkeypatch.setattr(pool, "fetch", fetch)
    data = client.get("/api/custom/voip-calls/detail").json()["data"][0]
    assert (data["start"], data["end"]) == ("2026-12-31T15:13:00", "2026-12-31T15:14:00")


# --- calls stored twice, 2-16 July 2025 (both loaders wrote them) -------------

PANELS = ["summary", "by-direction", "trend-daily", "by-hour", "heatmap", "top-users", "detail"]


def _july(client, panel, start, end):
    params = {"range": "custom", "start_date": start, "end_date": end}
    assert client.get(f"/api/custom/voip-calls/{panel}", params=params).status_code == 200


@pytest.mark.parametrize("panel", PANELS)
def test_a_call_stored_twice_is_counted_once_on_every_panel(client, pool, panel):
    _july(client, panel, "2025-07-10", "2025-07-10")
    for sql in pool.sql:
        assert v.NOT_SECOND_COPY in sql


def test_the_second_copy_is_the_same_id_at_the_same_chicago_time():
    """Same id alone is not enough, and only the UTC copy may be dropped, or a
    pair would lose both rows."""
    sql = v.NOT_SECOND_COPY
    assert sql.startswith("NOT (start_time = (start - INTERVAL '6 hours')::time AND EXISTS")
    assert "twin.id = vonage_gld_by_user.id" in sql
    assert (
        "twin.start = (vonage_gld_by_user.start AT TIME ZONE 'UTC') AT TIME ZONE 'America/Chicago'" in sql
    )


@pytest.mark.parametrize(
    "start,end,applies",
    [
        ("2025-06-01", "2025-07-01", False),
        ("2025-06-01", "2025-07-02", True),
        ("2025-07-16", "2025-08-31", True),
        ("2025-07-17", "2025-08-31", False),
        ("2025-01-01", "2026-06-30", True),
        ("2026-01-01", "2026-06-30", False),
    ],
)
def test_the_lookup_runs_only_when_the_window_touches_the_overlap(client, pool, start, end, applies):
    _july(client, "summary", start, end)
    assert (v.NOT_SECOND_COPY in pool.sql[0]) is applies
