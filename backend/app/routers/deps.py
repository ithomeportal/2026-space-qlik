import hmac
import logging
import time
from typing import Optional
from uuid import UUID

import asyncpg
from fastapi import Depends, Header, HTTPException, Request

from app.config import settings

logger = logging.getLogger(__name__)


def get_pool(request: Request) -> asyncpg.Pool:
    pool = request.app.state.pool
    if pool is None:
        raise HTTPException(status_code=503, detail="Database not available")
    return pool


def get_datalake_gold_pool(request: Request) -> asyncpg.Pool:
    """Pool for aivn_datalake_gold (carriers_savings, daily_production_budget_report, etc.)."""
    pool = getattr(request.app.state, "savings_pool", None)
    if pool is None:
        raise HTTPException(
            status_code=503,
            detail="Datalake (gold) data source not configured",
        )
    return pool


# Backward-compatible alias — carriers_savings router still imports this name.
get_savings_pool = get_datalake_gold_pool


def get_automations_pool(request: Request) -> asyncpg.Pool:
    """Pool for automations_db — tables produced by n8n workflows
    (e.g. contract_performance_analysis powering Track Award Loads)."""
    pool = getattr(request.app.state, "automations_pool", None)
    if pool is None:
        raise HTTPException(
            status_code=503,
            detail="Automations data source not configured",
        )
    return pool


def get_itroute_pool(request: Request) -> asyncpg.Pool:
    """Pool for it_route — IT ROUTE, the ticketing app that replaced
    FreshService (2026-08-24). Powers the IT Tickets Mgmt report."""
    pool = getattr(request.app.state, "itroute_pool", None)
    if pool is None:
        raise HTTPException(
            status_code=503,
            detail="IT ROUTE data source not configured",
        )
    return pool


def get_cashflow_pool(request: Request) -> asyncpg.Pool:
    """Pool for cashflow_prod (McLeod cash-flow mirror on unilink-apps-postgres).
    SELECT on customer_info only. Powers the Ops Portal "Cust Credit" tab."""
    pool = getattr(request.app.state, "cashflow_pool", None)
    if pool is None:
        raise HTTPException(
            status_code=503,
            detail="Customer credit data source not configured",
        )
    return pool


def get_sales_agent_pool(request: Request) -> asyncpg.Pool:
    """Pool for sales_agent (the AI sales agent's DB). Column-level SELECT only.
    Powers the Sales-Bot Performance report."""
    pool = getattr(request.app.state, "sales_agent_pool", None)
    if pool is None:
        raise HTTPException(
            status_code=503,
            detail="Sales agent data source not configured",
        )
    return pool


def get_ap_pool(request: Request) -> asyncpg.Pool:
    """Pool for unilink_portal_ap — the AP_module app's own DB
    (carriers + fmcsa_sms_data). Powers the Carrier SMS Score report."""
    pool = getattr(request.app.state, "ap_pool", None)
    if pool is None:
        raise HTTPException(
            status_code=503,
            detail="Carrier (AP) data source not configured",
        )
    return pool


def get_financial_pool(request: Request) -> asyncpg.Pool:
    """Pool for unlk_financial_portal — UNLK-Financial's own mirrors (AR
    forecast, cash receipts, settlement schedule, AP). PRIMARY source of the
    Collections Settlement Forecast, so it 503s when unset; the Bonus
    Calculator's optional FX prefill reads `app.state` directly instead."""
    pool = getattr(request.app.state, "financial_pool", None)
    if pool is None:
        raise HTTPException(
            status_code=503,
            detail="UNLK-Financial data source not configured",
        )
    return pool


def get_pricing_pool(request: Request) -> asyncpg.Pool:
    """Pool for modern_pricing_portal — the quoting portal's own DB
    (spot_report_condensed). Powers the HD Spot report."""
    pool = getattr(request.app.state, "pricing_pool", None)
    if pool is None:
        raise HTTPException(
            status_code=503,
            detail="Pricing portal data source not configured",
        )
    return pool


