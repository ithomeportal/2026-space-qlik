import asyncio
import logging
import time
from contextlib import asynccontextmanager

import asyncpg
import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from app.config import settings
from app.services.keepwarm_monitor import classify_keepwarm_source
from app.services.msgraph_mailer import graph_configured
from app.routers import (
    gold_status,
    public_display,
    read_only_guard,
    admin,
    ai_chat,
    admin_cashflow,
    admin_cashflow_category,
    attrition_pipedrive,
    attrition_wow,
    attrition_wow_digest,
    attrition_wow_team,
    auth_email,
    bonus_calculator,
    bot_identity,
    booker_scorecard,
    budget_followup,
    carrier_risk,
    carrier_sms,
    carriers_savings,
    ceo_cockpit,
    ceo_executive,
    ceo_executive_groups,
    collections_settlement_forecast,
    customer_lifespan,
    customer_status_email,
    dfw_access_doors_digest,
    dfw_losses,
    division_payment,
    division_payment_cutoffs,
    edi_load_tenders,
    exec_meeting_recruitment,
    exec_meeting_recruitment_pipeline,
    exec_recruitment_digest,
    hd_spot,
    hr_access_doors,
    it_tickets,
    kam_performance_dfw,
    losses_lanes,
    ops_customer_score,
    ops_customer_score_team,
    ops_direct_compare,
    ops_direct_compare_team,
    ops_margins,
    ops_portal_overview,
    ops_portal_overview_ceo,
    ops_portal_overview_dfw,
    ops_portal_overview_dfw_team,
    ops_portal_overview_team,
    ops_team_perf_digest,
    pca_network,
    podium_dfw,
    podium_top,
    preferences,
    production_spots_trends,
    reports,
    reports_index,
    rfp_performance,
    sales_attrition_to_ops,
    freight_market,
    sales_bot_performance,
    scoped_access_doors,
    search,
    track_award_loads,
    voip_calls,
    xray_corp,
    xray_dfw,
    xray_dfw_team,
)

logger = logging.getLogger(__name__)


async def _scheduled_user_sync():
    """Background job: sync users from time-off DB."""
    try:
        from app.services.sync_users import sync_users

        result = await sync_users()
        logger.info(f"Scheduled user sync complete: {result}")
    except Exception as e:
        logger.error(f"Scheduled user sync failed: {e}")


async def _scheduled_headcount_snapshot():
    """Background job: record this month's headcount by department.

    Runs DAILY and upserts the current month on purpose. A once-a-month job
    gets one attempt, and a single missed firing would lose that month's
    headcount permanently — the time-off table cannot be replayed, since it
    drops departed staff over time. Upserting daily is self-healing, and the
    last write of a month is that month's closing figure.
    """
    try:
        from app.services.headcount_snapshot import capture_headcount_snapshot

        result = await capture_headcount_snapshot(
            getattr(app.state, "pool", None),
            getattr(app.state, "timeoff_pool", None),
        )
        logger.info(f"Headcount snapshot complete: {result}")
    except Exception as e:
        logger.error(f"Headcount snapshot failed: {e}")


async def _scheduled_projection_snapshot():
    """Background job: record today's Team Monthly Projection for every scope.

    Runs at 02:45 CST, which is BEFORE the 05:28 CST n8n "Performance CORP"
    e-mail — that mail prints the month's High/Low and needs today's row to
    exist. What it captures is therefore each day's OPENING value: at 02:45 the
    month-to-date leg holds essentially nothing for today yet. That is a clean,
    well-defined series ("the projection at the start of each business day");
    every reader folds the LIVE figure in on top of it so the strip can never
    contradict the number printed beside it.

    Weekly actuals are refreshed in the same job over a trailing 8-week window,
    so late-posted loads correct themselves and older weeks freeze on their own.

    ⚠ Two awaits, two try blocks. A single `try` around both would let one
    failing statement silently kill the other for days — the exact shape of the
    3-day outage in the global notes.
    """
    from app.services.projection_history import (
        capture_projection_snapshots,
        capture_weekly_actuals,
    )

    hub = getattr(app.state, "pool", None)
    gold = getattr(app.state, "savings_pool", None)
    try:
        result = await capture_projection_snapshots(hub, gold)
        logger.info(f"Projection snapshot complete: {result}")
    except Exception as e:
        logger.error(f"Projection snapshot failed: {e}")
    try:
        result = await capture_weekly_actuals(hub, gold)
        logger.info(f"Weekly actuals complete: {result}")
    except Exception as e:
        logger.error(f"Weekly actuals failed: {e}")


async def _scheduled_dpc_cutoff_snapshot():
    """Background job: freeze each closed month's TEAM-DFW orders (Bruno PDF
    2026-10-05, Division Payment Recalculations R3).

    A month closes on the 10th of the following month; this runs daily at
    00:15 CST and captures every closed month (September 2026 onward) that has
    no snapshot yet, so a missed night is caught up the next one. The snapshot
    cannot be rebuilt later — v4 holds only an order's current state.

    ⚠ Logs AND re-raises: APScheduler records a job that returned as a success,
    so a swallowed exception would read as a healthy run (cron-job-debug §5).
    """
    from app.clock import cst_now, cst_today
    from app.services.division_payment_v4 import capture_due_cutoffs

    try:
        result = await capture_due_cutoffs(
            getattr(app.state, "pool", None),
            getattr(app.state, "savings_pool", None),
            cst_today(), cst_now(),
        )
        logger.info(f"Division Payment cutoff snapshot: {result}")
    except Exception as e:
        logger.error(f"Division Payment cutoff snapshot FAILED: {e}", exc_info=True)
        raise


#: Strong refs to fire-and-forget startup tasks (the loop keeps only weak ones).
_BACKGROUND_TASKS: set = set()


async def _scheduled_cash_forecast_snapshot():
    """Background job: store today's Collections Settlement Forecast (06:30 CST).

    The accuracy tab compares each week's forecast with what came in; a forecast
    recomputed later cannot say what was forecast then (§84). Runs after
    UNLK-Financial's 01:00 CT McLeod sync.

    ⚠ Logs AND re-raises: APScheduler records a job that returned as a success,
    so a swallowed exception would read as a healthy run (cron-job-debug §5).
    """
    from app.clock import cst_today
    from app.services.cash_forecast_snapshot import capture_forecast_snapshot

    try:
        result = await capture_forecast_snapshot(
            getattr(app.state, "pool", None),
            getattr(app.state, "financial_pool", None),
            getattr(app.state, "savings_pool", None),
            cst_today(),
        )
        logger.info(f"Cash forecast snapshot: {result}")
    except Exception as e:
        logger.error(f"Cash forecast snapshot FAILED: {e}", exc_info=True)
        raise


async def _startup_cash_forecast_catchup():
    """Fire-and-forget: a deploy after 06:30 still records today's forecast.

    Never before 06:30 CST — earlier, UNLK-Financial may still hold yesterday's
    sync and a complete row would outrank the 06:30 run. Skipped when today
    already has a complete row; failures are logged inside and stop here."""
    from app.clock import cst_now, cst_today
    from app.services.cash_forecast_snapshot import has_snapshot

    try:
        now = cst_now()
        if (now.hour, now.minute) < (6, 30):
            return
        hub = getattr(app.state, "pool", None)
        if hub is not None and await has_snapshot(hub, cst_today()):
            return
        await _scheduled_cash_forecast_snapshot()
    except Exception:  # noqa: BLE001 — logged inside; the 06:30 run retries
        pass


async def _scheduled_cash_forecast_lock():
    """Background job: lock this week's cash-flow baseline (Mon–Fri 07:30 CST).

    Request 2026-12-07: every Monday the week's Projected, Promise to Pay,
    Settlements and AP are captured once and never overwritten. 07:30 = after
    UNLK-Financial's 06:30 CT AR/AP sync; Tue–Fri runs only catch up a missed
    Monday (a lock that exists is a no-op).

    ⚠ Logs AND re-raises (cron-job-debug §5): an unknown locked field raises so
    the run reads as FAILED and the next day retries.
    """
    from app.clock import cst_today
    from app.services.cash_forecast_table import capture_week_lock

    try:
        result = await capture_week_lock(
            getattr(app.state, "pool", None),
            getattr(app.state, "financial_pool", None),
            getattr(app.state, "savings_pool", None),
            cst_today(),
        )
        logger.info(f"Cash forecast week lock: {result}")
        from app.routers.collections_settlement_forecast import invalidate_cache

        invalidate_cache()  # the lock icon shows at once, not after the 60 s cache
    except Exception as e:
        logger.error(f"Cash forecast week lock FAILED: {e}", exc_info=True)
        raise


async def _startup_cash_forecast_lock_catchup():
    """Fire-and-forget: a deploy after Mon–Fri 07:30 CST still locks the week."""
    from app.clock import cst_now

    try:
        now = cst_now()
        if now.weekday() > 4 or (now.hour, now.minute) < (7, 30):
            return
        await _scheduled_cash_forecast_lock()
    except Exception:  # noqa: BLE001 — logged inside; the next 07:30 run retries
        pass


async def _refresh_customer_lifespan_teams():
    """Customer → team of its latest v4 load. Logs AND re-raises (cron-job-debug §5)."""
    from app.routers.customer_lifespan import invalidate_cache
    from app.services.customer_lifespan_store import sync_customer_teams

    try:
        count = await sync_customer_teams(
            getattr(app.state, "pool", None), getattr(app.state, "savings_pool", None),
        )
        invalidate_cache()
        logger.info(f"Customer Lifespan teams: {count} customers")
    except Exception as e:
        logger.error(f"Customer Lifespan teams FAILED: {type(e).__name__}: {e}", exc_info=True)
        raise


async def _scheduled_customer_lifespan_sync():
    """Background job, HOURLY at :35 CST: mirror every shipped TMS + TMS3 order since
    2020-12 from v4 into ``customer_lifespan_v4_orders`` (only changed rows written)
    and check the workbook against it (Customer Lifespan #69), then refresh each
    customer's latest team. Hourly since 2026-12-02 so the report agrees with Sales –
    Attrition to OPs, which reads v4 live.
    ⚠ Logs AND re-raises: a swallowed exception reads as a healthy run
    (cron-job-debug §5); the run is also recorded in customer_lifespan_sync_log.
    The two steps are isolated (§4): a failed order sync must not stop the teams.
    """
    from app.clock import cst_now
    from app.routers.customer_lifespan import invalidate_cache
    from app.services.customer_lifespan_store import sync_from_datalake

    failure = None
    try:
        result = await sync_from_datalake(
            getattr(app.state, "pool", None),
            getattr(app.state, "savings_pool", None),
            cst_now(),
        )
        invalidate_cache()
        logger.info(f"Customer Lifespan sync: {result}")
    except Exception as e:
        logger.error(f"Customer Lifespan sync FAILED: {e}", exc_info=True)
        failure = e
    try:
        await _refresh_customer_lifespan_teams()
    except Exception as e:  # noqa: BLE001 — logged inside; re-raised below
        failure = failure or e
    if failure is not None:
        raise failure


async def _startup_customer_lifespan_catchup():
    """Fire-and-forget: a deploy with no successful sync in 2 h syncs now.

    The first deploy of the v4 mirror has no rows at all; until a sync succeeds the
    report serves the legacy rows. An empty team map is filled on its own, for the
    same reason. Failures are logged inside and stop here (the hourly run retries).
    """
    from datetime import timedelta

    from app.clock import cst_now
    from app.services.customer_lifespan_store import COUNT_TEAMS_SQL, last_ok_sync

    hub = getattr(app.state, "pool", None)
    try:
        if hub is not None and not await hub.fetchval(COUNT_TEAMS_SQL):
            await _refresh_customer_lifespan_teams()
    except Exception as e:  # noqa: BLE001 — stops here; the hourly run retries
        logger.error(f"Customer Lifespan team catch-up failed: {type(e).__name__}: {e}")
    try:
        last = await last_ok_sync(hub) if hub is not None else None
        if last is not None and cst_now() - last < timedelta(hours=2):
            return
        await _scheduled_customer_lifespan_sync()
    except Exception:  # noqa: BLE001 — logged inside; the hourly run retries
        pass


async def _scheduled_customer_lifespan_owners():
    """Hourly, READ-ONLY: owners of the open Pipedrive REACTIVATION deals (deck p.12).

    Logs AND re-raises; recorded in customer_lifespan_refresh_log. A failed run
    keeps the last good map, and the page says when it last succeeded.
    """
    from app.routers.customer_lifespan import invalidate_cache
    from app.services.attrition_pipedrive.pipedrive import PipedriveClient
    from app.services.customer_lifespan_pipedrive import refresh_deal_owners

    client = None
    try:
        client = PipedriveClient(settings.PIPEDRIVE_DOMAIN, settings.PIPEDRIVE_API_TOKEN)
        count = await refresh_deal_owners(getattr(app.state, "pool", None), client)
        invalidate_cache()
        logger.info(f"Customer Lifespan owners: {count} customers")
    except Exception as e:
        logger.error(f"Customer Lifespan owners FAILED: {type(e).__name__}: {e}")
        raise
    finally:
        if client is not None:
            await client.aclose()


async def _startup_customer_lifespan_owners():
    """Fire-and-forget: a deploy with no good owner read in the last hour reads now."""
    from datetime import timedelta

    from app.clock import cst_now
    from app.services.customer_lifespan_store import LAST_REFRESH_OK_SQL

    try:
        hub = getattr(app.state, "pool", None)
        last = await hub.fetchval(LAST_REFRESH_OK_SQL, "owners") if hub is not None else None
        if last is not None and cst_now() - last < timedelta(hours=1):
            return
        await _scheduled_customer_lifespan_owners()
    except Exception as e:  # noqa: BLE001 — stops here; the next hourly run retries
        logger.error(f"Customer Lifespan owners catch-up failed: {type(e).__name__}: {e}")


