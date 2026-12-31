"""VoIP Calls Logs — Division filter (request 2026-12-31).

Division comes from the Time-off department: "Operations (DFW)" -> DFW,
"Operations" -> CORP. The call log only carries a display name, so what these
tests protect is the NAME MATCH and the three-way partition of the calls.
"""

from __future__ import annotations

import pathlib
import re
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import voip_division as vd
from app.routers import voip_calls
from app.routers.deps import require_user

PANELS = ("summary", "by-direction", "trend-daily", "by-hour", "heatmap", "top-users", "detail")


def person(name, department, email="", first=None, last=None):
    return {"name": name, "firstName": first, "lastName": last, "email": email, "department": department}


PEOPLE = [
    person("Juan Reyna", "Operations (DFW)", "jreyna@x.com"),
    person("Paula González", "Operations", "pgonzalezg@x.com"),
    person("Roberto Carlos Barcenas Rivera", "Operations (DFW)", "rb@x.com", "Roberto Carlos", "Barcenas Rivera"),
    person("Ruben Rodriguez", "Operations ", "rrodriguez@x.com"),
    person("Jose Vargas", "Operations", "jvargas@x.com"),
    person("Luis Angel Ramirez", "Pricing", "luisangel@x.com"),
    person("Maria Elena Lopez", "Operations", "ml1@x.com"),
    person("Maria Fernanda Lopez", "Operations (DFW)", "ml2@x.com"),
    person("Ana Ruiz", "Operations", "ar1@x.com"),
    person("Ana Ruiz", "Operations (DFW)", "ar2@x.com"),
]


@pytest.mark.parametrize(
    "department,expected",
    [
        ("Operations (DFW)", "DFW"),
        ("Operations", "CORP"),
        ("Operations ", "CORP"),
        ("DFW Presidency", None),
        ("Corp Sales", None),
        ("", None),
        (None, None),
    ],
)
def test_department_rule_is_exact(department, expected):
    assert vd.division_of(department) == expected


@pytest.mark.parametrize(
    "username,email,expected",
    [
        ("Juan Reyna", None, "DFW"),
        ("JUAN REYNA ", None, "DFW"),
        ("Paula Gonzalez", None, "CORP"),  # accent
        ("Roberto Barcenas", None, "DFW"),  # short form of the legal name
        ("Luis Ruben Rodriguez", "RRodriguez@x.com", "CORP"),  # email only
        ("Luis Ramirez", "luisangel@x.com", None),  # Pricing is neither
        ("VARGAS JOSE", None, None),  # outside caller ID, reversed name
        ("Rodriguez", None, None),  # one shared surname is not a match
        ("Maria Lopez", None, None),  # two people, two divisions
        ("Ana Ruiz", None, None),  # exact homonyms, two divisions
        ("Ana Ruiz", "ar1@x.com", "CORP"),  # ...which the email separates
        ("Ana Ruiz", "AR2@x.com", "DFW"),
        ("Maria Lopez", "ml2@x.com", "DFW"),
        ("ROBERTO CARLOS", None, None),  # two given names, no surname
        ("WIRELESS CALLER", None, None),
        ("1047", None, None),
        ("", None, None),
        (None, None, None),
    ],
)
def test_resolve(username, email, expected):
    assert vd.build_resolver(PEOPLE)(username, email) == expected


class FakePool:
    def __init__(self, rows=(), error=None):
        self.rows, self.error, self.calls = list(rows), error, []

    async def fetch(self, sql, *params, timeout=None):
        self.calls.append((sql, params))
        if self.error:
            raise self.error
        return self.rows if ("FROM users" in sql or "GROUP BY username, email" in sql) else []

    async def fetchrow(self, sql, *params):
        self.calls.append((sql, params))
        return None

    async def fetchval(self, sql, *params):
        self.calls.append((sql, params))
        return 0


CALL_NAMES = [
    {"username": "Juan Reyna", "email": ""},
    {"username": "Paula Gonzalez", "email": ""},
    {"username": "WIRELESS CALLER", "email": None},
]


@pytest.fixture
def client(monkeypatch):
    vd.reset_cache()
    voip_calls._TREND_CACHE.clear()
    app = FastAPI()
    app.include_router(voip_calls.router, prefix="/api")
    app.dependency_overrides[require_user] = lambda: {"email": "t@x.com"}
    app.state.gold = FakePool(CALL_NAMES)
    app.state.timeoff_pool = FakePool(PEOPLE)
    monkeypatch.setattr(voip_calls, "get_datalake_gold_pool", lambda request: app.state.gold)
    yield TestClient(app)
    vd.reset_cache()
    voip_calls._TREND_CACHE.clear()


