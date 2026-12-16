"""/hold is the UNBILLED backlog; `over_days` = delivered more than N days ago (2026-12-16).

The CEO asked "how many shipments over 2 days from delivery we haven't billed, and how much
money": the assistant said no report tracks billing, because these sections were described
as "Orders on hold" (or, on the clones, not at all).
"""

from __future__ import annotations

import inspect

import pytest
from fastapi.routing import APIRoute

from tests.test_ops_portal_hold import _run


def _hold_routes():
    from app.main import app

    return [r for r in app.routes if isinstance(r, APIRoute) and r.path.endswith("/hold")
            and "ops-portal-overview" in r.path or isinstance(r, APIRoute) and r.path.endswith("ceo-executive-portal/{division}/hold")]


def test_without_the_filter_the_statement_is_unchanged():
    pool, resp = _run()
    assert "> $" not in pool.sql.split("WHERE")[-1]
    assert resp["meta"]["over_days"] is None


def test_over_days_filters_rows_and_the_uncapped_totals_alike():
    pool, resp = _run(over_days=2, limit=1)
    where = pool.sql.split("WHERE")[-1]
    assert "(CURRENT_DATE - win.dest_dep_ts::date) > $4" in where
    assert pool.params[3] == 2 and pool.params[-1] == 1
    assert "COUNT(*) OVER ()" in pool.sql, "totals are computed before LIMIT"
    assert resp["meta"]["over_days"] == 2


def test_every_portal_takes_the_filter_and_says_unbilled():
    routes = _hold_routes()
    assert len(routes) == 11, sorted(r.path for r in routes)
    for route in routes:
        assert "over_days" in {q.alias for q in route.dependant.query_params}, route.path
        first = (route.description or "").split("\n\n")[0].lower()
        assert "unbilled" in first and "over_days" in first, route.path


@pytest.mark.parametrize("module", ["ops_portal_overview_team", "ops_portal_overview_dfw",
                                    "ops_portal_overview_dfw_team", "ops_portal_overview_ceo"])
def test_every_delegator_forwards_it(module):
    import importlib

    assert "over_days=over_days" in inspect.getsource(importlib.import_module(f"app.routers.{module}"))
