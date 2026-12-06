"""A retired report must leave NOTHING that opens a 404.

Funnel Augie Activities (#66) was retired 2026-12-06 (Augment contract ended
2026-12-05; owner: stop every Augie notification and report). Dropping it from
``CUSTOM_REPORTS`` alone would leave its seeded ``reports`` row live — a Home
tile, a search hit and a Favorites link to a page that no longer exists — so
``seed_custom_reports`` soft-deletes every ``RETIRED_REPORT_KEYS`` row on boot.
"""

from __future__ import annotations

import asyncio
import pathlib

import pytest

from app.main import app
from app.routers.ceo_cockpit import LINK_TILES, TILES
from app.services import seed
from app.services.ai_chat_tools import SECTION_ALLOWLIST

FRONTEND = pathlib.Path(__file__).resolve().parents[2] / "frontend"


class _Pool:
    """Records SQL; answers the UPDATE … RETURNING with ``returning`` rows."""

    def __init__(self, returning: list[dict] | None = None) -> None:
        self.calls: list[tuple[str, tuple]] = []
        self.returning = returning or []

    async def execute(self, sql: str, *args):
        self.calls.append((sql, args))
        return "OK"

    async def fetch(self, sql: str, *args):
        self.calls.append((sql, args))
        if "UPDATE reports" in sql:
            return self.returning
        return []

    async def fetchrow(self, sql: str, *args):
        self.calls.append((sql, args))
        return {"id": "00000000-0000-0000-0000-000000000000", "inserted": False}


def test_augie_funnel_is_retired_not_seeded() -> None:
    assert "augie-funnel" in seed.RETIRED_REPORT_KEYS
    assert "augie-funnel" not in {c["key"] for c in seed.CUSTOM_REPORTS}
    assert "Funnel Augie Activities" not in {c["title"] for c in seed.CUSTOM_REPORTS}


def test_retire_reports_soft_deletes_only_active_rows() -> None:
    pool = _Pool(returning=[{"custom_path": "/reports/augie-funnel"}])
    assert asyncio.run(seed.retire_reports(pool)) == ["/reports/augie-funnel"]
    (sql, args), = pool.calls
    assert "SET is_active = FALSE" in sql and "is_active = TRUE" in sql
    assert "DELETE" not in sql.upper(), "soft delete — keep the row, grants and history"
    assert args == (["/reports/augie-funnel"],)


def test_retire_reports_is_idempotent() -> None:
    assert asyncio.run(seed.retire_reports(_Pool(returning=[]))) == []


def test_a_key_both_seeded_and_retired_is_refused(monkeypatch) -> None:
    monkeypatch.setattr(seed, "RETIRED_REPORT_KEYS", (seed.CUSTOM_REPORTS[0]["key"],))
    with pytest.raises(ValueError, match="both seeded and retired"):
        asyncio.run(seed.retire_reports(_Pool()))


def test_every_boot_runs_the_retirement() -> None:
    pool = _Pool()
    asyncio.run(seed.seed_custom_reports(pool))
    assert any("SET is_active = FALSE" in sql for sql, _ in pool.calls)


def test_no_augie_funnel_route_is_served() -> None:
    paths = [getattr(r, "path", "") for r in app.routes]
    assert not [p for p in paths if "augie-funnel" in p]


def test_cockpit_has_no_augie_funnel_tile() -> None:
    assert "augie-funnel" not in {t.get("key") for t in [*TILES, *LINK_TILES]}


def test_ai_chat_no_longer_allowlists_the_funnel_section() -> None:
    assert "missing-info" not in SECTION_ALLOWLIST


def test_frontend_page_and_icon_are_gone() -> None:
    assert not (FRONTEND / "app/reports/augie-funnel").exists()
    assert not (FRONTEND / "lib/augie-funnel-api.ts").exists()
    assert "Funnel Augie Activities" not in (FRONTEND / "components/ReportIcons.tsx").read_text()
