"""ceo-executive range presets the AI chat tool advertises (today|wtd|mtd|qtd|ytd).

Before 2026-12-03 an unknown preset fell through to the WHOLE year, so "negative loads this
week" (range=wtd) answered with year-to-date totals (7,191 loads vs 39 MTD)."""

from datetime import date

import pytest
from app.routers import ceo_executive


@pytest.fixture
def today(monkeypatch):
    def _set(d):
        monkeypatch.setattr(ceo_executive, "cst_today", lambda: d)
    return _set


def test_today_is_one_day(today):
    today(date(2026, 12, 2))
    assert ceo_executive._resolve_range("today", None, None) == (date(2026, 12, 2), date(2026, 12, 2))


def test_wtd_starts_monday(today):
    today(date(2026, 12, 2))  # Wednesday
    assert ceo_executive._resolve_range("wtd", None, None) == (date(2026, 11, 30), date(2026, 12, 2))


def test_wtd_never_reaches_before_the_year(today):
    today(date(2026, 1, 2))  # Friday; Monday was 2025-12-29
    assert ceo_executive._resolve_range("wtd", None, None) == (date(2026, 1, 1), date(2026, 1, 2))


def test_qtd_starts_on_the_quarter(today):
    today(date(2026, 12, 2))
    assert ceo_executive._resolve_range("qtd", None, None) == (date(2026, 10, 1), date(2026, 12, 2))


@pytest.mark.parametrize("rng", ["mtd", "ytd", "full", "custom", None])
def test_existing_presets_unchanged(today, rng):
    today(date(2026, 12, 2))
    expected = {"mtd": (date(2026, 12, 1), date(2026, 12, 2)), "ytd": (date(2026, 1, 1), date(2026, 12, 2)),
                "full": (date(2026, 1, 1), date(2026, 12, 31)), None: (date(2026, 1, 1), date(2026, 12, 31))}
    if rng == "custom":
        assert ceo_executive._resolve_range("custom", date(2026, 3, 1), date(2026, 3, 31)) == (
            date(2026, 3, 1), date(2026, 3, 31))
    else:
        assert ceo_executive._resolve_range(rng, None, None) == expected[rng]