async def _startup_dpc_cutoff_catchup():
    """Fire-and-forget startup run. The scheduled job re-raises so APScheduler
    records the failure; an unawaited task has nobody to raise TO, so here the
    failure (already logged with its traceback) stops at this boundary."""
    try:
        await _scheduled_dpc_cutoff_snapshot()
    except Exception:  # noqa: BLE001 — logged inside; next 00:15 run retries
        pass


async def _seed_projection_history():
    """One-shot replay that gives the High/Low something to show on day one.

    Without it the panel would read "—" until a month of snapshots accumulated,
    and the year-over-year seasonality the request asks for would be a year
    away. v4 holds history back to 2020-12, so the whole path is
    reconstructible — see services/projection_history.py for the two caveats
    (the MTD clamp, and that a replayed point is approximate).

    Runs per SCOPE, not per table (2026-09-24): only the tracked scopes that
    have never been replayed (`unbackfilled_scopes`) are seeded. On the first
    deploy that is every scope; after that it is only a scope newly added to
    `SNAPSHOT_SCOPES` — the Executive OPS Portal's `all/*` keys were the first.
    The old "is the whole table empty" guard would have left them with no
    history for ever. Once every scope has its backfill rows this is one cheap
    SELECT per boot and a return.

    Always launched with `create_task` — never awaited in the lifespan, which
    would add minutes to every cold start (the favicon-backfill rule).
    """
    from app.services.projection_history import (
        BACKFILL_START,
        backfill_projection_history,
        capture_weekly_actuals,
        unbackfilled_scopes,
    )

    hub = getattr(app.state, "pool", None)
    gold = getattr(app.state, "savings_pool", None)
    if hub is None or gold is None:
        return
    try:
        missing = await unbackfilled_scopes(hub)
    except Exception as e:  # noqa: BLE001
        logger.error(f"Projection history seed check failed: {e}")
        return
    # ⚠ The guard must gate BOTH writes, and both must take the SAME scope
    # list. `capture_weekly_actuals` is DO UPDATE by design (a week keeps
    # moving as loads post late), so running it over every scope on a restart
    # with source='backfill' would relabel — and rewrite — rows that had been
    # captured live.
    if not missing:
        return

    keys = [f"{s[0]}/{s[1]}" for s in missing]
    logger.info("Projection history: seeding %d scope(s) from %s (background): %s",
                len(missing), BACKFILL_START.isoformat(), keys)
    try:
        result = await backfill_projection_history(
            hub, gold, start=BACKFILL_START, scopes=missing,
        )
        logger.info(f"Projection history seed complete: {result}")
    except Exception as e:
        logger.error(f"Projection history seed failed: {e}")
    try:
        weeks = await capture_weekly_actuals(
            hub, gold, start=BACKFILL_START, source="backfill", scopes=missing,
        )
        logger.info(f"Weekly actuals seed complete: {weeks}")
    except Exception as e:
        logger.error(f"Weekly actuals seed failed: {e}")


async def _scheduled_losses_alert():
    """Background job: send daily 7 AM CST Losses Lanes weekly-movers email."""
    try:
        pool = getattr(app.state, "savings_pool", None)
        from app.services.losses_alerts import send_weekly_movers_email

        result = await send_weekly_movers_email(pool)
        logger.info(f"Scheduled losses alert complete: {result}")
    except Exception as e:
        logger.error(f"Scheduled losses alert failed: {e}")


async def _scheduled_bonus_history_finalize():
    """Background job: freeze closed Bonus-Calculator months into bonus_history.

    Idempotent + self-backfilling — only writes a period once its cutoff (6th of
    the next month 23:59 CST) has passed and it isn't already stored.
    """
    try:
        from app.services.bonus_history import finalize_due_periods

        from app.routers.bonus_calculator import BONUS_SCOPES

        # Every scope in one job: they share a cutoff and a cadence, and one
        # job that reports both is easier to read in the roster log than two.
        # ⚠ Each scope writes its OWN table — a shared one would make the
        # first snapshot suppress the second for that month.
        for _scope in BONUS_SCOPES.values():
            result = await finalize_due_periods(app, _scope)
            logger.info(f"Scheduled bonus history finalize complete: {result}")
    except Exception as e:
        logger.error(f"Scheduled bonus history finalize failed: {e}")


async def _scheduled_dfw_bonus_roster_sync():
    """Background job: add new DFW staff to the Bonus Calculator – DFW roster.

    Source of truth for WHO and their ROLE is the Time-off DB; the TM1-TM4 split
    comes from `mcleod_dfw_bookers_rank` (Time-off has no team column).

    🔴 Additive only — it never edits a row it did not create, so HR's team,
    role and salary decisions always win. See services/bonus_dfw_roster_sync.
    """
    try:
        from app.services.bonus_dfw_roster_sync import sync_dfw_bonus_roster

        result = await sync_dfw_bonus_roster(
            app.state.pool,
            getattr(app.state, "timeoff_pool", None),
            getattr(app.state, "savings_pool", None),
        )
        logger.info(f"Scheduled DFW bonus roster sync complete: {result}")
    except Exception as e:
        logger.error(f"Scheduled DFW bonus roster sync failed: {e}")


async def _scheduled_rfp_digest():
    """Background job: send daily 5:30 PM CST RFP Performance email digest.

    Recipients confirmed by Diego on 2026-04-30:
        To:  pricing@unilinktransportation.com
        Cc:  emendoza (CEO), janaya
        Bcc: dfrodriguez, msalazarm
    """
    try:
        pool = getattr(app.state, "automations_pool", None)
        from app.services.rfp_daily_digest import send_daily_digest

        result = await send_daily_digest(
            pool,
            to=["pricing@unilinktransportation.com"],
            cc=[
                "emendoza@unilinktransportation.com",
                "janaya@unilinktransportation.com",
            ],
            bcc=[
                "dfrodriguez@unilinktransportation.com",
                "msalazarm@unilinktransportation.com",
            ],
        )
        logger.info(f"Scheduled RFP digest complete: {result}")
    except Exception as e:
        logger.error(f"Scheduled RFP digest failed: {e}")


async def _scheduled_ops_team_digest():
    """Background job: email the Ops Portal "Team" (Team Monthly Performance)
    panel to janaya@ twice daily at 06:00 and 18:00 CST (Bruno R9, 2026-07-01).

    Data is read in-process from the exact /team-performance-by-team endpoint,
    so the email always matches the report. Log-and-swallow."""
    try:
        from app.services.ops_team_digest import send_team_digest

        result = await send_team_digest(
            app,
            to=["janaya@unilinktransportation.com"],
        )
        logger.info(f"Scheduled ops team digest complete: {result}")
    except Exception as e:
        logger.error(f"Scheduled ops team digest failed: {e}")


async def _scheduled_customer_status_emails():
    """Background job: PCA customer load-status e-mails (request 2026-10-20).

    Fires at every CST hour any of the 4 reports sends; ``run_slot`` sends the
    reports due that hour, ONCE (claimed in customer_status_email_log), to the
    customer from CUSTOMER_STATUS_EMAIL_LIVE_FROM (else TEST). It raises when any
    report failed — logged here and re-raised so APScheduler records the
    failure instead of a clean run (cron-job-debug §5)."""
    from app.services.customer_status_email.sender import run_slot

    try:
        result = await run_slot(app)
        logger.info(f"Customer status e-mails: {result}")
    except Exception as e:
        logger.error(f"Customer status e-mails FAILED: {e}", exc_info=True)
        raise


async def _scheduled_customer_status_watch():
    """Background job: at :45 of every send hour, alert dfrodriguez + t1ops ONCE
    if a PCA customer e-mail due that hour is not Sent/Skipped (failed, stuck,
    or the send job never ran). Raises when the alert itself cannot be sent."""
    from app.services.customer_status_email.sender import watch_slot

    try:
        result = await watch_slot(app)
        logger.info(f"Customer status e-mail watch: {result}")
    except Exception as e:
        logger.error(f"Customer status e-mail watch FAILED: {e}", exc_info=True)
        raise


async def _scheduled_attrition_pipedrive():
    """Background job, 04:00 CST: Attrition WoW → Pipedrive REACTIVATION deals
    (29 days → KAM) and the 90-day reassignment to Sales + notice (request
    2026-10-20). Read-only unless ATTRITION_PIPEDRIVE_LIVE. On any failure the
    admins are alerted and the exception is re-raised (cron-job-debug §5)."""
    from app.services.attrition_pipedrive.runner import run_daily, send_alert

    if not settings.ATTRITION_PIPEDRIVE_ENABLED:
        logger.warning("Attrition → Pipedrive skipped: ATTRITION_PIPEDRIVE_ENABLED is off")
        return
    try:
        result = await run_daily(app, live=settings.ATTRITION_PIPEDRIVE_LIVE)
        logger.info(f"Attrition → Pipedrive: {result.counts()}")
    except Exception as e:
        logger.error(f"Attrition → Pipedrive FAILED: {e}", exc_info=True)
        try:
            await send_alert("⚠ Attrition → Pipedrive run failed", f"{type(e).__name__}: {e}")
        except Exception as alert_err:  # noqa: BLE001 — the original error is what we raise
            logger.error(f"Attrition → Pipedrive alert not sent: {alert_err}")
        raise


async def _scheduled_attrition_pipedrive_watch():
    """Background job, 05:00 CST: alert if today's 04:00 run never finished."""
    from app.services.attrition_pipedrive.runner import watch_today

    if not settings.ATTRITION_PIPEDRIVE_ENABLED:
        return
    try:
        result = await watch_today(app)
        logger.info(f"Attrition → Pipedrive watch: {result}")
    except Exception as e:
        logger.error(f"Attrition → Pipedrive watch FAILED: {e}", exc_info=True)
        raise


async def _scheduled_lane_rates_prewarm():
    """Background job: pre-warm SONAR monthly rates for lanes in the
    current and previous month so the eSavings report never blocks on a cold
    cache. Runs daily at 5 AM CST. SONAR-only since 2026-10-31 (123LB contract
    ended; the job id is unchanged so EXPECTED_JOBS / the heartbeat stay valid)."""
    try:
        pool = getattr(app.state, "savings_pool", None)
        from app.services.lane_rates_prewarm import prewarm_lane_market_rates

        result = await prewarm_lane_market_rates(pool)
        logger.info(f"Lane-rates prewarm complete: {result}")
    except Exception as e:
        logger.error(f"Lane-rates prewarm failed: {e}")


async def _scheduled_scorecard_mirror_check():
    """Background job: daily freshness watchdog for BOTH portal-owned scorecard
    mirrors (mcleod_gld_scorecard_portal + mcleod_gld_scorecard_incidents_portal).

    The portal reads n8n-maintained mirrors that rewrite only the rows that changed
    (since 2026-12-15; TRUNCATE+load before), so the health signal is "fresh?".
    Emails Diego if the n8n refresh has stalled (source advanced but mirror didn't catch up) or the
    mirror is missing/empty. SELECT-only. See
    app/services/scorecard_mirror_monitor.py.
    """
    try:
        pool = getattr(app.state, "savings_pool", None)
        from app.services.scorecard_mirror_monitor import check_scorecard_mirror

        result = await check_scorecard_mirror(pool)
        logger.info(f"Scorecard mirror check complete: {result}")
    except Exception as e:
        logger.error(f"Scorecard mirror check failed: {e}")


async def _scheduled_revenue_code_check():
    """Background job: daily watchdog for the revenue-code lookup (§135).

    Every CORP/DFW scope decides McLeod MX orders by
    ``mcleod_gld_cash_flow_dinfo.revenue_code_id``; a frozen table falls back
    to the TM marker SILENTLY. Emails Diego if it froze or MX orders lack a
    code. SELECT-only. See app/services/revenue_code_monitor.py.
    """
    try:
        pool = getattr(app.state, "savings_pool", None)
        from app.services.revenue_code_monitor import check_revenue_code_lookup

        result = await check_revenue_code_lookup(pool)
        logger.info(f"Revenue-code lookup check complete: {result}")
    except Exception as e:
        logger.error(f"Revenue-code lookup check failed: {e}")


async def _scheduled_mirror_status_lag_check():
    """Background job: daily watchdog for the gold McLeod mirror's order status (§143).

    From the 2026-11-01 DST fall-back v4 kept ``status='A'`` on loads McLeod had
    already picked up, while every freshness check stayed green. Compares v4
    against the n8n live feed and emails Diego when more than a handful lag.
    SELECT-only. See app/services/mirror_status_lag_monitor.py.
    """
    try:
        pool = getattr(app.state, "savings_pool", None)
        from app.services.mirror_status_lag_monitor import check_mirror_status_lag

        result = await check_mirror_status_lag(pool)
        logger.info(f"Mirror status-lag check complete: {result}")
    except Exception as e:
        logger.error(f"Mirror status-lag check failed: {e}")


async def _scheduled_v4_freshness_check():
    """Background job: hourly watchdog — is the McLeod → gold load still WRITING v4? (§143)

    2026-11-11: v4 stopped at 23:20 CST while the live feed kept moving, and no
    check watched v4's freshness (the 06:25 status-lag mail reads once a day).
    Alerts once per freeze, mails again when writes resume. SELECT-only.
    See app/services/v4_freshness_monitor.py.
    """
    try:
        pool = getattr(app.state, "savings_pool", None)
        from app.services.v4_freshness_monitor import check_v4_freshness

        # hub_pool keeps the alert memory across deploys (§143 v6).
        result = await check_v4_freshness(pool, hub_pool=getattr(app.state, "pool", None))
        logger.info(f"v4 freshness check complete: {result}")
    except Exception as e:
        logger.error(f"v4 freshness check failed: {e}")