def get_recruit_pool(request: Request) -> asyncpg.Pool:
    """Pool for recruit_unilink — the Jobs portal's own DB
    ("Position" + "FreshServiceTicket"). Powers Exec Meeting – Recruitment."""
    pool = getattr(request.app.state, "recruit_pool", None)
    if pool is None:
        raise HTTPException(
            status_code=503,
            detail="Recruitment (Jobs) data source not configured",
        )
    return pool


def get_timeoff_pool(request: Request) -> asyncpg.Pool:
    """Pool for the time-off people-management DB (users). Powers the headcount,
    new-hire and people-flow halves of Exec Meeting – Recruitment.

    Distinct from the pool `sync_users` opens: that one is short-lived and
    created per 2 AM run, this one serves the request path."""
    pool = getattr(request.app.state, "timeoff_pool", None)
    if pool is None:
        raise HTTPException(
            status_code=503,
            detail="Time-off data source not configured",
        )
    return pool


def require_tag_role(*allowed: str):
    """Factory: require the user to have at least one of the given tag roles (admin bypasses).

    DEPRECATED for code-made reports — use ``require_report_access(report_key)`` instead so the
    DB (`role_report_access`) is the single source of truth and admin-UI changes take effect
    without redeploying. Kept for callers that aren't tied to a specific report row.
    """

    async def _check(user: dict = Depends(require_user)) -> dict:
        roles = {r.lower() for r in user.get("roles", [])}
        allowed_lower = {a.lower() for a in allowed}
        if "admin" in roles or roles & allowed_lower:
            return user
        raise HTTPException(
            status_code=403, detail="You do not have access to this report"
        )

    return _check


# ---------------------------------------------------------------------------
# DB-backed report access — single source of truth for code-made reports.
#
# Every custom report has a stable key (e.g. ``"hr-access-doors"``) that maps
# to ``reports.custom_path = '/reports/<key>'``. Allowed TagRoles for that
# report live in ``role_report_access`` and are managed through the admin UI
# (``/admin/reports``). Routers depend on ``require_report_access(<key>)``,
# the frontend ``<ReportGuard reportKey="<key>"/>`` calls
# ``GET /api/reports/access/<key>``, and both resolve to the same DB rows so
# updates take effect within ~60s without a redeploy.
# ---------------------------------------------------------------------------

# Roles that READ every report regardless of `role_report_access` (owner decision
# 2026-10-23: company policy gives the CEO unlimited read access to all reports).
# ⚠ READ only. `require_admin` (admin/settings/write endpoints) and the deprecated
# `require_tag_role` deliberately do NOT use this — the CEO is not an admin.
# Matched case-insensitively (the TagRole is Title-Case `CEO`, `admin` is lowercase).
READ_ALL_REPORT_ROLES: frozenset[str] = frozenset({"admin", "ceo"})


def can_read_all_reports(roles) -> bool:
    """True when ``roles`` holds a read-all role (admin or CEO). The ONE rule every
    report-access decision uses: the guards, ReportGuard's /reports/access, the Home
    list, the AI chat catalog and the CEO Cockpit's re-gated tiles."""
    return any(str(r).strip().lower() in READ_ALL_REPORT_ROLES for r in (roles or []))


# In-process TTL cache keyed by report_key. Avoids hitting the DB on every
# protected request while still honouring admin-UI updates promptly. The cache
# is invalidated explicitly from admin mutations (see ``invalidate_report_access_cache``).
_ACCESS_CACHE: dict[str, tuple[float, frozenset[str]]] = {}
_ACCESS_CACHE_TTL = 60.0  # seconds


def invalidate_report_access_cache(report_key: str | None = None) -> None:
    """Invalidate the cache for a single report key, or globally when ``None``."""
    if report_key is None:
        _ACCESS_CACHE.clear()
    else:
        _ACCESS_CACHE.pop(report_key, None)


