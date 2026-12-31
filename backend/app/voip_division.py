"""Division (CORP / DFW) of a VoIP caller, from the Time-off department.

Bruno, 2026-12-31: department "Operations (DFW)" -> DFW; only "Operations" ->
CORP. Everyone else (other departments, people Time-off does not know, outside
callers, unnamed inbound calls) belongs to neither and is filtered as OTHER, so
CORP + DFW + OTHER is always every call.

The call log has no employee id: ``username`` is the Vonage display name, and
``email`` is filled for only part of the staff. Match order:

1. the email, when Time-off knows it: it separates homonyms, a name cannot;
2. the full name (accents, case and spacing ignored);
3. the short form of a longer legal name ("Roberto Barcenas" = "Roberto Carlos
   Barcenas Rivera"): SAME first name, and ending in one of the last names.

⚠ Both conditions in (3) matter: caller ID prints outside callers as "VARGAS
JOSE" or "JOSE LUIS", and a plain token subset would file them under an employee.
⚠ A name that fits people in different divisions resolves to nobody.

Inactive people are included on purpose (their past calls keep a division), and
the department is the CURRENT one: Time-off is not effective-dated here.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict
from datetime import date
from typing import Callable, Iterable, NamedTuple, Optional

import asyncpg

from app.booker_names import name_key, name_tokens

logger = logging.getLogger(__name__)

DIVISIONS = ("CORP", "DFW", "OTHER")
DEPARTMENT_DIVISION = {"Operations (DFW)": "DFW", "Operations": "CORP"}
CACHE_TTL = 600.0  # seconds; a department change shows within 10 minutes
FAILURE_TTL = 20.0  # the 7 panels queued on the lock share one failure
QUERY_TIMEOUT = 15.0  # normal load is ~2.6 s; the proxy gives up at 45 s


class DivisionUnavailable(Exception):
    """Names cannot be resolved; the caller must fail, never drop the filter."""


class DivisionScope(NamedTuple):
    division: str
    usernames: list[str]
    exclude: bool  # OTHER = everyone NOT in the list, including NULL names


def division_of(department: Optional[str]) -> Optional[str]:
    return DEPARTMENT_DIVISION.get((department or "").strip())


def _single(divisions: Iterable[Optional[str]]) -> Optional[str]:
    unique = set(divisions)
    return next(iter(unique)) if len(unique) == 1 else None


def build_resolver(people) -> Callable[[Optional[str], Optional[str]], Optional[str]]:
    """``resolve(username, email)`` -> "CORP", "DFW" or None."""
    by_key: dict[str, list] = defaultdict(list)
    by_first: dict[str, list] = defaultdict(list)
    by_email: dict[str, Optional[str]] = {}
    for p in people:
        division = division_of(p["department"])
        if p["email"]:
            by_email[p["email"].strip().lower()] = division
        for name in {p["name"] or "", f"{p['firstName'] or ''} {p['lastName'] or ''}"}:
            tokens = name_tokens(name)
            if tokens:
                by_key[name_key(name)].append(division)
                surnames = frozenset(name_tokens(p["lastName"] or "")) or frozenset(tokens[1:])
                by_first[tokens[0]].append((frozenset(tokens), surnames, division))

    def resolve(username: Optional[str], email: Optional[str]) -> Optional[str]:
        tokens = name_tokens(username or "")
        if not tokens:
            return None
        address = (email or "").strip().lower()
        if address in by_email:
            return by_email[address]
        exact = by_key.get("".join(tokens))
        if exact:
            return _single(exact)
        wanted = frozenset(tokens)
        if len(wanted) >= 2:
            return _single(
                d
                for known, surnames, d in by_first.get(tokens[0], [])
                if wanted <= known and tokens[-1] in surnames
            )
        return None

    return resolve


_cache: Optional[tuple[float, dict[str, list[str]]]] = None
_failed_at: Optional[float] = None
_lock = asyncio.Lock()  # one page load fires 7 panels at once: load the map once


def reset_cache() -> None:
    global _cache, _failed_at
    _cache = _failed_at = None


def _fresh() -> Optional[dict[str, list[str]]]:
    return _cache[1] if _cache and time.monotonic() - _cache[0] < CACHE_TTL else None


async def _load(gold_pool, timeoff_pool, since: date) -> dict[str, list[str]]:
    try:
        people = await timeoff_pool.fetch(
            'SELECT "name", "firstName", "lastName", "email", "department" FROM users',
            timeout=QUERY_TIMEOUT,
        )
        callers = await gold_pool.fetch(
            """
            SELECT username, email
            FROM public.vonage_gld_by_user
            WHERE start >= $1 AND username <> ''
            GROUP BY username, email
            """,
            since,
            timeout=QUERY_TIMEOUT,
        )
    except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, asyncio.TimeoutError) as exc:
        logger.error("VoIP division map failed: %s", type(exc).__name__)
        raise DivisionUnavailable from exc

    resolve = build_resolver(people)
    # A display name can appear both with and without its email.
    found: dict[str, set[str]] = defaultdict(set)
    for r in callers:
        division = resolve(r["username"], r["email"])
        if division:
            found[r["username"]].add(division)
    names = {
        d: sorted(u for u, divisions in found.items() if divisions == {d}) for d in ("CORP", "DFW")
    }
    # An empty side means an empty source or a renamed department, not a division
    # without staff: caching it would show the whole company under OTHER.
    if not all(names.values()):
        logger.error("VoIP division map failed: no callers for a division")
        raise DivisionUnavailable
    return names


async def division_scope(division: str, gold_pool, timeoff_pool, since: date) -> DivisionScope:
    global _cache, _failed_at
    names = _fresh()
    if names is None:
        async with _lock:
            names = _fresh()
            if names is None:
                if _failed_at and time.monotonic() - _failed_at < FAILURE_TTL:
                    raise DivisionUnavailable
                try:
                    names = await _load(gold_pool, timeoff_pool, since)
                except DivisionUnavailable:
                    _failed_at = time.monotonic()
                    raise
                _cache = (time.monotonic(), names)
    if division == "OTHER":
        return DivisionScope(division, sorted(names["CORP"] + names["DFW"]), True)
    return DivisionScope(division, names[division], False)