async def _scheduled_keepwarm_check():
    """Background job: daily watchdog for the two keep-warm pingers.

    /api/health stamps a row per pinger in ``keepwarm_pings``; this checks both
    are still beating and emails Diego if one has stalled. It exists because the
    n8n primary (aF3wH6ZpvDFEPXA5) has no failure visibility of its own — a
    silent stop would otherwise surface nowhere until users saw blank reports.
    See app/services/keepwarm_monitor.py.
    """
    try:
        pool = getattr(app.state, "pool", None)
        from app.services.keepwarm_monitor import check_keepwarm

        result = await check_keepwarm(pool)
        logger.info(f"Keep-warm check complete: {result}")
    except Exception as e:
        logger.error(f"Keep-warm check failed: {e}")


async def _scheduled_datalake_warmup():
    """Keep the aivn_datalake_gold shared buffers hot.

    The keep-warm pings only hit ``/api/health`` (no DB), so they wake the
    Render dyno but leave the datalake's Postgres page cache cold — the first
    real user hit on a heavy report then pays a 20-28s cold-scan penalty
    (especially when an external McLeod->gold bulk load has evicted our hot
    pages). This job runs the heaviest ops-portal-overview queries in-process
    every 5 min so those tables' index/heap pages stay resident, turning the
    user's first hit from ~25s into ~1-5s. Best-effort: log-and-swallow.
    """
    pool = getattr(app.state, "savings_pool", None)
    if pool is None:
        return
    # Synthetic admin header — admin bypasses require_report_access (deps.py),
    # so the warmup runs the exact same SQL real users trigger.
    auth = 'Bearer {"sub":"warmup","email":"warmup@internal","name":"warmup","roles":["admin"]}'
    # In-process via ASGITransport, but require_user cannot tell that apart from a
    # network call — so the internal callers must carry the proxy secret too.
    internal_headers = {"authorization": auth}
    if settings.PROXY_SHARED_SECRET:
        internal_headers["x-proxy-secret"] = settings.PROXY_SHARED_SECRET
    endpoints = (
        "/api/custom/ops-portal-overview/actuals",
        "/api/custom/ops-portal-overview/service",
        "/api/custom/ops-portal-overview/by-order",
    )
    try:
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://warmup.internal", timeout=60.0,
        ) as client:
            results = await asyncio.gather(
                *[client.get(ep, headers=internal_headers) for ep in endpoints],
                return_exceptions=True,
            )
        ok = sum(1 for r in results if not isinstance(r, Exception) and r.status_code == 200)
        logger.info(f"Datalake warmup: {ok}/{len(endpoints)} endpoints hot")
    except Exception as e:
        logger.warning(f"Datalake warmup failed: {e}")


async def _backfill_favicons(pool: asyncpg.Pool):
    """Background task: backfill missing favicons without blocking startup."""
    try:
        apps_without_icons = await pool.fetch(
            """SELECT id, url FROM apps
               WHERE is_active = TRUE
                 AND (icon_data IS NULL
                      OR icon_data LIKE 'data:image/png;base64,%')"""
        )
        if not apps_without_icons:
            return
        logger.info(f"Backfilling favicons for {len(apps_without_icons)} apps (background)...")
        from app.routers.admin import _fetch_favicon

        for row in apps_without_icons:
            try:
                icon_data = await _fetch_favicon(row["url"])
                if icon_data:
                    await pool.execute(
                        "UPDATE apps SET icon_data = $1 WHERE id = $2",
                        icon_data,
                        row["id"],
                    )
                    logger.info(f"Favicon backfilled for app {row['id']}")
            except Exception as e:
                logger.warning(f"Favicon backfill failed for {row['url']}: {e}")
    except Exception as e:
        logger.error(f"Favicon backfill task failed: {e}")


async def _set_cst_session(conn: asyncpg.Connection) -> None:
    """Pin every new connection to America/Chicago.

    Render runs containers in UTC and Aiven Postgres defaults the session to UTC
    too. The datalake stores timestamps already in CST, so without this every
    bare ``CURRENT_DATE`` / ``now()`` flips a day early between 18:00–23:59 CST.
    Pairs with ``app.clock.cst_today`` on the Python side.
    """
    await conn.execute("SET TIME ZONE 'America/Chicago'")


# Gold-pool queries give up on a held table lock after this long. 2026-10-23: an
# n8n TRUNCATE+reload of a portal mirror held ACCESS EXCLUSIVE for 94 min, all 8
# gold connections queued behind it, and EVERY gold report timed out — even ones
# that never read that table. Far shorter than command_timeout: a locked table
# costs only its own panels. The scorecard mirrors stopped taking that lock on
# 2026-12-15; this still guards every other gold table.
GOLD_POOL_LOCK_TIMEOUT = "5s"


