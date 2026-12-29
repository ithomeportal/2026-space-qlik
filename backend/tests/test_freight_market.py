"""Freight Market Intelligence (2026-12-28). Offline.

Pinned: a dead, empty or unknown-version source is a 503 and never an empty report; a
missed Monday is flagged stale; the route is gated and read-only; the 4-place mirror; the
seed roles stay narrow (the report shows company margin).
"""
from __future__ import annotations

import asyncio
import inspect
import json
import types
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.routers import freight_market as fm

ROOT = Path(__file__).resolve().parents[2]


class _Pool:
    def __init__(self, row=None, fail=False):
        self.row, self.fail = row, fail

    async def fetchrow(self, sql):
        if self.fail:
            raise ConnectionError("down")
        return self.row


def _req(pool):
    return types.SimpleNamespace(app=types.SimpleNamespace(state=types.SimpleNamespace(automations_pool=pool)))


def _row(**o):
    return {"week_start": date(2026, 12, 28), "schema_version": 1, "payload": json.dumps({"week_start": "2026-12-28"}),
            "updated_at": datetime(2026, 12, 28, 16, tzinfo=timezone.utc), **o}


def _get(pool):
    return asyncio.run(fm.summary(_req(pool), _user={}))["data"]


@pytest.mark.parametrize("payload", [json.dumps({"chips": [1]}), {"chips": [1]}])
def test_payload_as_text_or_object(payload, monkeypatch):
    monkeypatch.setattr(fm, "cst_today", lambda: date(2026, 12, 29))
    d = _get(_Pool(_row(payload=payload)))
    assert d["chips"] == [1] and d["stale"] is False and d["stored_at"].startswith("2026-12-28")


@pytest.mark.parametrize("today,stale", [(date(2027, 1, 5), False), (date(2027, 1, 6), True)])
def test_a_missed_monday_is_flagged(today, stale, monkeypatch):
    monkeypatch.setattr(fm, "cst_today", lambda: today)
    assert _get(_Pool(_row()))["stale"] is stale


@pytest.mark.parametrize("pool", [None, _Pool(fail=True), _Pool(None), _Pool(_row(schema_version=2))])
def test_no_data_is_503_never_an_empty_report(pool):
    with pytest.raises(HTTPException) as e:
        _get(pool)
    assert e.value.status_code == 503


def test_route_is_read_only_and_gated():
    from app.main import app

    routes = [r for r in app.routes if getattr(r, "path", "").startswith("/api/custom/freight-market")]
    assert [(r.path, r.methods) for r in routes] == [("/api/custom/freight-market/summary", {"GET"})]
    assert inspect.signature(fm.summary).parameters["_user"].default is fm._ACCESS
    assert "_ACCESS = Depends(require_report_access(REPORT_KEY))" in inspect.getsource(fm)


def test_four_place_mirror_and_narrow_roles():
    from app.services.seed import CUSTOM_REPORTS

    entry = next(r for r in CUSTOM_REPORTS if r["key"] == fm.REPORT_KEY)
    assert set(entry["roles"]) == {"CEO", "admin", "Freight Market Readers"}
    assert f'"{entry["title"]}":' in (ROOT / "frontend/components/ReportIcons.tsx").read_text()
    assert 'reportKey="freight-market"' in (ROOT / "frontend/app/reports/freight-market/page.tsx").read_text()
    migration = (ROOT / "backend/migrations/2026_12_28_freight_market_readers.sql").read_text()
    assert "'Freight Market Readers'" in migration
