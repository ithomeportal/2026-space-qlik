"""AI chat — "no such customer" is checked before it is said (2026-12-16).

CEO Executive filters by ONE exact, case-sensitive name and answers an unknown one with zero
rows. The assistant read that as a fact twice: CTC "had no November activity" (it had 304
loads) and "no customer containing RYDER exists" (GM C/O CTSI is id RYDERMI). These pure
helpers decide when a read found nothing for a name, so the tool layer can attach the
portal's close matches (`/customer-search`, same report gate) to the result.
"""

from __future__ import annotations

from typing import Any

REPORT_KEY = "ceo-executive"
SEARCH_SECTION = "customer-search"
MIN_QUERY, MAX_QUERY = 2, 80


def _clean(value: Any) -> str | None:
    text = value.strip()[:MAX_QUERY] if isinstance(value, str) else ""
    return text if len(text) >= MIN_QUERY else None


def found_nothing(result: Any) -> bool:
    """True when a CEO Executive section came back empty for its filters."""
    data = result.get("data") if isinstance(result, dict) else None
    if not isinstance(data, dict):
        return False
    for rows_key in ("by_customer", "all_orders"):
        if rows_key in data:
            return not data[rows_key]
    kpis = data.get("kpis")
    return isinstance(kpis, dict) and not kpis.get("loads")


def query_of_params(params: dict) -> str | None:
    return _clean(params.get("customer"))


def query_of_filters(where: Any) -> str | None:
    """The customer name a compute call filtered on (the first one of a list)."""
    for flt in where if isinstance(where, list) else []:
        if isinstance(flt, dict) and flt.get("column") == "customer" and flt.get("op") != "ne":
            value = flt.get("value")
            return _clean(value[0] if isinstance(value, list) and value else value)
    return None


def hint(query: str, matches: list[dict]) -> dict[str, Any]:
    if any(m.get("customer") == query for m in matches):
        note = "this customer exists; it has no activity for these filters"
    elif matches:
        note = ("names are matched exactly: read again with one of these exact customer names "
                "before saying the customer does not exist")
    else:
        note = "no customer name or id is close to this"
    return {"searched_for": query, "close_matches": matches[:5], "note": note}