@asynccontextmanager
async def lifespan(app: FastAPI):
    scheduler = AsyncIOScheduler()

    # This backend is publicly reachable and trusts the identity JSON in the
    # Authorization header. Without the shared secret, anyone can assert
    # roles:["admin"] and read every report — so make an unset value loud rather
    # than a silent fail-open. See config.PROXY_SHARED_SECRET / deps.require_user.
    if settings.PROXY_SHARED_SECRET:
        logger.info("Proxy shared secret: ENFORCED")
    else:
        logger.warning(
            "PROXY_SHARED_SECRET is not set — the API is accepting self-asserted "
            "identities from ANY caller. Set it on Render (and Vercel) to enable "
            "authentication."
        )

    if settings.DATABASE_URL:
        try:
            app.state.pool = await asyncpg.create_pool(
                settings.DATABASE_URL,
                min_size=2,
                max_size=10,
                # Fail fast (just under the proxy's 45s abort) so a runaway/cold
                # query releases its connection instead of hogging the pool.
                command_timeout=40,
                init=_set_cst_session,
            )
            # Ensure apps tables exist
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS apps (
                  id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                  title       TEXT NOT NULL,
                  url         TEXT NOT NULL,
                  description TEXT,
                  icon_data   TEXT,
                  is_active   BOOLEAN DEFAULT TRUE,
                  created_at  TIMESTAMPTZ DEFAULT NOW(),
                  updated_at  TIMESTAMPTZ DEFAULT NOW()
                )
                """
            )
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS app_role_access (
                  role_id  UUID REFERENCES roles(id) ON DELETE CASCADE,
                  app_id   UUID REFERENCES apps(id) ON DELETE CASCADE,
                  PRIMARY KEY (role_id, app_id)
                )
                """
            )
            # Add icon_data column if missing (existing DBs)
            await app.state.pool.execute(
                "ALTER TABLE apps ADD COLUMN IF NOT EXISTS icon_data TEXT"
            )
            # Add note column to reports if missing
            await app.state.pool.execute(
                "ALTER TABLE reports ADD COLUMN IF NOT EXISTS note TEXT"
            )
            # Add use_classic column for reports with Dashboard Bundle objects
            # (e.g. qlik-date-picker) that need classic/app embed mode
            await app.state.pool.execute(
                "ALTER TABLE reports ADD COLUMN IF NOT EXISTS use_classic BOOLEAN DEFAULT FALSE"
            )
            # Code-made reports (not embedded from Qlik) — report_type='custom'
            # + custom_path points to a Next.js route (e.g. /reports/esavings-carriers)
            await app.state.pool.execute(
                "ALTER TABLE reports ADD COLUMN IF NOT EXISTS report_type TEXT DEFAULT 'qlik'"
            )
            await app.state.pool.execute(
                "ALTER TABLE reports ADD COLUMN IF NOT EXISTS custom_path TEXT"
            )
            await app.state.pool.execute(
                "ALTER TABLE reports ALTER COLUMN qlik_app_id DROP NOT NULL"
            )
            # Ensure access_log table exists (for trending & usage tracking)
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS access_log (
                  id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                  user_id     TEXT NOT NULL,
                  report_id   UUID NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
                  accessed_at TIMESTAMPTZ DEFAULT NOW()
                )
                """
            )
            await app.state.pool.execute(
                "CREATE INDEX IF NOT EXISTS idx_access_log_report_date ON access_log(report_id, accessed_at DESC)"
            )
            await app.state.pool.execute(
                "CREATE INDEX IF NOT EXISTS idx_access_log_user ON access_log(user_id, accessed_at DESC)"
            )

            # Per-user preferences. This table predates the startup-DDL
            # pattern and was recorded only in SPEC-DATA (and, until it was
            # deleted on 2026-09-15, prisma/schema.prisma), so a fresh database
            # booted without it and every /user/preferences call 500'd.
            # Favourites (Bruno PDF 2026-08-17) write here on every star click,
            # so it is no longer an optional nicety. UUID[] to match the columns
            # `reports.is_favorited` already probes with `= ANY(...)`.
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS user_preferences (
                  user_id         UUID PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                  pinned_reports  UUID[],
                  recent_reports  UUID[],
                  -- NOT NULL mirrors the live column, which Prisma created
                  -- as `String @default("light")`. Declaring it nullable here
                  -- made a fresh dev database DISAGREE with production, so the
                  -- 2026-08-18 star-click 500 could not reproduce locally.
                  -- Re-verified against live analytics_hub 2026-09-15: both
                  -- sides read NOT NULL DEFAULT 'light' (§71).
                  theme           TEXT NOT NULL DEFAULT 'light'
                )
                """
            )

            # Admin Aging Category (2026-12-04): per-order "why unbilled".
            # Own try: this lifespan block shares ONE handler that drops the
            # pool, and a failed CREATE must cost only the Category column
            # (the read merge fails soft), never the whole portal.
            try:
                await app.state.pool.execute(admin_cashflow_category.DDL)
            except Exception as e:
                logger.warning(f"aging_order_category DDL failed: {type(e).__name__}: {e}")

            # KAM Performance - DFW (2026-05-19): per-user scratchpad tables.
            # Bruno's PDF: Tabs 1/4/5 are editable, Tab 3 has a free-text note.
            # Tabs 2 & 3 read data through ops-customer-score / xray-dfw-mng.
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS kam_scorecards (
                  id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                  user_id             TEXT NOT NULL,
                  customer            TEXT NOT NULL,
                  scorecard_date      DATE NOT NULL,
                  scorecard_frequency TEXT NOT NULL,
                  percentage          NUMERIC(6,2),
                  image_data          TEXT,
                  image_name          TEXT,
                  image_mime          TEXT,
                  uploaded_by_email   TEXT,
                  uploaded_by_name    TEXT,
                  created_at          TIMESTAMPTZ DEFAULT NOW(),
                  updated_at          TIMESTAMPTZ DEFAULT NOW()
                )
                """
            )
            await app.state.pool.execute(
                "CREATE INDEX IF NOT EXISTS idx_kam_scorecards_user ON kam_scorecards(user_id, scorecard_date DESC)"
            )
            # Backfill for databases created before the Bruno 2026-08-10 round
            # (numeric "Percentage" column + image upload).
            #
            # Guarded TWICE, deliberately:
            #  * outer — this whole lifespan block shares ONE `try` whose
            #    handler sets `pool = None`; an unguarded failure here would
            #    skip seeding and take the entire portal DB-less on a warning.
            #  * per statement — a shared try would let one failure (lock wait,
            #    statement timeout) skip the remaining ALTERs, leaving the table
            #    half-migrated. Every KAM-scorecard endpoint then 500s with
            #    `column "image_data" does not exist`, breaking a tab that
            #    worked fine before the deploy.
            for _stmt in (
                "ALTER TABLE kam_scorecards ADD COLUMN IF NOT EXISTS percentage NUMERIC(6,2)",
                "ALTER TABLE kam_scorecards ADD COLUMN IF NOT EXISTS image_data TEXT",
                "ALTER TABLE kam_scorecards ADD COLUMN IF NOT EXISTS image_name TEXT",
                "ALTER TABLE kam_scorecards ADD COLUMN IF NOT EXISTS image_mime TEXT",
                "ALTER TABLE kam_scorecards ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ DEFAULT NOW()",
            ):
                try:
                    await app.state.pool.execute(_stmt)
                except Exception as e:
                    logger.warning(f"kam_scorecards backfill failed [{_stmt}]: {e}")
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS kam_customer_dev (
                  id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                  user_id           TEXT NOT NULL,
                  contact_name      TEXT NOT NULL,
                  last_day_spoke    DATE,
                  opportunity_areas TEXT DEFAULT '',
                  action_plan       TEXT DEFAULT '',
                  created_at        TIMESTAMPTZ DEFAULT NOW(),
                  updated_at        TIMESTAMPTZ DEFAULT NOW()
                )
                """
            )
            await app.state.pool.execute(
                "CREATE INDEX IF NOT EXISTS idx_kam_customer_dev_user ON kam_customer_dev(user_id, last_day_spoke DESC NULLS LAST)"
            )
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS kam_team_dev (
                  id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                  user_id         TEXT NOT NULL,
                  team_member     TEXT NOT NULL,
                  last_one_on_one TEXT DEFAULT '',
                  specific_area   TEXT DEFAULT '',
                  action_plan     TEXT DEFAULT '',
                  created_at      TIMESTAMPTZ DEFAULT NOW(),
                  updated_at      TIMESTAMPTZ DEFAULT NOW()
                )
                """
            )
            await app.state.pool.execute(
                "CREATE INDEX IF NOT EXISTS idx_kam_team_dev_user ON kam_team_dev(user_id, updated_at DESC)"
            )
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS kam_top_lanes_notes (
                  user_id    TEXT PRIMARY KEY,
                  notes      TEXT NOT NULL DEFAULT '',
                  updated_at TIMESTAMPTZ DEFAULT NOW()
                )
                """
            )
            # Booker Performance Scorecard (Bruno PDF 2026-08-10) — the
            # "Action Plan" box. One row per user, same shape as
            # kam_top_lanes_notes.
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS booker_scorecard_notes (
                  user_id    TEXT PRIMARY KEY,
                  notes      TEXT NOT NULL DEFAULT '',
                  updated_at TIMESTAMPTZ DEFAULT NOW()
                )
                """
            )
            # Keep-warm heartbeat ledger — one row per pinger, written by
            # /api/health. Feeds daily_keepwarm_check (services/keepwarm_monitor.py),
            # which is the ONLY visibility we have that the n8n primary is alive:
            # workflow aF3wH6ZpvDFEPXA5 has saveDataSuccessExecution="none" and no
            # errorWorkflow, so a silent stop surfaces nowhere in n8n itself.
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS keepwarm_pings (
                  source          TEXT PRIMARY KEY,
                  last_seen       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                  ping_count      BIGINT      NOT NULL DEFAULT 1,
                  max_gap_seconds INTEGER     NOT NULL DEFAULT 0,
                  window_start    TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
            # KAM round 2 (2026-05-26): per-lane editable annotations for the
            # new Worst-10-Lanes and Carrier-Sales tabs. Keyed by (user_id,
            # lane_key) so a KAM's expiration dates / action plans / comments
            # stick to the lane even as the worst-lane list reshuffles.
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS kam_worst_lane_notes (
                  user_id         TEXT NOT NULL,
                  lane_key        TEXT NOT NULL,
                  expiration_date DATE,
                  action_plan     TEXT NOT NULL DEFAULT '',
                  updated_at      TIMESTAMPTZ DEFAULT NOW(),
                  PRIMARY KEY (user_id, lane_key)
                )
                """
            )
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS kam_carrier_comments (
                  user_id    TEXT NOT NULL,
                  lane_key   TEXT NOT NULL,
                  comments   TEXT NOT NULL DEFAULT '',
                  updated_at TIMESTAMPTZ DEFAULT NOW(),
                  PRIMARY KEY (user_id, lane_key)
                )
                """
            )
            # KAM Carrier Sales (Bruno PDF 2026-07-20): the Carrier Sales tab is
            # now a fully-manual per-user table — no datalake auto-populate. Every
            # column (lane, carrier, cost, moves, comments) is user-entered; rows
            # are private (user_id scoped) like customer-dev / team-dev.
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS kam_carrier_sales (
                  id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                  user_id    TEXT NOT NULL,
                  lane       TEXT NOT NULL DEFAULT '',
                  carrier    TEXT NOT NULL DEFAULT '',
                  cost       NUMERIC,
                  moves      INTEGER,
                  comments   TEXT NOT NULL DEFAULT '',
                  created_at TIMESTAMPTZ DEFAULT NOW(),
                  updated_at TIMESTAMPTZ DEFAULT NOW()
                )
                """
            )
            await app.state.pool.execute(
                "CREATE INDEX IF NOT EXISTS idx_kam_carrier_sales_user ON kam_carrier_sales(user_id, updated_at DESC)"
            )

            # Bonus Calculator (2026-05-24): HR-editable roster / afterhours /
            # FX settings / month-lock. Team metrics come from the live datalake;
            # these tables hold the HR data McLeod can't provide. Seeded once
            # from the package template (see services/bonus_defaults.py).
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS bonus_roster (
                  id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                  team_id       TEXT NOT NULL,
                  employee_name TEXT NOT NULL,
                  role          TEXT NOT NULL,
                  salary_mxn    NUMERIC NOT NULL DEFAULT 0,
                  sort_order    INTEGER NOT NULL DEFAULT 0,
                  created_at    TIMESTAMPTZ DEFAULT NOW()
                )
                """
            )
            await app.state.pool.execute(
                "CREATE INDEX IF NOT EXISTS idx_bonus_roster_team ON bonus_roster(team_id, sort_order)"
            )
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS bonus_afterhours (
                  id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                  shift_group    TEXT NOT NULL,
                  employee_name  TEXT NOT NULL,
                  salary_mxn     NUMERIC NOT NULL DEFAULT 0,
                  receives_bonus BOOLEAN NOT NULL DEFAULT TRUE,
                  sort_order     INTEGER NOT NULL DEFAULT 0,
                  created_at     TIMESTAMPTZ DEFAULT NOW()
                )
                """
            )
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS bonus_settings (
                  period_key TEXT PRIMARY KEY,
                  team_fx    NUMERIC NOT NULL,
                  night_fx   NUMERIC NOT NULL,
                  updated_by TEXT,
                  updated_at TIMESTAMPTZ DEFAULT NOW()
                )
                """
            )
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS bonus_period_lock (
                  period_key  TEXT PRIMARY KEY,
                  status      TEXT NOT NULL DEFAULT 'open',
                  approved_by TEXT,
                  approved_at TIMESTAMPTZ
                )
                """
            )
            # Immutable monthly snapshot (Bruno 2026-05-28). Finalized at the
            # cutoff (6th of the next month 23:59 CST) by daily_bonus_history_finalize.
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS bonus_history (
                  period_key      TEXT NOT NULL,
                  team_id         TEXT NOT NULL,
                  team_name       TEXT NOT NULL,
                  profit_usd      NUMERIC NOT NULL,
                  total_bonus_usd NUMERIC NOT NULL,
                  pct_bonus       NUMERIC,
                  finalized_at    TIMESTAMPTZ DEFAULT NOW(),
                  PRIMARY KEY (period_key, team_id)
                )
                """
            )
            # ---- Bonus Calculator – DFW (Bruno PDF 2026-08-20) ----------
            # SEPARATE tables, not a discriminator column on the ones above.
            # `bonus_settings` / `bonus_period_lock` are PK'd on `period_key`
            # alone with ON CONFLICT DO UPDATE, so a shared table would let the
            # DFW page silently overwrite the corporate FX rate and month
            # approval for that period. This is live payroll: a new table
            # cannot corrupt an existing row.
            for _bonus_ddl in (
                """
                CREATE TABLE IF NOT EXISTS bonus_dfw_roster (
                  id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                  team_id       TEXT NOT NULL,
                  employee_name TEXT NOT NULL,
                  role          TEXT NOT NULL,
                  salary_mxn    NUMERIC NOT NULL DEFAULT 0,
                  sort_order    INTEGER NOT NULL DEFAULT 0,
                  created_at    TIMESTAMPTZ DEFAULT NOW()
                )
                """,
                "CREATE INDEX IF NOT EXISTS idx_bonus_dfw_roster_team"
                " ON bonus_dfw_roster(team_id, sort_order)",
                """
                CREATE TABLE IF NOT EXISTS bonus_dfw_afterhours (
                  id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                  shift_group    TEXT NOT NULL,
                  employee_name  TEXT NOT NULL,
                  salary_mxn     NUMERIC NOT NULL DEFAULT 0,
                  receives_bonus BOOLEAN NOT NULL DEFAULT TRUE,
                  sort_order     INTEGER NOT NULL DEFAULT 0,
                  created_at     TIMESTAMPTZ DEFAULT NOW()
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS bonus_dfw_settings (
                  period_key TEXT PRIMARY KEY,
                  team_fx    NUMERIC NOT NULL,
                  night_fx   NUMERIC NOT NULL,
                  updated_by TEXT,
                  updated_at TIMESTAMPTZ DEFAULT NOW()
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS bonus_dfw_period_lock (
                  period_key  TEXT PRIMARY KEY,
                  status      TEXT NOT NULL DEFAULT 'open',
                  approved_by TEXT,
                  approved_at TIMESTAMPTZ
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS bonus_dfw_history (
                  period_key      TEXT NOT NULL,
                  team_id         TEXT NOT NULL,
                  team_name       TEXT NOT NULL,
                  profit_usd      NUMERIC NOT NULL,
                  total_bonus_usd NUMERIC NOT NULL,
                  pct_bonus       NUMERIC,
                  finalized_at    TIMESTAMPTZ DEFAULT NOW(),
                  PRIMARY KEY (period_key, team_id)
                )
                """,
                # The report as approved (2026-11-05, bonus_paid_record.py). One
                # table per calculator; a re-approval adds a row, none is deleted.
                """
                CREATE TABLE IF NOT EXISTS bonus_paid_snapshot (
                  id          BIGSERIAL PRIMARY KEY,
                  period_key  TEXT NOT NULL,
                  report_json JSONB NOT NULL,
                  approved_by TEXT,
                  approved_at TIMESTAMPTZ NOT NULL
                )
                """,
                """
                CREATE INDEX IF NOT EXISTS idx_bonus_paid_snapshot_period
                  ON bonus_paid_snapshot (period_key, id DESC)
                """,
                """
                CREATE TABLE IF NOT EXISTS bonus_dfw_paid_snapshot (
                  id          BIGSERIAL PRIMARY KEY,
                  period_key  TEXT NOT NULL,
                  report_json JSONB NOT NULL,
                  approved_by TEXT,
                  approved_at TIMESTAMPTZ NOT NULL
                )
                """,
                """
                CREATE INDEX IF NOT EXISTS idx_bonus_dfw_paid_snapshot_period
                  ON bonus_dfw_paid_snapshot (period_key, id DESC)
                """,
            ):
                await app.state.pool.execute(_bonus_ddl)

            # Effective dating (2026-10-31): a roster / afterhours row is a
            # member of month P iff (from IS NULL OR from <= P) AND (to IS NULL
            # OR to >= P), both first-of-month. Without it every month read
            # every row — an October hire was paid in every earlier month. NULL
            # = "since always" / "still open", so existing rows are unchanged.
            # No DEFAULT on purpose: the write path always sets from.
            for _bonus_tbl in (
                "bonus_roster", "bonus_dfw_roster", "bonus_afterhours", "bonus_dfw_afterhours",
            ):
                await app.state.pool.execute(
                    f"ALTER TABLE {_bonus_tbl}"
                    " ADD COLUMN IF NOT EXISTS effective_from DATE NULL,"
                    " ADD COLUMN IF NOT EXISTS effective_to DATE NULL"
                )
                await app.state.pool.execute(
                    f"""
                    DO $$ BEGIN
                      IF NOT EXISTS (
                        SELECT 1 FROM pg_constraint WHERE conname = '{_bonus_tbl}_effective_chk'
                      ) THEN
                        ALTER TABLE {_bonus_tbl} ADD CONSTRAINT {_bonus_tbl}_effective_chk CHECK (
                          (effective_from IS NULL OR effective_from = date_trunc('month', effective_from)::date)
                          AND (effective_to IS NULL OR effective_to = date_trunc('month', effective_to)::date)
                          AND (effective_from IS NULL OR effective_to IS NULL OR effective_to >= effective_from)
                        );
                      END IF;
                    END $$;
                    """
                )

            try:
                from app.services.bonus_defaults import seed_bonus_data

                await seed_bonus_data(app.state.pool)
            except Exception as e:  # noqa: BLE001
                logger.warning(f"Bonus Calculator seed skipped: {e}")

            # Division Payment Calculator (Bruno PDF 2026-08-13) — portal-owned
            # tables. A&O's GL deduction lines live in the accounting system, not
            # in any datalake we can reach, and the PDF specifies Revenue /
            # Carrier Cost as operator inputs — so this report owns its data the
            # way the Bonus Calculator owns its roster.
            #
            # Money is NUMERIC, never float: April 2026 already exercises cents
            # (4,867,010.58) and its corporate gain (121,675.26) comes out of a
            # sub-cent intermediate (79,001.4425 + 42,673.82).
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS dpc_months (
                  id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                  year         INTEGER      NOT NULL,
                  month        TEXT         NOT NULL,
                  month_label  TEXT         NOT NULL,
                  revenue      NUMERIC(16,2) NOT NULL DEFAULT 0,
                  carrier_cost NUMERIC(16,2) NOT NULL DEFAULT 0,
                  profit       NUMERIC(16,2) NOT NULL DEFAULT 0,
                  sort_order   INTEGER      NOT NULL DEFAULT 0,
                  updated_by   TEXT,
                  created_at   TIMESTAMPTZ DEFAULT NOW(),
                  updated_at   TIMESTAMPTZ DEFAULT NOW(),
                  UNIQUE (year, month)
                )
                """
            )
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS dpc_gl_accounts (
                  id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                  month_id    UUID NOT NULL REFERENCES dpc_months(id) ON DELETE CASCADE,
                  code        TEXT NOT NULL DEFAULT '',
                  category    TEXT NOT NULL,
                  description TEXT NOT NULL DEFAULT '',
                  amount      NUMERIC(16,2) NOT NULL DEFAULT 0,
                  included    BOOLEAN NOT NULL DEFAULT TRUE,
                  is_custom   BOOLEAN NOT NULL DEFAULT FALSE,
                  sort_order  INTEGER NOT NULL DEFAULT 0,
                  created_by  TEXT,
                  created_at  TIMESTAMPTZ DEFAULT NOW(),
                  updated_at  TIMESTAMPTZ DEFAULT NOW()
                )
                """
            )
            await app.state.pool.execute(
                "CREATE INDEX IF NOT EXISTS idx_dpc_gl_month ON dpc_gl_accounts(month_id, sort_order)"
            )
            # Approved archive — the frozen baseline every recalculation
            # compares against. Append-only in spirit: re-approving a month
            # overwrites its archive, but recalcs keep their own snapshot copy,
            # so a re-approval can never move a settled differential.
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS dpc_snapshots (
                  id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                  year           INTEGER NOT NULL,
                  month          TEXT    NOT NULL,
                  month_label    TEXT    NOT NULL,
                  revenue        NUMERIC(16,2) NOT NULL,
                  carrier_cost   NUMERIC(16,2) NOT NULL,
                  profit         NUMERIC(16,2) NOT NULL,
                  margin_pct     NUMERIC(10,4) NOT NULL,
                  gl_deductions  NUMERIC(16,2) NOT NULL,
                  penalty_fee    NUMERIC(16,2) NOT NULL,
                  corporate_gain NUMERIC(16,2) NOT NULL,
                  net_payment    NUMERIC(16,2) NOT NULL,
                  snapshot_date  DATE,
                  approved_by    TEXT,
                  approved_at    TIMESTAMPTZ DEFAULT NOW(),
                  UNIQUE (year, month)
                )
                """
            )
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS dpc_recalcs (
                  recalc_key               TEXT PRIMARY KEY,
                  year                     INTEGER NOT NULL,
                  month                    TEXT    NOT NULL,
                  month_label              TEXT    NOT NULL,
                  applied_to_month         TEXT    NOT NULL,
                  applied_to_month_label   TEXT    NOT NULL,
                  recalc_date              DATE,
                  status                   TEXT    NOT NULL DEFAULT 'pending',
                  previously_recalculated  BOOLEAN NOT NULL DEFAULT FALSE,
                  prior_recalc_net_payment NUMERIC(16,2),
                  snapshot                 JSONB   NOT NULL,
                  tms_update               JSONB   NOT NULL,
                  diff                     JSONB   NOT NULL,
                  note                     TEXT    NOT NULL DEFAULT '',
                  note_updated_by          TEXT,
                  note_updated_at          TIMESTAMPTZ,
                  created_at               TIMESTAMPTZ DEFAULT NOW()
                )
                """
            )
            await app.state.pool.execute(
                "CREATE INDEX IF NOT EXISTS idx_dpc_recalcs_applied "
                "ON dpc_recalcs(year, applied_to_month)"
            )
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS dpc_audit_loads (
                  id                    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                  recalc_key            TEXT NOT NULL REFERENCES dpc_recalcs(recalc_key) ON DELETE CASCADE,
                  load_number           TEXT NOT NULL,
                  client                TEXT NOT NULL DEFAULT '',
                  change_type           TEXT NOT NULL DEFAULT '',
                  change_description    TEXT NOT NULL DEFAULT '',
                  original_revenue      NUMERIC(16,2) NOT NULL DEFAULT 0,
                  updated_revenue       NUMERIC(16,2) NOT NULL DEFAULT 0,
                  original_carrier_cost NUMERIC(16,2) NOT NULL DEFAULT 0,
                  updated_carrier_cost  NUMERIC(16,2) NOT NULL DEFAULT 0,
                  revenue_delta         NUMERIC(16,2) NOT NULL DEFAULT 0,
                  cost_delta            NUMERIC(16,2) NOT NULL DEFAULT 0,
                  audit_date            DATE,
                  UNIQUE (recalc_key, load_number)
                )
                """
            )
            # Bruno PDF 2026-10-05 — A&O inputs now come from v4 (TEAM-DFW), so
            # the stored revenue/carrier_cost/profit columns are legacy. A
            # manual value lives in its own *_override column (NULL = use v4),
            # which is what lets the UI flag an overridden month and reset it.
            # GL rows are soft-deleted (`deleted_at`) because every row is now
            # deletable and the seeder refills a month that has ZERO rows.
            await app.state.pool.execute(
                """
                ALTER TABLE dpc_months
                  ADD COLUMN IF NOT EXISTS revenue_override      NUMERIC(16,2),
                  ADD COLUMN IF NOT EXISTS carrier_cost_override NUMERIC(16,2),
                  ADD COLUMN IF NOT EXISTS profit_override       NUMERIC(16,2),
                  ADD COLUMN IF NOT EXISTS override_updated_by   TEXT,
                  ADD COLUMN IF NOT EXISTS override_updated_at   TIMESTAMPTZ
                """
            )
            await app.state.pool.execute(
                """
                ALTER TABLE dpc_gl_accounts
                  ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ,
                  ADD COLUMN IF NOT EXISTS deleted_by TEXT
                """
            )
            # Month close (10th of the following month): one row per closed
            # month + every TEAM-DFW order frozen at that moment. Written by
            # `daily_dpc_cutoff_snapshot`; the Recalculations tab diffs live v4
            # against it. Like the headcount snapshot, it CANNOT be rebuilt
            # later — v4 only holds the current state of an order.
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS dpc_cutoffs (
                  year         INTEGER NOT NULL,
                  month        TEXT    NOT NULL,
                  month_label  TEXT    NOT NULL,
                  cutoff_date  DATE    NOT NULL,
                  captured_at  TIMESTAMPTZ NOT NULL,
                  revenue      NUMERIC(16,2) NOT NULL,
                  carrier_cost NUMERIC(16,2) NOT NULL,
                  profit       NUMERIC(16,2) NOT NULL,
                  order_count  INTEGER NOT NULL,
                  note             TEXT NOT NULL DEFAULT '',
                  note_updated_by  TEXT,
                  note_updated_at  TIMESTAMPTZ,
                  PRIMARY KEY (year, month)
                )
                """
            )
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS dpc_cutoff_orders (
                  year              INTEGER NOT NULL,
                  month             TEXT    NOT NULL,
                  order_id          TEXT    NOT NULL,
                  company_id        TEXT    NOT NULL,
                  customer_id       TEXT,
                  customer_name     TEXT,
                  total_charge      NUMERIC(16,2) NOT NULL,
                  total_carrier_pay NUMERIC(16,2) NOT NULL,
                  margin_amt        NUMERIC(16,2) NOT NULL,
                  PRIMARY KEY (year, month, order_id, company_id),
                  FOREIGN KEY (year, month) REFERENCES dpc_cutoffs(year, month) ON DELETE CASCADE
                )
                """
            )
            # Monthly headcount snapshot (Exec Meeting – Recruitment turnover).
            # Portal-owned, like dpc_* — the time-off DB is read-only to us and
            # is a CURRENT-STATE table that drops departed staff, so a past
            # month's headcount cannot be reconstructed from it afterwards. One
            # row per (month, department); see services/headcount_snapshot.py.
            await app.state.pool.execute(
                """
                CREATE TABLE IF NOT EXISTS headcount_snapshots (
                  snapshot_month DATE        NOT NULL,
                  department     TEXT        NOT NULL,
                  headcount      INTEGER     NOT NULL,
                  captured_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                  PRIMARY KEY (snapshot_month, department)
                )
                """
            )

            # Team Monthly Projection history (request 2026-08-25) — the HIGH,
            # the LOW and the % variation of Proj. Profit within a month, plus
            # weekly actuals kept for ever for seasonality. Portal-owned for
            # the same reason headcount is: the live value is recomputed every
            # day and its path is otherwise unrecoverable. See
            # services/projection_history.py for why a replay is allowed to
            # seed history but is never allowed to overwrite an observed row.
            from app.services.projection_history import (
                PROJECTION_HISTORY_DDL,
                PROJECTION_HISTORY_INDEX_DDL,
                WEEKLY_ACTUALS_DDL,
            )

            await app.state.pool.execute(PROJECTION_HISTORY_DDL)
            await app.state.pool.execute(PROJECTION_HISTORY_INDEX_DDL)
            await app.state.pool.execute(WEEKLY_ACTUALS_DDL)

            # Collections Settlement Forecast (request 2026-10-27) — the daily
            # stored forecast behind the accuracy tab; a forecast recomputed
            # later cannot say what was forecast then.
            from app.services.cash_forecast_snapshot import SNAPSHOT_DDL

            await app.state.pool.execute(SNAPSHOT_DDL)

            # Cash Flow table (request 2026-12-07): Finance's manual adjustments
            # + the Monday week locks. Own try each: a failed CREATE costs only
            # that column / the history, never the hub pool.
            from app.services.cash_forecast_store import ADJUSTMENT_DDL, LOCK_DDL

            for _name, _ddl in (("cash_forecast_adjustment", ADJUSTMENT_DDL),
                                ("cash_forecast_week_lock", LOCK_DDL)):
                try:
                    await app.state.pool.execute(_ddl)
                except Exception as e:
                    logger.warning(f"{_name} DDL failed: {type(e).__name__}: {e}")

            # Ops Portal "By Lane" Origin/Dest Rejection % (Bruno 2026-10-16
            # R6) — portal-owned 24 h cache of SONAR coverage-guide readings.
            # SONAR's 100 req/min is ACCOUNT-WIDE (shared with the quoting
            # portal); without this every page view would spend it.
            # Own try: a failure here must degrade the Rejection % columns to
            # "—", not fall through to the outer except that drops the WHOLE
            # hub pool (review 2026-10-16). read_cache failures are swallowed.
            try:
                from app.services.sonar_coverage import SONAR_REJECTION_CACHE_DDL

                await app.state.pool.execute(SONAR_REJECTION_CACHE_DDL)
            except Exception as e:  # noqa: BLE001
                logger.warning(f"SONAR rejection cache DDL skipped: {type(e).__name__}")

            # Customer load-status e-mails (PCA, 2026-10-20) — the send-once
            # log. Own try: without it the job refuses to send (no duplicate
            # guarantee), but nothing else in the hub may degrade.
            try:
                from app.services.customer_status_email.sender import LOG_DDL

                await app.state.pool.execute(LOG_DDL)
            except Exception as e:  # noqa: BLE001
                logger.error(f"customer_status_email_log DDL failed: {type(e).__name__}: {e}")

            # Gold-freshness watchdog memory (§143 v6, 2026-11-11) — survives a
            # deploy inside a freeze. Own try: without it the job falls back to
            # in-process memory, it never stops alerting.
            try:
                from app.services.v4_freshness_state import STATE_DDL as GF_STATE_DDL

                await app.state.pool.execute(GF_STATE_DDL)
            except Exception as e:  # noqa: BLE001
                logger.error(f"gold_freshness_alert_state DDL failed: {type(e).__name__}: {e}")

            # Attrition → Pipedrive (2026-10-22) — the act-once log + run log.
            # Own try: without it the job cannot claim and acts on nobody.
            try:
                from app.services.attrition_pipedrive.runner import LOG_DDL as AP_LOG_DDL

                await app.state.pool.execute(AP_LOG_DDL)
            except Exception as e:  # noqa: BLE001
                logger.error(f"attrition_pipedrive_log DDL failed: {type(e).__name__}: {e}")

            # Customer Lifespan (#69, request 2026-10-29) — the portal-owned
            # order history (workbook 2016-2020 + hourly v4 mirror), the view the
            # report reads, and the sync log.
            # Own try: a failure here must not drop the hub pool.
            try:
                from app.services.customer_lifespan_store import DDL as CL_DDL

                # lock_timeout: CREATE OR REPLACE VIEW takes an exclusive lock on the view —
                # never queue the still-running instance's reads behind a deploy (review).
                async with app.state.pool.acquire() as conn, conn.transaction():
                    await conn.execute("SET LOCAL lock_timeout = '5s'")
                    for stmt in CL_DDL:
                        await conn.execute(stmt)
            except Exception as e:  # noqa: BLE001
                logger.error(f"customer_lifespan DDL failed: {type(e).__name__}: {e}")

            try:
                from app.services.division_payment_defaults import seed_division_payment

                await seed_division_payment(app.state.pool)
            except Exception as e:  # noqa: BLE001
                logger.warning(f"Division Payment Calculator seed skipped: {e}")

            # Auto-seed if no role-report mappings exist
            count = await app.state.pool.fetchval(
                "SELECT COUNT(*) FROM role_report_access"
            )
            if count == 0:
                logger.info("No role-report mappings found, running seed...")
                from app.services.seed import seed_all

                await seed_all()

            # Always idempotently upsert code-made (custom) reports so new
            # entries added to CUSTOM_REPORTS ship on the next deploy — the
            # full seed_all only runs once (when role_report_access is empty).
            try:
                from app.services.seed import seed_custom_reports

                n = await seed_custom_reports(app.state.pool)
                logger.info(f"Custom reports upserted: {n}")
            except Exception as e:
                logger.warning(f"Custom-reports upsert skipped: {e}")

            # Schedule favicon backfill as background task (not blocking startup)
            asyncio.create_task(_backfill_favicons(app.state.pool))
        except Exception as e:
            logger.warning(f"Database startup error: {e}. Running without DB.")
            app.state.pool = None
    else:
        app.state.pool = None

    # Second pool for the aivn_datalake_gold DB (carrier savings source)
    if settings.SAVINGS_DATABASE_URL:
        try:
            app.state.savings_pool = await asyncpg.create_pool(
                settings.SAVINGS_DATABASE_URL,
                # This pool now backs ~23 code-made reports (the whole exec/ops
                # suite). Heavy pages (ops-portal-overview) fan out 10-15 panels
                # concurrently, so 4 connections starved the queue. 2/8 + a
                # 42s command_timeout (just under the proxy's 45s abort) lets
                # slow/cold queries fail fast and free their connection.
                min_size=2,
                max_size=8,
                command_timeout=42,
                server_settings={"lock_timeout": GOLD_POOL_LOCK_TIMEOUT},
                init=_set_cst_session,
            )
            logger.info(
                "Datalake (gold) pool connected — powers the exec/ops report suite (~23 reports)"
            )
        except Exception as e:
            logger.warning(
                f"Datalake (gold) DB connect failed: {e}. "
                "eSavings & Budget Follow Up will 503."
            )
            app.state.savings_pool = None
    else:
        app.state.savings_pool = None

    # Third pool for automations_db (n8n-produced tables, e.g.
    # contract_performance_analysis -> Track Award Loads).
    if settings.AUTOMATIONS_DATABASE_URL:
        try:
            app.state.automations_pool = await asyncpg.create_pool(
                settings.AUTOMATIONS_DATABASE_URL,
                min_size=1,
                max_size=4,
                command_timeout=40,
                init=_set_cst_session,
            )
            logger.info(
                "Automations pool connected — powers Track Award Loads"
            )
        except Exception as e:
            logger.warning(
                f"Automations DB connect failed: {e}. Track Award Loads will 503."
            )
            app.state.automations_pool = None
    else:
        app.state.automations_pool = None

    # Fourth pool for it_route — IT ROUTE, which replaced FreshService on
    # 2026-08-24. Powers IT Tickets Mgmt. (Was fresh_services_unlk, frozen
    # 2026-04-15 when the FreshService relationship ended.)
    if settings.IT_ROUTE_DATABASE_URL:
        try:
            app.state.itroute_pool = await asyncpg.create_pool(
                settings.IT_ROUTE_DATABASE_URL,
                min_size=1,
                max_size=4,
                command_timeout=40,
                init=_set_cst_session,
            )
            logger.info("IT ROUTE pool connected — powers IT Tickets Mgmt")
        except Exception as e:
            logger.warning(
                f"IT ROUTE DB connect failed: {e}. IT Tickets Mgmt will 503."
            )
            app.state.itroute_pool = None
    else:
        app.state.itroute_pool = None

    # Pool for modern_pricing_portal (the quoting portal's own DB). Read-only,
    # SELECT on spot_report_condensed + fuel_diesel_weekly + fuel_diesel_forecast
    # only (fuel GRANTs 2026-10-31 — the Ops Portal "Fuel" measure). Powers the
    # HD Spot report's funnel half; the money half comes from the gold pool and
    # is merged in Python (the two are separate databases — no dblink/fdw, §56).
    if settings.PRICING_DATABASE_URL:
        try:
            # max_size raised 4 -> 8 for Production SPOTS Trends (2026-09-21).
            # HD Spot fans out 2 queries; the trends page opens with filters +
            # summary + trend + breakdown + freshness. At 4 the fifth waits, and
            # a page that queues behind its own panels is how the gold pool was
            # starved past the proxy's 45s abort (§43.2).
            app.state.pricing_pool = await asyncpg.create_pool(
                settings.PRICING_DATABASE_URL,
                min_size=1,
                max_size=8,
                command_timeout=40,
                init=_set_cst_session,
            )
            logger.info(
                "Pricing portal pool connected — powers HD Spot + "
                "Production SPOTS Trends"
            )
        except Exception as e:
            logger.warning(
                f"Pricing portal DB connect failed: {e}. HD Spot and "
                f"Production SPOTS Trends will 503."
            )
            app.state.pricing_pool = None
    else:
        app.state.pricing_pool = None

    # Fifth pool for unilink_portal_ap (the AP_module app's own DB — carriers +
    # fmcsa_sms_data). Read-only. Powers the Carrier SMS Score report.
    if settings.AP_DATABASE_URL:
        try:
            app.state.ap_pool = await asyncpg.create_pool(
                settings.AP_DATABASE_URL,
                min_size=1,
                max_size=4,
                command_timeout=40,
                init=_set_cst_session,
            )
            logger.info(
                "Carrier (AP) pool connected — powers Carrier SMS Score"
            )
        except Exception as e:
            logger.warning(
                f"Carrier (AP) DB connect failed: {e}. Carrier SMS Score will 503."
            )
            app.state.ap_pool = None
    else:
        app.state.ap_pool = None

    # Optional read-only pool for UNLK-Financial's exchange_rates (Banxico FIX =
    # DOF). Used only to PREFILL a suggested FX on Bonus Calculator; HR's pinned
    # rate is authoritative, so the report works fine when this is unset.
    if settings.FINANCIAL_DATABASE_URL:
        try:
            app.state.financial_pool = await asyncpg.create_pool(
                settings.FINANCIAL_DATABASE_URL,
                min_size=1,
                max_size=3,
                command_timeout=40,
                init=_set_cst_session,
            )
            logger.info("Financial pool connected — Collections Settlement Forecast + Bonus FX")
        except Exception as e:
            logger.warning(
                f"Financial DB connect failed: {e}. Bonus Calculator FX suggestion disabled."
            )
            app.state.financial_pool = None
    else:
        app.state.financial_pool = None

    # cashflow_prod (McLeod cash-flow mirror, unilink-apps-postgres — a
    # DIFFERENT server from Aiven). Read-only, SELECT on customer_info only.
    # Powers the Ops Portal "Cust Credit" tab; unset or down = that tab 503s.
    if settings.CASHFLOW_DATABASE_URL:
        try:
            app.state.cashflow_pool = await asyncpg.create_pool(
                settings.CASHFLOW_DATABASE_URL,
                min_size=1,
                max_size=2,
                command_timeout=20,
                init=_set_cst_session,
            )
            logger.info("Cashflow pool connected — Ops Portal Cust Credit tab")
        except Exception as e:
            logger.warning(
                f"Cashflow DB connect failed: {type(e).__name__}. Cust Credit tab will 503."
            )
            app.state.cashflow_pool = None
    else:
        app.state.cashflow_pool = None

    # sales_agent (the AI sales agent's own DB, Aiven). Read-only role
    # spaceqlik_salesagent_ro. Powers Sales-Bot Performance; unset or down =
    # that report 503s.
    if settings.SALES_AGENT_DATABASE_URL:
        try:
            app.state.sales_agent_pool = await asyncpg.create_pool(
                settings.SALES_AGENT_DATABASE_URL,
                min_size=1,
                max_size=3,
                command_timeout=30,
                init=_set_cst_session,
            )
            logger.info("Sales agent pool connected — Sales-Bot Performance")
        except Exception as e:
            logger.warning(
                f"Sales agent DB connect failed: {type(e).__name__}. Sales-Bot Performance will 503."
            )
            app.state.sales_agent_pool = None
    else:
        app.state.sales_agent_pool = None

    # Pool for recruit_unilink (the Jobs portal's own DB). Read-only, SELECT on
    # "Position" and "FreshServiceTicket" only. Powers the open-roles and
    # offboarding halves of Exec Meeting – Recruitment; the people half comes
    # from the time-off pool and is merged in Python (separate databases — no
    # dblink/fdw, §56).
    if settings.RECRUIT_DATABASE_URL:
        try:
            app.state.recruit_pool = await asyncpg.create_pool(
                settings.RECRUIT_DATABASE_URL,
                min_size=1,
                max_size=4,
                command_timeout=40,
                init=_set_cst_session,
            )
            logger.info("Recruit pool connected — powers Exec Meeting – Recruitment")
        except Exception as e:
            logger.warning(
                f"Recruit DB connect failed: {e}. Exec Meeting – Recruitment will 503."
            )
            app.state.recruit_pool = None
    else:
        app.state.recruit_pool = None

    # Shared pool for the time-off people-management DB. This DB was already in
    # use by the 2 AM user sync, which opens its OWN short-lived pool per run;
    # this long-lived one exists so request-path readers (Exec Meeting –
    # Recruitment) don't pay a connect on every call.
    if settings.TIMEOFF_DATABASE_URL:
        try:
            app.state.timeoff_pool = await asyncpg.create_pool(
                settings.TIMEOFF_DATABASE_URL,
                min_size=1,
                max_size=4,
                command_timeout=40,
                init=_set_cst_session,
            )
            logger.info("Time-off pool connected — powers Exec Meeting – Recruitment")
        except Exception as e:
            logger.warning(
                f"Time-off DB connect failed: {e}. Exec Meeting – Recruitment will 503."
            )
            app.state.timeoff_pool = None
    else:
        app.state.timeoff_pool = None

    # Schedule daily user sync at 2:00 AM CST (America/Chicago)
    if settings.TIMEOFF_DATABASE_URL:
        scheduler.add_job(
            _scheduled_user_sync,
            CronTrigger(hour=2, minute=0, timezone="America/Chicago"),
            id="daily_user_sync",
            name="Sync users from time-off DB",
            replace_existing=True,
        )

        # Headcount snapshot at 02:30 CST — after the user sync, in a quiet
        # slot. Daily by design; see _scheduled_headcount_snapshot.
        scheduler.add_job(
            _scheduled_headcount_snapshot,
            CronTrigger(hour=2, minute=30, timezone="America/Chicago"),
            id="daily_headcount_snapshot",
            name="Record monthly headcount by department",
            replace_existing=True,
        )

    # Bonus Calculator – DFW roster sync at 05:00 CST (Diego 2026-09-02).
    # Needs BOTH pools: Time-off names the people, the gold datalake places them
    # in a team. Gated on both so a half-configured deploy skips it loudly via
    # the roster log rather than inserting everyone as unplaceable.
    if settings.TIMEOFF_DATABASE_URL and settings.SAVINGS_DATABASE_URL:
        scheduler.add_job(
            _scheduled_dfw_bonus_roster_sync,
            CronTrigger(hour=5, minute=0, timezone="America/Chicago"),
            id="daily_dfw_bonus_roster_sync",
            name="Sync Bonus Calculator – DFW roster from Time-off",
            replace_existing=True,
        )
    else:
        missing = []
        if not settings.TIMEOFF_DATABASE_URL:
            missing.append("TIMEOFF_DATABASE_URL")
        if not settings.SAVINGS_DATABASE_URL:
            missing.append("SAVINGS_DATABASE_URL")
        logger.warning(
            "DFW bonus roster sync NOT scheduled — missing env vars: %s",
            ", ".join(missing),
        )

    # Team Monthly Projection snapshot at 02:45 CST (request 2026-08-25).
    # Gated on the gold datalake, not on TIMEOFF_DATABASE_URL — it reads v4 and
    # writes analytics_hub, and nothing else. Placed before the 05:28 CST n8n
    # digest so the e-mail's High/Low always has today's row.
    if settings.SAVINGS_DATABASE_URL:
        scheduler.add_job(
            _scheduled_projection_snapshot,
            CronTrigger(hour=2, minute=45, timezone="America/Chicago"),
            id="daily_projection_snapshot",
            name="Record Team Monthly Projection + weekly actuals",
            replace_existing=True,
        )
        asyncio.create_task(_seed_projection_history())

        # Division Payment month close at 00:15 CST — the first slot after the
        # 10th has fully passed. Plus a startup catch-up, so a deploy that
        # straddles the cutoff night still captures the month.
        scheduler.add_job(
            _scheduled_dpc_cutoff_snapshot,
            CronTrigger(hour=0, minute=15, timezone="America/Chicago"),
            id="daily_dpc_cutoff_snapshot",
            name="Freeze Division Payment closed-month orders (10th cutoff)",
            replace_existing=True,
        )
        asyncio.create_task(_startup_dpc_cutoff_catchup())
    else:
        logger.warning(
            "Projection snapshot NOT scheduled — SAVINGS_DATABASE_URL unset; "
            "Team Monthly Projection High/Low will stay empty"
        )

    # Collections Settlement Forecast history at 06:30 CST (request 2026-10-27)
    # — reads UNLK-Financial, writes analytics_hub. Plus a startup catch-up.
    if settings.FINANCIAL_DATABASE_URL:
        scheduler.add_job(
            _scheduled_cash_forecast_snapshot,
            CronTrigger(hour=6, minute=30, timezone="America/Chicago"),
            id="daily_cash_forecast_snapshot",
            name="Record the Collections Settlement Forecast",
            replace_existing=True,
        )
        _catchup = asyncio.create_task(_startup_cash_forecast_catchup())
        _BACKGROUND_TASKS.add(_catchup)
        _catchup.add_done_callback(_BACKGROUND_TASKS.discard)
        # Monday lock of the week's cash-flow baseline (request 2026-12-07).
        scheduler.add_job(
            _scheduled_cash_forecast_lock,
            CronTrigger(day_of_week="mon-fri", hour=7, minute=30, timezone="America/Chicago"),
            id="weekly_cash_forecast_lock",
            name="Lock the week's cash-flow baseline (Monday; Tue-Fri catch-up)",
            replace_existing=True,
        )
        _lock_catchup = asyncio.create_task(_startup_cash_forecast_lock_catchup())
        _BACKGROUND_TASKS.add(_lock_catchup)
        _lock_catchup.add_done_callback(_BACKGROUND_TASKS.discard)
    else:
        logger.warning(
            "Cash forecast snapshot NOT scheduled — FINANCIAL_DATABASE_URL unset; "
            "the Collections Settlement Forecast accuracy tab will stay empty"
        )

    # Customer Lifespan (#69) — HOURLY v4 → analytics_hub mirror at :35 CST (was
    # 03:30 until 2026-12-02), plus a startup catch-up when the last good sync is > 2 h old.
    if settings.SAVINGS_DATABASE_URL:
        scheduler.add_job(
            _scheduled_customer_lifespan_sync,
            CronTrigger(minute=35, timezone="America/Chicago"),
            id="hourly_customer_lifespan_sync",
            name="Customer Lifespan v4 mirror + workbook check",
            replace_existing=True,
        )
        _cl_catchup = asyncio.create_task(_startup_customer_lifespan_catchup())
        _BACKGROUND_TASKS.add(_cl_catchup)
        _cl_catchup.add_done_callback(_BACKGROUND_TASKS.discard)
    else:
        logger.warning(
            "Customer Lifespan sync NOT scheduled — SAVINGS_DATABASE_URL unset; "
            "the report will stop at its last synced day"
        )

    # Customer Lifespan (#69, deck 2026-11-03) — hourly READ of the Pipedrive
    # REACTIVATION deal owners. Writes nothing to the CRM.
    if settings.PIPEDRIVE_DOMAIN and settings.PIPEDRIVE_API_TOKEN:
        scheduler.add_job(
            _scheduled_customer_lifespan_owners,
            CronTrigger(minute=20, timezone="America/Chicago"),
            id="hourly_customer_lifespan_owners",
            name="Customer Lifespan Pipedrive deal owners (read only)",
            replace_existing=True,
        )
        _cl_owners = asyncio.create_task(_startup_customer_lifespan_owners())
        _BACKGROUND_TASKS.add(_cl_owners)
        _cl_owners.add_done_callback(_BACKGROUND_TASKS.discard)
    else:
        logger.warning(
            "Customer Lifespan owners NOT scheduled — PIPEDRIVE_DOMAIN / PIPEDRIVE_API_TOKEN unset; "
            "lost customers will show no Sales Exec."
        )

    # Schedule daily Losses Lanes weekly-movers email at 7:00 AM CST.
    # Runs regardless of TIMEOFF_DATABASE_URL since it only needs the
    # savings_pool (aivn_datalake_gold) + the MS Graph mail creds (Resend = OTP only).
    if settings.SAVINGS_DATABASE_URL and graph_configured():
        scheduler.add_job(
            _scheduled_losses_alert,
            CronTrigger(hour=7, minute=0, timezone="America/Chicago"),
            id="daily_losses_alert",
            name="Send Losses Lanes weekly-movers email",
            replace_existing=True,
        )
        logger.info(
            "Scheduled daily Losses Lanes alert at 7:00 AM CST "
            "(msalazarm + dfrodriguez)"
        )
    else:
        missing = []
        if not settings.SAVINGS_DATABASE_URL:
            missing.append("SAVINGS_DATABASE_URL")
        if not graph_configured():
            missing.append("MS_TENANT_ID/MS_CLIENT_ID/MS_CLIENT_SECRET")
        logger.warning(
            "Losses alert NOT scheduled — missing env vars: %s", ", ".join(missing)
        )

    # Schedule daily Bonus Calculator history finalize at 1:00 AM CST. Needs the
    # primary pool (bonus_history) + the gold pool (savings_pool) to recompute a
    # closed month; runs daily so it self-backfills past months on first deploy.
    if settings.SAVINGS_DATABASE_URL:
        scheduler.add_job(
            _scheduled_bonus_history_finalize,
            CronTrigger(hour=1, minute=0, timezone="America/Chicago"),
            id="daily_bonus_history_finalize",
            name="Finalize Bonus Calculator monthly history snapshots",
            replace_existing=True,
        )
        logger.info("Scheduled Bonus Calculator history finalize at 1:00 AM CST")

    # Schedule nightly lane_market_rates pre-warm at 5:00 AM CST. Skips when
    # SONAR credentials are absent (the prewarm just no-ops). SONAR-only since
    # 2026-10-31 — 123LB removed; job id kept for EXPECTED_JOBS continuity.
    if settings.SAVINGS_DATABASE_URL:
        scheduler.add_job(
            _scheduled_lane_rates_prewarm,
            CronTrigger(hour=5, minute=0, timezone="America/Chicago"),
            id="daily_lane_rates_prewarm",
            name="Pre-warm SONAR lane market rates",
            replace_existing=True,
        )
        logger.info("Scheduled lane-rates prewarm at 5:00 AM CST")

    # Keep the datalake (gold) Postgres buffers hot every 5 min so heavy report
    # queries never pay the 20-28s cold-scan penalty on a user's first hit.
    # /api/health pings keep the dyno warm but issue zero DB queries; this fills
    # that gap. Best-effort, in-process (ASGITransport), log-and-swallow.
    if settings.SAVINGS_DATABASE_URL:
        scheduler.add_job(
            _scheduled_datalake_warmup,
            IntervalTrigger(minutes=5),
            id="datalake_warmup",
            name="Warm datalake gold shared buffers (ops-portal-overview queries)",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        logger.info("Scheduled datalake warmup every 5 min")

    # Schedule daily scorecard-mirror freshness watchdog — 6:15 AM CST. The
    # portal reads n8n-maintained mirrors of the bloated Spark source, so we watch
    # freshness: alert if the n8n refresh has stalled or the mirror is missing/empty. SELECT-only + MS Graph mail creds.
    if settings.SAVINGS_DATABASE_URL and graph_configured():
        scheduler.add_job(
            _scheduled_scorecard_mirror_check,
            CronTrigger(hour=6, minute=15, timezone="America/Chicago"),
            id="daily_scorecard_mirror_check",
            name="Watch mcleod_gld_scorecard_portal mirror freshness",
            replace_existing=True,
        )
        logger.info("Scheduled scorecard mirror freshness check daily 6:15 AM CST")

    # Schedule daily revenue-code lookup watchdog — 6:20 AM CST, beside the
    # mirror check. The MX division rule (§135) falls back to the TM marker
    # without a sound when dinfo freezes; this is the only place it surfaces.
    if settings.SAVINGS_DATABASE_URL and graph_configured():
        scheduler.add_job(
            _scheduled_revenue_code_check,
            CronTrigger(hour=6, minute=20, timezone="America/Chicago"),
            id="daily_revenue_code_check",
            name="Watch mcleod_gld_cash_flow_dinfo (MX revenue-code rule) freshness",
            replace_existing=True,
        )
        logger.info("Scheduled revenue-code lookup check daily 6:20 AM CST")

    # Schedule daily gold-mirror status-lag watchdog — 6:25 AM CST, beside the
    # other ops alerts. v4 skipping McLeod status changes is invisible to every
    # freshness check (§143); this is where it surfaces.
    if settings.SAVINGS_DATABASE_URL and graph_configured():
        scheduler.add_job(
            _scheduled_mirror_status_lag_check,
            CronTrigger(hour=6, minute=25, timezone="America/Chicago"),
            id="daily_mirror_status_lag_check",
            name="Watch v4 order status vs the McLeod live feed",
            replace_existing=True,
        )
        logger.info("Scheduled mirror status-lag check daily 6:25 AM CST")

    # Schedule the hourly v4 freshness watchdog — :40 of 06:00-22:00 CST. The
    # 06:25 check reads once a day; a load that STOPS (11-11, 23:20) must surface
    # within the hour. Alerts only when the live feed proves McLeod kept moving.
    if settings.SAVINGS_DATABASE_URL and graph_configured():
        scheduler.add_job(
            _scheduled_v4_freshness_check,
            # 02:40 too: a stop after 22:40 (11-10 23:20) surfaces before morning.
            CronTrigger(hour="2,6-22", minute=40, timezone="America/Chicago"),
            id="hourly_v4_freshness_check",
            name="Watch the McLeod → gold load (v4 + movement) is still writing",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        logger.info("Scheduled v4 freshness check :40 at 02:00 and 06:00-22:00 CST")

    # Schedule daily keep-warm watchdog — 6:10 AM CST, just before the scorecard
    # check so the two ops alerts land together. Alerts only when a pinger has
    # stalled; quiet when healthy. Needs analytics_hub (keepwarm_pings) + MS Graph.
    if graph_configured():
        scheduler.add_job(
            _scheduled_keepwarm_check,
            CronTrigger(hour=6, minute=10, timezone="America/Chicago"),
            id="daily_keepwarm_check",
            name="Watch backend keep-warm pingers (n8n primary + systemd backstop)",
            replace_existing=True,
        )
        logger.info("Scheduled keep-warm watchdog daily 6:10 AM CST")

    # Schedule daily RFP Performance digest at 5:30 PM CST (Mon-Fri only).
    # Needs the automations_db pool (rfp_results_history) and MS Graph creds.
    if (
        settings.AUTOMATIONS_DATABASE_URL
        and settings.MS_TENANT_ID
        and settings.MS_CLIENT_ID
        and settings.MS_CLIENT_SECRET
    ):
        scheduler.add_job(
            _scheduled_rfp_digest,
            CronTrigger(
                day_of_week="mon-fri",
                hour=17,
                minute=30,
                timezone="America/Chicago",
            ),
            id="daily_rfp_digest",
            name="Send RFP Performance daily digest",
            replace_existing=True,
        )
        logger.info(
            "Scheduled daily RFP Performance digest at 17:30 CST (Mon-Fri) "
            "from %s",
            settings.MS_SEND_FROM,
        )
    else:
        missing = []
        if not settings.AUTOMATIONS_DATABASE_URL:
            missing.append("AUTOMATIONS_DATABASE_URL")
        if not settings.MS_TENANT_ID:
            missing.append("MS_TENANT_ID")
        if not settings.MS_CLIENT_ID:
            missing.append("MS_CLIENT_ID")
        if not settings.MS_CLIENT_SECRET:
            missing.append("MS_CLIENT_SECRET")
        logger.warning(
            "RFP digest NOT scheduled — missing env vars: %s", ", ".join(missing)
        )

    # Schedule Ops Portal "Team" digest twice daily 06:00 + 18:00 CST (Bruno R9).
    # Reads the datalake in-process via ASGITransport; needs MS Graph creds (the
    # SAVINGS pool is loaded for the endpoint it calls) and the datalake pool.
    if (
        settings.SAVINGS_DATABASE_URL
        and settings.MS_TENANT_ID
        and settings.MS_CLIENT_ID
        and settings.MS_CLIENT_SECRET
    ):
        scheduler.add_job(
            _scheduled_ops_team_digest,
            CronTrigger(hour="6,18", minute=0, timezone="America/Chicago"),
            id="ops_team_digest",
            name="Send Ops Portal Team Monthly Performance digest (06:00 & 18:00 CST)",
            replace_existing=True,
        )
        logger.info(
            "Scheduled Ops Portal Team digest at 06:00 & 18:00 CST from %s",
            settings.MS_SEND_FROM,
        )
    else:
        logger.warning("Ops Portal Team digest NOT scheduled — missing env vars")

    # PCA customer load-status e-mails — 5 sends/day per report at fixed CST
    # hours (all four 02/08/12/16/22 since 2026-11-30). Needs the gold pool + MS Graph.
    if (
        settings.SAVINGS_DATABASE_URL
        and settings.MS_TENANT_ID
        and settings.MS_CLIENT_ID
        and settings.MS_CLIENT_SECRET
    ):
        from app.services.customer_status_email.config import SEND_HOURS

        scheduler.add_job(
            _scheduled_customer_status_emails,
            # :00 sends; :20 re-claims only a slot that FAILED (send-once log).
            CronTrigger(
                hour=",".join(str(h) for h in SEND_HOURS),
                minute="0,20",
                timezone="America/Chicago",
            ),
            id="customer_status_emails",
            name="Send PCA customer load-status e-mails",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=900,
        )
        scheduler.add_job(
            _scheduled_customer_status_watch,
            CronTrigger(
                hour=",".join(str(h) for h in SEND_HOURS),
                minute=45,
                timezone="America/Chicago",
            ),
            id="customer_status_email_watch",
            name="Alert when a PCA customer e-mail slot did not go out",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=600,
        )
        logger.info(
            "Scheduled PCA customer status e-mails at %s:00 CST (live=%s, live_from=%s)",
            ",".join(str(h) for h in SEND_HOURS),
            settings.CUSTOMER_STATUS_EMAIL_LIVE,
            settings.CUSTOMER_STATUS_EMAIL_LIVE_FROM or "unset",
        )
    else:
        logger.warning("PCA customer status e-mails NOT scheduled — missing env vars")

    # Attrition → Pipedrive reactivation deals — 04:00 CST, watched at 05:00.
    # Needs the gold pool, the Pipedrive token and MS Graph (the 90-day notice).
    if (
        settings.SAVINGS_DATABASE_URL
        and settings.PIPEDRIVE_DOMAIN
        and settings.PIPEDRIVE_API_TOKEN
        and settings.MS_TENANT_ID
        and settings.MS_CLIENT_ID
        and settings.MS_CLIENT_SECRET
    ):
        scheduler.add_job(
            _scheduled_attrition_pipedrive,
            CronTrigger(hour=4, minute=0, timezone="America/Chicago"),
            id="daily_attrition_pipedrive",
            name="Attrition WoW → Pipedrive reactivation deals",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1800,
        )
        scheduler.add_job(
            _scheduled_attrition_pipedrive_watch,
            CronTrigger(hour=5, minute=0, timezone="America/Chicago"),
            id="daily_attrition_pipedrive_watch",
            name="Alert when the Attrition → Pipedrive run did not finish",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1800,
        )
        logger.info(
            "Scheduled Attrition → Pipedrive at 04:00 CST (live=%s, enabled=%s)",
            settings.ATTRITION_PIPEDRIVE_LIVE, settings.ATTRITION_PIPEDRIVE_ENABLED,
        )
    else:
        logger.warning("Attrition → Pipedrive NOT scheduled — missing env vars")

    # ---- scheduler roster ------------------------------------------------
    # Every job above is env-gated, and a gate that fails just skips the
    # `add_job` call. Each branch logs its own warning, but those warnings are
    # scattered through a noisy startup log and name only the missing var — so
    # "eight of nine jobs registered" looks identical to "all nine did" unless
    # you already know there should be nine. Print the roster explicitly, and
    # make an absence an ERROR rather than something you have to go looking for.
    #
    # This is the same failure mode as the /BOT fleet's two dead crons
    # (2026-unlk-web, 2026-04-14 → 2026-08-13): the job was firing, nobody was
    # watching, and the only signal was a log line no one read.
    EXPECTED_JOBS = {
        "daily_user_sync": "People Management sync, 02:00 CST",
        "daily_headcount_snapshot": "Monthly headcount snapshot, 02:30 CST",
        "daily_losses_alert": "DFW Losses e-mail, 07:00 CST",
        "daily_bonus_history_finalize": "Bonus period snapshot, 01:00 CST",
        "daily_lane_rates_prewarm": "SONAR lane rates, 05:00 CST",
        "datalake_warmup": "Gold buffer warm-up, every 5 min",
        "daily_scorecard_mirror_check": "n8n scorecard mirror freshness, 06:15 CST",
        "daily_revenue_code_check": "MX revenue-code lookup freshness, 06:20 CST",
        "daily_mirror_status_lag_check": "v4 order status vs McLeod live feed, 06:25 CST",
        "hourly_v4_freshness_check": "v4 + movement still writing (gold load), :40 at 02 + 06-22 CST; 6 h reminders",
        "daily_keepwarm_check": "Keep-warm heartbeat check, 06:10 CST",
        "daily_rfp_digest": "RFP digest, 17:30 CST Mon-Fri",
        "ops_team_digest": "Ops Portal Team digest, 06:00 & 18:00 CST",
        "daily_projection_snapshot": "Team Monthly Projection history, 02:45 CST",
        "daily_dfw_bonus_roster_sync": "Bonus DFW roster from Time-off, 05:00 CST",
        "daily_dpc_cutoff_snapshot": "Division Payment month-close snapshot, 00:15 CST",
        "customer_status_emails": "PCA customer load-status e-mails, 02/08/12/16/22 CST (LIVE from 2026-12-01 08:00)",
        "customer_status_email_watch": "PCA e-mail not-sent alert, :45 of each send hour",
        "daily_attrition_pipedrive": "Attrition → Pipedrive reactivation deals, 04:00 CST",
        "daily_attrition_pipedrive_watch": "Attrition → Pipedrive did-not-run alert, 05:00 CST",
        "daily_cash_forecast_snapshot": "Collections Settlement Forecast history, 06:30 CST",
        "weekly_cash_forecast_lock": "Cash-flow week lock, Mon 07:30 CST (Tue-Fri catch-up)",
        "hourly_customer_lifespan_sync": "Customer Lifespan v4 mirror (TMS + TMS3) + workbook check, hourly :35",
        "hourly_customer_lifespan_owners": "Customer Lifespan Pipedrive deal owners, hourly :20",
    }
    registered = {j.id for j in scheduler.get_jobs()}
    missing_jobs = sorted(set(EXPECTED_JOBS) - registered)
    logger.info(
        "Scheduler roster: %d/%d jobs registered — %s",
        len(registered), len(EXPECTED_JOBS), ", ".join(sorted(registered)) or "none",
    )
    if missing_jobs:
        logger.error(
            "Scheduler roster INCOMPLETE — %d job(s) will NEVER run: %s",
            len(missing_jobs),
            "; ".join(f"{j} ({EXPECTED_JOBS[j]})" for j in missing_jobs),
        )

    if scheduler.get_jobs():
        scheduler.start()

    yield

    scheduler.shutdown(wait=False)
    if app.state.pool:
        await app.state.pool.close()
    if getattr(app.state, "savings_pool", None):
        await app.state.savings_pool.close()
    if getattr(app.state, "automations_pool", None):
        await app.state.automations_pool.close()
    if getattr(app.state, "itroute_pool", None):
        await app.state.itroute_pool.close()
    if getattr(app.state, "pricing_pool", None):
        await app.state.pricing_pool.close()
    if getattr(app.state, "recruit_pool", None):
        await app.state.recruit_pool.close()
    if getattr(app.state, "timeoff_pool", None):
        await app.state.timeoff_pool.close()
    if getattr(app.state, "cashflow_pool", None):
        await app.state.cashflow_pool.close()
    if getattr(app.state, "sales_agent_pool", None):
        await app.state.sales_agent_pool.close()


limiter = Limiter(key_func=get_remote_address)

app = FastAPI(title="Analytics Hub API", version="1.0.0", lifespan=lifespan)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS.split(","),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def _timing_log(request: Request, call_next):
    """Log wall-clock duration for every request so we can pinpoint slow endpoints.

    Only emits for custom-report routes to keep logs focused. Render log stream
    → search `perf route=/api/custom/xray-corp` to see durations per endpoint.
    """
    path = request.url.path
    if not path.startswith("/api/custom/"):
        return await call_next(request)
    started = time.perf_counter()
    response = await call_next(request)
    duration_ms = int((time.perf_counter() - started) * 1000)
    logger.info(
        "perf route=%s status=%s duration_ms=%s qs=%s",
        path, response.status_code, duration_ms, request.url.query or "-",
    )
    return response


# `X-Bot-Assertion` (the Teams bot) may authenticate ONLY POST
# /api/custom/ai-chat/ask — every other route answers 403 before any handler
# runs (contract SPEC-CONTRACTS.md §1). Registered after `_timing_log`, so it
# runs first (Starlette applies the last-added middleware outermost).
app.middleware("http")(bot_identity.bot_assertion_route_guard)

# READ_ONLY_EMAILS may view and change nothing: 403 on every non-safe method, ahead of
# every router below (and of any added later).
app.middleware("http")(read_only_guard.read_only_guard)

app.include_router(search.router, prefix="/api")
app.include_router(reports.router, prefix="/api")
app.include_router(reports_index.router, prefix="/api")
app.include_router(preferences.router, prefix="/api")
app.include_router(gold_status.router, prefix="/api")  # report banner §143
app.include_router(admin.router, prefix="/api/admin")
app.include_router(carriers_savings.router, prefix="/api")
app.include_router(budget_followup.router, prefix="/api")
app.include_router(xray_corp.router, prefix="/api")
app.include_router(xray_dfw.router, prefix="/api")
for _team_router in xray_dfw_team.team_routers:
    app.include_router(_team_router, prefix="/api")
app.include_router(ceo_executive.router, prefix="/api")
app.include_router(ceo_executive_groups.router, prefix="/api")
app.include_router(ceo_cockpit.router, prefix="/api")
app.include_router(hr_access_doors.router, prefix="/api")
# Scope-locked Access Log Doors clones — all five share one factory
# (`scoped_access_doors.py`); DFW + Admin migrated onto it 2026-08-12.
app.include_router(scoped_access_doors.dfw_router, prefix="/api")
app.include_router(scoped_access_doors.admin_router, prefix="/api")
app.include_router(scoped_access_doors.ops_router, prefix="/api")
app.include_router(scoped_access_doors.pricing_router, prefix="/api")
app.include_router(scoped_access_doors.carrier_procurement_router, prefix="/api")
# n8n-pulled "repeat Out of Time" e-mail for the DFW scope. Same prefix as
# dfw_router above, but its own file: it adds a machine-bearer auth path the
# on-screen report must not have.
app.include_router(dfw_access_doors_digest.router, prefix="/api")
app.include_router(podium_dfw.router, prefix="/api")
app.include_router(booker_scorecard.router, prefix="/api")
app.include_router(hd_spot.router, prefix="/api")
app.include_router(production_spots_trends.router, prefix="/api")
app.include_router(division_payment.router, prefix="/api")
app.include_router(division_payment_cutoffs.router, prefix="/api")
app.include_router(exec_meeting_recruitment.router, prefix="/api")
# Weekly funnel + live pipeline (Jobs portal) and the Mon + Thu 16:00 "Recruitment
# Status" e-mail pulled by n8n — same prefix, own modules.
app.include_router(exec_meeting_recruitment_pipeline.router, prefix="/api")
app.include_router(exec_recruitment_digest.router, prefix="/api")
app.include_router(podium_top.router, prefix="/api")
for _podium_team_router in podium_top.team_routers:
    app.include_router(_podium_team_router, prefix="/api")
app.include_router(losses_lanes.router, prefix="/api")
app.include_router(dfw_losses.router, prefix="/api")
app.include_router(attrition_wow.router, prefix="/api")
# Per-CORP-team scope-locked clones of Attrition WoW (Bruno 2026-08-14).
for _aw_team_router in attrition_wow_team.team_routers:
    app.include_router(_aw_team_router, prefix="/api")
# Weekly "Atrition WOW -Week N" e-mail — same prefix, own module. Pulled by n8n.
app.include_router(attrition_wow_digest.router, prefix="/api")
app.include_router(ops_margins.router, prefix="/api")
app.include_router(ops_direct_compare.router, prefix="/api")
for _odc_team_router in ops_direct_compare_team.team_routers:
    app.include_router(_odc_team_router, prefix="/api")
app.include_router(ops_customer_score.router, prefix="/api")
for _ocs_team_router in ops_customer_score_team.team_routers:
    app.include_router(_ocs_team_router, prefix="/api")
app.include_router(ops_portal_overview.router, prefix="/api")
for _opo_team_router in ops_portal_overview_team.team_routers:
    app.include_router(_opo_team_router, prefix="/api")
# Ops Managers Portal – DFW (Bruno PDF 2026-08-20). Same engine, DFW division
# scope — see app/routers/ops_portal_overview_dfw.py.
app.include_router(ops_portal_overview_dfw.r, prefix="/api")
# OPS Portal DFW TM1..TM4 (Bruno 2026-11-09) — the DFW portal locked to one
# sub-team; each router carries the DFW scope pin — see
# app/routers/ops_portal_overview_dfw_team.py.
for _opo_dfw_team_router in ops_portal_overview_dfw_team.team_routers:
    app.include_router(_opo_dfw_team_router, prefix="/api")
# CEO Executive Portal (Bruno PDF "BRUNO -- Exec Portal", 2026-09-03) — the
# same engine over BOTH divisions, with the division as a required path
# segment so it can never default to the other one (§100). Registered after
# the pinned portals; every path is a static literal plus {division}, so
# FastAPI matching does not depend on the order.
app.include_router(ops_portal_overview_ceo.r, prefix="/api")
# "Performance for Team N" e-mail digest — same /custom/ops-portal-overview
# prefix, own module so the 3.9k-line UI router stays untouched. Pulled by n8n.
app.include_router(ops_team_perf_digest.router, prefix="/api")
app.include_router(sales_attrition_to_ops.router, prefix="/api")
app.include_router(voip_calls.router, prefix="/api")
app.include_router(track_award_loads.router, prefix="/api")
app.include_router(rfp_performance.router, prefix="/api")
app.include_router(carrier_risk.router, prefix="/api")
app.include_router(carrier_sms.router, prefix="/api")
app.include_router(edi_load_tenders.router, prefix="/api")
app.include_router(customer_status_email.router, prefix="/api")
app.include_router(collections_settlement_forecast.router, prefix="/api")
app.include_router(customer_lifespan.router, prefix="/api")
app.include_router(sales_bot_performance.router, prefix="/api")
app.include_router(freight_market.router, prefix="/api")
app.include_router(pca_network.router, prefix="/api")
app.include_router(attrition_pipedrive.router, prefix="/api")
app.include_router(it_tickets.router, prefix="/api")
app.include_router(admin_cashflow.router, prefix="/api")
app.include_router(admin_cashflow_category.router, prefix="/api")
app.include_router(kam_performance_dfw.router, prefix="/api")
for _bonus_router in bonus_calculator.BONUS_ROUTERS:
    app.include_router(_bonus_router, prefix="/api")
# Login-code issue/verify — replaces the frontend's direct Prisma access so
# Vercel no longer needs DATABASE_URL (Aiven ip_filter remediation).
app.include_router(auth_email.router, prefix="/api")
# AI chat for the Teams bot (docs/SPEC-AI-CHAT.md). 503 until LOCAL_LLM_ANALYST_TOKEN is set (local model only).
app.include_router(ai_chat.router, prefix="/api")
# Floor-TV public displays (docs/SPEC-PUBLIC-DISPLAY.md). Proxy-secret only, fail-closed.
app.include_router(public_display.router, prefix="/api")


@app.get("/api/health")
async def health(request: Request):
    # Record keep-warm heartbeats so daily_keepwarm_check can tell whether the
    # n8n primary is still firing (it has no failure visibility of its own).
    # STRICTLY best-effort: /api/health must keep returning 200 even if the DB
    # is down, or a DB blip would make both pingers log a false failure.
    try:
        source = classify_keepwarm_source(
            request.headers.get("user-agent"),
            request.headers.get("x-forwarded-for"),
        )
        pool = getattr(app.state, "pool", None)
        if source and pool is not None:
            await pool.execute(
                """
                INSERT INTO keepwarm_pings (source, last_seen, ping_count, max_gap_seconds, window_start)
                VALUES ($1, NOW(), 1, 0, NOW())
                ON CONFLICT (source) DO UPDATE SET
                  last_seen       = NOW(),
                  ping_count      = keepwarm_pings.ping_count + 1,
                  max_gap_seconds = GREATEST(
                      keepwarm_pings.max_gap_seconds,
                      EXTRACT(EPOCH FROM (NOW() - keepwarm_pings.last_seen))::int
                  )
                """,
                source,
            )
    except Exception:  # noqa: BLE001 - health must never fail on bookkeeping
        logger.debug("keepwarm ping not recorded", exc_info=True)

    return {"status": "ok"}