async def get_allowed_roles_for_report(pool, report_key: str) -> frozenset[str]:
    """Return the set of TagRole names (lower-cased) that grant access to a custom report.

    Uses ``reports.custom_path = '/reports/<key>'`` as the lookup. Returns an
    empty frozenset when the report doesn't exist or has no role assignments.
    """
    now = time.monotonic()
    cached = _ACCESS_CACHE.get(report_key)
    if cached and cached[0] > now:
        return cached[1]

    rows = await pool.fetch(
        """
        SELECT lower(ro.name) AS name
        FROM reports r
        JOIN role_report_access rra ON rra.report_id = r.id
        JOIN roles ro ON ro.id = rra.role_id
        WHERE r.custom_path = $1 AND r.is_active = TRUE
        """,
        f"/reports/{report_key}",
    )
    allowed = frozenset(r["name"] for r in rows)
    _ACCESS_CACHE[report_key] = (now + _ACCESS_CACHE_TTL, allowed)
    return allowed


async def user_has_report_access(request: Request, user: dict, report_key: str) -> bool:
    """True when ``user`` holds a TagRole granting ``report_key``. Admin / CEO always True.

    Read-only companion to ``require_report_access`` for endpoints shared by two
    reports that must behave *differently* depending on which grant let the
    caller in — e.g. the Ops Customer Score endpoints that KAM Performance DFW
    borrows, where a KAM-only caller is pinned to the DFW division. Hits the same
    60s-TTL ``_ACCESS_CACHE``, so calling it per request is cheap.
    """
    roles = {r.lower() for r in user.get("roles", [])}
    if can_read_all_reports(roles):
        return True
    allowed = await get_allowed_roles_for_report(get_pool(request), report_key)
    return bool(roles & allowed)


def require_report_access(*report_keys: str):
    """Factory: gate a custom-report endpoint by its DB role assignments.

    Admin and CEO always bypass (``can_read_all_reports``). Allowed roles come
    from ``role_report_access`` for the
    matching ``reports.custom_path`` row, refreshed on a 60s TTL (or sooner via
    ``invalidate_report_access_cache``).

    Pass more than one report key to grant access when the user holds a role on
    ANY of them. This lets a shared endpoint back two reports — e.g. the
    Attrition-WoW summary/pivot endpoints are reused by the CEO Executive
    "Attrition" tab, so they accept either ``attrition-wow`` or
    ``ceo-executive`` access.
    """
    if not report_keys:
        raise ValueError("require_report_access needs at least one report key")

    async def _check(
        request: Request,
        user: dict = Depends(require_user),
    ) -> dict:
        roles = {r.lower() for r in user.get("roles", [])}
        if can_read_all_reports(roles):
            return user
        pool = get_pool(request)
        for key in report_keys:
            allowed = await get_allowed_roles_for_report(pool, key)
            if roles & allowed:
                return user
        raise HTTPException(
            status_code=403,
            detail="You do not have access to this report",
        )

    return _check


async def user_can_write_report(
    request: Request, user: dict, report_key: str, read_only_roles: frozenset[str]
) -> bool:
    """True when ``user`` may WRITE through ``report_key``.

    Same rule as ``require_report_access`` (admin / CEO always pass), except a
    TagRole in ``read_only_roles`` (lower-case) grants READ only: the caller must
    hold some OTHER role the report is granted to. Added 2026-11-03 for the
    Bonus Calculator — the Financial (``CFO``) TagRole views payroll, HR edits it.
    """
    roles = {r.lower() for r in user.get("roles", [])}
    if can_read_all_reports(roles):
        return True
    allowed = await get_allowed_roles_for_report(get_pool(request), report_key)
    return bool(roles & (allowed - read_only_roles))


def require_report_write(report_key: str, read_only_roles: frozenset[str]):
    """Factory: gate a WRITE endpoint of a custom report — see ``user_can_write_report``.

    403 says "view-only", never which roles would be needed (payroll reports
    disclose nothing about their grants).
    """

    async def _check(request: Request, user: dict = Depends(require_user)) -> dict:
        if await user_can_write_report(request, user, report_key, read_only_roles):
            return user
        raise HTTPException(status_code=403, detail="You have view-only access to this report")

    return _check


