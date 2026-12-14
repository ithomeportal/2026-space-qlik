"""DFW Podium Top — Bookers group + 3 names ("space -- DFW Podium Set Updates.pdf", 2026-12-04).

The roster is matched by SQL: both the first- and the last-name token must be
SUBSTRINGS of the normalised ``posted_by_name``. These tests replay that rule in
Python against the spellings McLeod actually holds (measured 2026-12-04 on
``mcleod_gld_order_post_hist`` 'Rate Conf Received' rows, TEAM-DFW).
"""

from __future__ import annotations

import re

from app.routers import podium_top as pt


def _norm(posted_by: str) -> str:
    """Python twin of ``_NORM_POSTED_BY`` (lower, unaccent, letters only)."""
    table = str.maketrans(pt._ACCENTS_FROM, pt._ACCENTS_TO)
    return re.sub(r"[^a-z]", "", posted_by.lower().translate(table))


def _matches(posted_by: str) -> list[tuple[str, str]]:
    n = _norm(posted_by)
    return [(f, l) for f, l in pt._BOOKER_TOKEN_PAIRS if f in n and l in n]


def test_the_three_new_bookers_are_on_the_roster():
    assert "Andrea Tello" in pt.BOOKER_NAMES
    assert "Miguel Silva" in pt.BOOKER_NAMES
    assert any(n.endswith("Derflingher") for n in pt.BOOKER_NAMES)
    assert len(pt.BOOKER_NAMES) == 18  # +Carlos Padilla 2026-12-14


def test_both_mcleod_spellings_of_kraufeer_match():
    # ≤ 2026-10-13 rows carry the PDF spelling, current rows drop the "G".
    assert _matches("KRAUFEERG DERFLINGHER") == [("kraufeer", "derflingher")]
    assert _matches("KRAUFEER DERFLINGHER") == [("kraufeer", "derflingher")]


def test_live_spellings_of_the_new_names_match():
    assert _matches("ANDREA TELLO") == [("andrea", "tello")]
    assert _matches("MIGUEL SILVA") == [("miguel", "silva")]


def test_new_tokens_do_not_capture_neighbours():
    # "miguel" ⊂ "sanmiguel" and "andre" ⊂ "andres": the last token keeps
    # Andres Sanmiguel matched ONLY as himself.
    assert _matches("ANDRES SANMIGUEL") == [("andres", "sanmiguel")]
    assert _matches("ARMANDO CALVILLO") == []
