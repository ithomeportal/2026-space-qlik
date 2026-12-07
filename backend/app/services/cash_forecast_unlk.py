"""Collections Settlement Forecast — UNLK-Financial P&L Sandbox reader (HTTPS).

The Sandbox "Sdb" value is an override layered on GL + datalake actuals and
resolved by UNLK-Financial's own resolver (``services/pnl_sandbox_resolve.py``,
§35 there). Re-deriving it here from raw tables would drift silently, so Space
asks UNLK for the resolved numbers: ``GET /pnl-sandbox/cash-lines?year=`` with
the scoped read-only key ``X-Space-Service-Key`` (= UNLK ``SPACE_CASHFLOW_API_KEY``;
the key opens that ONE route and nothing else).

One year costs UNLK a full Sandbox resolve, so each year is cached
``CACHE_SECONDS``. A failed year is NOT cached and reads as unknown.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Optional

import httpx

from app.config import settings
from app.services.cash_forecast_pnl import Sandbox, SandboxYear, parse_cash_lines

logger = logging.getLogger(__name__)

SERVICE_KEY_HEADER = "X-Space-Service-Key"
CASH_LINES_PATH = "/pnl-sandbox/cash-lines"
CACHE_SECONDS = 600.0
#: Below the Next.js proxy's 45 s abort; years are fetched concurrently.
TIMEOUT_SECONDS = 40.0

_cache: dict[int, tuple[float, SandboxYear]] = {}
_lock = asyncio.Lock()


def configured() -> bool:
    return bool(settings.UNLK_API_URL and settings.UNLK_SPACE_API_KEY)


def _http_client() -> httpx.AsyncClient:
    """Factory seam — tests swap this for an ``httpx.MockTransport`` client."""
    return httpx.AsyncClient(timeout=TIMEOUT_SECONDS)


def clear_cache() -> None:
    _cache.clear()


async def _fetch_year(client: httpx.AsyncClient, year: int) -> SandboxYear:
    url = settings.UNLK_API_URL.rstrip("/") + CASH_LINES_PATH
    resp = await client.get(url, params={"year": year},
                            headers={SERVICE_KEY_HEADER: settings.UNLK_SPACE_API_KEY})
    if resp.status_code != 200:
        # Never echo the body: it is another service's error text.
        raise RuntimeError(f"UNLK cash-lines {year} answered HTTP {resp.status_code}")
    return parse_cash_lines(resp.json())


async def load_sandbox(years: list[int]) -> tuple[Optional[Sandbox], Optional[str]]:
    """``(sandbox, error)`` — every year or ``None`` + the reason (never partial).

    A missing year would make its months read as "not loaded" anyway, but a
    half-loaded horizon is harder to explain than one plain gap, so any failure
    blanks the whole Sandbox leg.
    """
    if not configured():
        return None, "P&L Sandbox lines not configured (UNLK_API_URL / UNLK_SPACE_API_KEY unset)"
    async with _lock:
        now = time.monotonic()
        out: Sandbox = {}
        try:
            missing = []
            for year in years:
                hit = _cache.get(year)
                if hit and now - hit[0] < CACHE_SECONDS:
                    out[year] = hit[1]
                else:
                    missing.append(year)
            if missing:
                async with _http_client() as client:  # separate HTTP requests ⇒ safe to gather
                    fetched = await asyncio.gather(*(_fetch_year(client, y) for y in missing))
                for year, data in zip(missing, fetched):
                    out[year] = data
                    _cache[year] = (time.monotonic(), data)
        except Exception as e:  # noqa: BLE001 — the leg reads as unknown, never $0
            logger.warning("cash forecast: P&L Sandbox read failed: %s", type(e).__name__)
            return None, f"P&L Sandbox could not be read ({type(e).__name__}: {str(e)[:120]})"
        return out, None