async def require_proxy(x_proxy_secret: Optional[str] = Header(None)) -> None:
    """Prove the caller is our Next.js proxy — WITHOUT requiring a session.

    `require_user` cannot be used by the login endpoints: they run *before* a
    session exists, so there is no identity to forward. This is the same
    `X-Proxy-Secret` check with the identity half removed.

    ⚠ FAIL-OPEN while `PROXY_SHARED_SECRET` is unset, matching `require_user`
    (deploying must never be able to take login down). For the login endpoints
    that window is worth naming: unset ⇒ anyone on the internet could call
    `/email-code/issue` or brute-force `/verify`. Two things bound it —
    recipients are restricted to verified tenant domains, and both endpoints are
    rate-limited — and it is not a regression, because the Next.js route these
    replace (`/api/auth/verify-code`) was itself publicly reachable with no
    secret at all. The secret IS set on both platforms today, so enforcement is
    live.
    """
    expected = settings.PROXY_SHARED_SECRET
    if expected:
        if not x_proxy_secret or not hmac.compare_digest(x_proxy_secret, expected):
            # Same deliberate vagueness as require_user.
            raise HTTPException(status_code=401, detail="Not authenticated")


async def require_user(
    authorization: str = Header(...),
    x_proxy_secret: Optional[str] = Header(None),
) -> dict:
    """Extract user info from the Authorization header.

    The Next.js proxy forwards the session as a JSON-serialised object. We trust
    that identity — but ONLY once `X-Proxy-Secret` proves the request actually
    came from the proxy.

    Without that proof the identity is self-asserted: this backend is directly
    reachable on the public internet, so any caller could send
    `Bearer {"sub":"anyone","roles":["admin"]}` and read every report, including
    the payroll data gated to CEO/HR. `role_report_access` is only meaningful if
    the caller cannot choose their own roles.

    ⚠ FAIL-OPEN while `PROXY_SHARED_SECRET` is unset, so deploying this code
    cannot take the portal down before the env vars are in place. Enforcement
    begins the moment the value is set on Render. See config.py.
    """
    expected = settings.PROXY_SHARED_SECRET
    if expected:
        if not x_proxy_secret or not hmac.compare_digest(x_proxy_secret, expected):
            # Deliberately vague: don't tell a prober whether the secret is
            # merely wrong vs. whether the endpoint expects one at all.
            raise HTTPException(status_code=401, detail="Not authenticated")

    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token")

    token = authorization[7:]

    import json

    try:
        payload = json.loads(token)
    except (json.JSONDecodeError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid token")

    if not payload.get("sub"):
        raise HTTPException(status_code=401, detail="Missing subject")

    return payload


def user_uuid(user: dict) -> UUID:
    """Return ``user["sub"]`` as a UUID, or 401 if it is not one.

    Most per-user tables (`kam_*`, `booker_scorecard_notes`, …) scope on a TEXT
    `user_id`, so any subject works there — including the internal digests, which
    self-assert `{"sub": "digest"}` over ASGITransport. But `user_preferences`
    and `user_roles` key on a **UUID**, and asyncpg does no coercion: binding a
    username raises `DataError: invalid input for query argument $1`, i.e. a
    500 rather than a 401.

    Observed in production 2026-08-12 for subjects 'eromero' and 'dfrodriguez':
    `GET /api/reports/{id}` 500'd, which broke report navigation AND — because
    that route is the ONLY writer of `access_log` — silently dropped those users
    from all four usage-analytics endpoints. A malformed identity is an auth
    failure, so surface it as one, at the boundary, in the routes that need it.

    ⚠ Do NOT hoist this into ``require_user``: it would 401 the internal digest
    identities and take out the scheduled Ops/RFP e-mails.
    """
    sub = user.get("sub")
    try:
        return UUID(str(sub))
    except (ValueError, AttributeError, TypeError):
        logger.warning(
            "Rejected a non-UUID subject (length %d) for a UUID-scoped query — "
            "the proxy should send users.id, not a username.",
            len(str(sub)),
        )
        raise HTTPException(status_code=401, detail="Invalid token")


async def require_admin(user: dict = Depends(require_user)) -> dict:
    """Verify user has admin role."""
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    roles = user.get("roles", [])
    if "admin" not in roles:
        raise HTTPException(status_code=403, detail="Admin access required")
    return user