def panel_calls(client):
    return [c for c in client.app.state.gold.calls if "GROUP BY username, email" not in c[0]]


@pytest.mark.parametrize("panel", PANELS)
@pytest.mark.parametrize(
    "division,predicate,names",
    [
        ("DFW", "username = ANY(", ["Juan Reyna"]),
        ("corp", "username = ANY(", ["Paula Gonzalez"]),
        ("OTHER", "username <> ALL(", ["Juan Reyna", "Paula Gonzalez"]),
    ],
)
def test_every_panel_applies_the_division(client, panel, division, predicate, names):
    res = client.get(f"/api/custom/voip-calls/{panel}", params={"division": division})
    assert res.status_code == 200, res.text
    calls = panel_calls(client)
    assert calls
    for sql, params in calls:
        assert predicate in sql
        assert names in [p for p in params if isinstance(p, list)]
        # every placeholder is bound, none left over
        assert {int(n) for n in re.findall(r"\$(\d+)", sql)} == set(range(1, len(params) + 1))
        if division == "OTHER":
            assert "username IS NULL" in sql  # unnamed inbound calls must not vanish


@pytest.mark.parametrize("panel", PANELS)
def test_no_division_never_touches_time_off(client, panel):
    client.app.state.timeoff_pool = None
    for params in ({}, {"division": "ALL"}):
        assert client.get(f"/api/custom/voip-calls/{panel}", params=params).status_code == 200
    assert all("username = ANY" not in s and "<> ALL" not in s for s, _ in panel_calls(client))


@pytest.mark.parametrize("panel", PANELS)
def test_unknown_division_is_400(client, panel):
    assert client.get(f"/api/custom/voip-calls/{panel}", params={"division": "TM1"}).status_code == 400


@pytest.mark.parametrize("pool", [None, FakePool(error=OSError("down")), FakePool([])])
def test_time_off_down_is_503_not_unfiltered(client, pool):
    client.app.state.timeoff_pool = pool
    assert client.get("/api/custom/voip-calls/summary", params={"division": "DFW"}).status_code == 503
    assert panel_calls(client) == []


@pytest.mark.parametrize("names", [[], CALL_NAMES[:1], CALL_NAMES[2:]])
def test_an_empty_side_is_503_and_not_cached(client, names):
    client.app.state.gold.rows = names
    for division in ("CORP", "DFW", "OTHER"):
        res = client.get("/api/custom/voip-calls/summary", params={"division": division})
        assert res.status_code == 503
    assert vd._fresh() is None
    client.app.state.gold.rows = CALL_NAMES
    vd._failed_at = None  # FAILURE_TTL elapsed
    assert client.get("/api/custom/voip-calls/summary", params={"division": "DFW"}).status_code == 200


def test_queued_panels_share_one_failure(client):
    client.app.state.timeoff_pool = FakePool(error=OSError("down"))
    for panel in PANELS:
        assert client.get(f"/api/custom/voip-calls/{panel}", params={"division": "DFW"}).status_code == 503
    assert len(client.app.state.timeoff_pool.calls) == 1


def test_trend_cache_does_not_mix_divisions(client):
    url = "/api/custom/voip-calls/trend-daily"
    for division in ("DFW", "CORP", "OTHER", "ALL"):
        assert client.get(url, params={"division": division}).json()["meta"]["cached"] is False
    assert client.get(url, params={"division": "DFW"}).json()["meta"]["cached"] is True


def test_name_map_is_loaded_once_per_ttl(client):
    for panel in PANELS:
        client.get(f"/api/custom/voip-calls/{panel}", params={"division": "DFW"})
    assert len(client.app.state.timeoff_pool.calls) == 1


def test_name_scan_is_bounded_by_the_history_floor(client):
    client.get("/api/custom/voip-calls/summary", params={"division": "DFW"})
    scan = [c for c in client.app.state.gold.calls if "GROUP BY username, email" in c[0]]
    assert scan[0][1] == (date(2025, 1, 1),)


def test_frontend_sends_and_resets_the_division():
    front = pathlib.Path(__file__).resolve().parents[2] / "frontend"
    api = (front / "lib/voip-calls-api.ts").read_text()
    page = (front / "app/reports/voip-calls-logs/page.tsx").read_text()
    assert 'q.set("division", f.division)' in api
    assert 'setDivision("ALL")' in page
    assert "[range, direction, division, search, startDate, endDate]" in page
    for key in ("ALL", "CORP", "DFW", "OTHER"):
        assert f'key: "{key}"' in page
