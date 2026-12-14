"""DFW Podium Top — Bookers group + Carlos Padilla ("space -- DFW Podium Set Updates.pdf", 2026-12-14).

Spelling measured 2026-12-14 on ``mcleod_gld_order_post_hist`` 'Rate Conf Received'
rows (TEAM-DFW): only "CARLOS PADILLA" exists; the other DFW Carloses are
TORRES and GARCIA, who must NOT be captured (SPEC-CODE-RULES §163).
"""

from __future__ import annotations

import re

from app.routers import podium_top as pt


def _matches(posted_by: str) -> list[tuple[str, str]]:
    table = str.maketrans(pt._ACCENTS_FROM, pt._ACCENTS_TO)
    n = re.sub(r"[^a-z]", "", posted_by.lower().translate(table))
    return [(f, l) for f, l in pt._BOOKER_TOKEN_PAIRS if f in n and l in n]


def test_carlos_padilla_is_on_the_roster():
    assert "Carlos Padilla" in pt.BOOKER_NAMES
    assert len(pt.BOOKER_NAMES) == len(set(pt.BOOKER_NAMES)) == 18


def test_live_spelling_matches():
    assert _matches("CARLOS PADILLA") == [("carlos", "padilla")]
    assert _matches("  Carlos Padilla ") == [("carlos", "padilla")]


def test_other_dfw_carloses_are_not_captured():
    assert _matches("CARLOS TORRES") == []
    assert _matches("CARLOS GARCIA") == []
