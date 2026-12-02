"""Customer Lifespan (#69) — the portal-owned order tables and their hourly sync.

Request 2026-10-29 ("2016-2026 Analysis.xlsx", Bruce): the gold datalake's
``mcleod_gld_budget_report_v4`` only starts 2020-12, the workbook goes back to
2016-01. So the report reads its OWN tables in analytics_hub, through ONE view:

* ``customer_lifespan_orders`` ``source='excel'`` — the workbook's 363,028 movements
  collapsed to orders, loaded once by ``tools/load_customer_lifespan_excel.py``.
* ``customer_lifespan_v4_orders`` — every shipped TMS **and TMS3** order that departed
  on/after ``V4_FROM``, mirrored from v4 every hour (chunked into a temp stage, then
  merged: only changed rows are written).
* ``customer_lifespan_effective`` (VIEW, the ONLY thing the report reads) — the v4
  rows + workbook rows shipped before ``EXCEL_UNTIL`` that v4 does not hold; names
  containing UNILINK / OILTEX left out.

Why v4 wins from 2021 (Iris Moreno, 2026-12-02 "Customer lifespan dashboard -
Differences"): the report must agree with Sales – Attrition to OPs, which reads v4
live. The workbook froze revenue at its 08-31 extract (cents, before re-rating) and
dates ±1 day, and it held company TMS only, so Coppel / International Paper MX /
Nissan (TMS3, Unilink MX) were missing. v4 holds 207,793 of the workbook's 207,800
orders since 2021 (measured 2026-12-02); the workbook stays the source for 2016-2020.

Until the first successful v4 sync the view serves the legacy rows (workbook + the
old Jul-onward v4 rows) so a deploy during a gold freeze never truncates history.

Each sync also checks the workbook against v4 over their overlap
(``EXCEL_UNTIL`` → ``EXCEL_LAST_SHIP``): matched / missing / revenue drift / orders the
extract missed — shown in the page's "Data sources" bar.
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta

from app.datalake import pad_variants
from app.division_marker import CORP_TEAM_IDS, DFW_TEAM_ID, division_team_id_sql

logger = logging.getLogger(__name__)

COMPANY_ID = "TMS "                     # the workbook's company, as v4 stores it
#: TMS + TMS3 (Unilink MX) — what Sales – Attrition to OPs reads (Iris 2026-12-02).
COMPANIES = ("TMS", "TMS3")
CUTOVER = date(2026, 9, 1)              # the loader keeps workbook rows shipped before this
EXCEL_LAST_SHIP = date(2026, 8, 31)     # the workbook's last ship date
V4_FROM = date(2020, 12, 1)             # v4 mirrored from (its first departure is 2020-12-18)
EXCEL_UNTIL = date(2021, 1, 1)          # workbook rows count only before this, if v4 lacks them
#: Sales teams — Attrition to OPs' ``ALL_TEAMS`` (a test pins the two). Left out, as there:
#: person / admin codes (CAROD, JMCGHEE, N/A, ADMIN…) — 43 orders 2021-2023, none since.
SALES_TEAMS = ("TEAM1", "TEAM2", "TEAM3", "TEAM4", "TEAM5", "TEAM6", "TEAM-DFW",
               "BD1", "BD2", "BD3", "TEAM-OCA")
#: Never customers (Attrition to OPs, project-wide): the company itself and its affiliate.
EXCLUDED_NAME_PATTERNS = ("UNILINK", "OILTEX")
SHIPPED_STATUSES = ("D", "P")           # delivered / in progress (Excel: Delivered/Progress)
MAX_SOURCE_AGE = timedelta(hours=48)    # older = v4 is frozen, refuse to sync
SHRINK_FLOOR = 0.5                      # a re-read under half the stored rows is refused
CHUNK_ROWS = 20_000                     # gold rows per fetch: ~220k at once is ~170 MB
SYNC_LOCK_KEY = 6_902_026               # pg_try_advisory_lock: one sync at a time, the other skips
MERGE_TIMEOUT = 180                     # s per merge statement (the hub pool's default is 40)
#: An hour removes tens of orders. More = a partial gold reload: refuse (the txn rolls back).
MAX_REMOVED_FLOOR = 500
MAX_REMOVED_SHARE = 0.02

ORDERS_DDL = """
CREATE TABLE IF NOT EXISTS customer_lifespan_orders (
  company_id          TEXT          NOT NULL,
  order_id            TEXT          NOT NULL,
  ship_date           DATE          NOT NULL,
  customer_id         TEXT          NOT NULL,
  customer_name       TEXT,
  division            TEXT          NOT NULL,
  revenue             NUMERIC(14,2) NOT NULL DEFAULT 0,
  carrier_pay         NUMERIC(14,2) NOT NULL DEFAULT 0,
  margin              NUMERIC(14,2) NOT NULL DEFAULT 0,
  movements           INTEGER       NOT NULL DEFAULT 1,
  source              TEXT          NOT NULL,
  voided_in_datalake  BOOLEAN       NOT NULL DEFAULT FALSE,
  loaded_at           TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
  PRIMARY KEY (company_id, order_id)
)
"""
ORDERS_INDEX_DDL = (
    "CREATE INDEX IF NOT EXISTS customer_lifespan_orders_customer_ship "
    "ON customer_lifespan_orders (customer_id, ship_date)"
)
SYNC_LOG_DDL = """
CREATE TABLE IF NOT EXISTS customer_lifespan_sync_log (
  id              BIGSERIAL    PRIMARY KEY,
  started_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
  finished_at     TIMESTAMPTZ,
  status          TEXT         NOT NULL,
  v4_rows         INTEGER,
  stored_v4_rows  INTEGER,
  gap_fills       INTEGER,
  v4_last_write   TIMESTAMP,
  reconciliation  JSONB,
  error           TEXT
)
"""
#: The Date filter reads by ship date on every section.
ORDERS_SHIP_INDEX_DDL = (
    "CREATE INDEX IF NOT EXISTS customer_lifespan_orders_ship "
    "ON customer_lifespan_orders (ship_date)"
)
#: Latest v4 team per customer (deck 2026-11-03). Absent = never in v4 (only the workbook).
CUSTOMER_TEAM_DDL = """
CREATE TABLE IF NOT EXISTS customer_lifespan_customer_team (
  customer_id  TEXT         PRIMARY KEY,
  team_id      TEXT         NOT NULL,
  last_ship    DATE         NOT NULL,
  refreshed_at TIMESTAMPTZ  NOT NULL DEFAULT NOW()
)
"""
#: The owner of each customer's open Pipedrive REACTIVATION deal. READ from the CRM, never written back.
DEAL_OWNER_DDL = """
CREATE TABLE IF NOT EXISTS customer_lifespan_deal_owner (
  customer_code TEXT         PRIMARY KEY,
  owner_name    TEXT         NOT NULL,
  deal_id       BIGINT       NOT NULL,
  deal_title    TEXT,
  refreshed_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW()
)
"""
#: One row per team / owner refresh: a job that never ran or keeps failing must be visible.
REFRESH_LOG_DDL = """
CREATE TABLE IF NOT EXISTS customer_lifespan_refresh_log (
  id           BIGSERIAL    PRIMARY KEY,
  kind         TEXT         NOT NULL,
  started_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
  finished_at  TIMESTAMPTZ,
  status       TEXT         NOT NULL,
  row_count    INTEGER,
  error        TEXT
)
"""
#: The v4 mirror (TMS + TMS3, departed ≥ V4_FROM). Company as v4 stores it (``'TMS '``, ``'TMS3'``).
V4_ORDERS_DDL = """
CREATE TABLE IF NOT EXISTS customer_lifespan_v4_orders (
  company_id   TEXT          NOT NULL,
  order_id     TEXT          NOT NULL,
  ship_date    DATE          NOT NULL,
  customer_id  TEXT          NOT NULL,
  customer_name TEXT,
  division     TEXT          NOT NULL,
  revenue      NUMERIC(14,2) NOT NULL DEFAULT 0,
  carrier_pay  NUMERIC(14,2) NOT NULL DEFAULT 0,
  margin       NUMERIC(14,2) NOT NULL DEFAULT 0,
  loaded_at    TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
  PRIMARY KEY (company_id, order_id)
)
"""
V4_ORDERS_INDEX_DDL = (
    "CREATE INDEX IF NOT EXISTS customer_lifespan_v4_orders_customer_ship "
    "ON customer_lifespan_v4_orders (customer_id, ship_date)"
)
V4_ORDERS_SHIP_INDEX_DDL = (
    "CREATE INDEX IF NOT EXISTS customer_lifespan_v4_orders_ship "
    "ON customer_lifespan_v4_orders (ship_date)"
)


def _names_kept(alias: str) -> str:
    return " AND ".join(
        f"UPPER(COALESCE({alias}.customer_name, '')) NOT LIKE '%{p}%'" for p in EXCLUDED_NAME_PATTERNS
    )


#: ⚠ The ONLY relation the report reads. Three branches, exactly one family live:
#: v4 mirror + pre-2021 workbook rows v4 lacks — or, while the mirror is still empty
#: (first deploy, gold frozen), the legacy table as it was. The EXISTS is uncorrelated:
#: evaluated once per query.
EFFECTIVE_VIEW_DDL = f"""
CREATE OR REPLACE VIEW customer_lifespan_effective AS
SELECT v.company_id, v.order_id, v.ship_date, v.customer_id, v.customer_name, v.division,
       v.revenue, v.margin, 'v4'::text AS source, v.loaded_at
  FROM customer_lifespan_v4_orders v
 WHERE {_names_kept("v")}
UNION ALL
SELECT e.company_id, e.order_id, e.ship_date, e.customer_id, e.customer_name, e.division,
       e.revenue, e.margin, 'excel'::text AS source, e.loaded_at
  FROM customer_lifespan_orders e
 WHERE e.source = 'excel'
   AND NOT e.voided_in_datalake
   AND e.ship_date < DATE '{EXCEL_UNTIL.isoformat()}'
   AND {_names_kept("e")}
   AND EXISTS (SELECT 1 FROM customer_lifespan_v4_orders)
   AND NOT EXISTS (SELECT 1 FROM customer_lifespan_v4_orders x
                    WHERE x.company_id = e.company_id AND x.order_id = e.order_id)
UNION ALL
SELECT l.company_id, l.order_id, l.ship_date, l.customer_id, l.customer_name, l.division,
       l.revenue, l.margin, l.source, l.loaded_at
  FROM customer_lifespan_orders l
 WHERE NOT l.voided_in_datalake
   AND {_names_kept("l")}
   AND NOT EXISTS (SELECT 1 FROM customer_lifespan_v4_orders)
"""
DDL = (ORDERS_DDL, ORDERS_INDEX_DDL, ORDERS_SHIP_INDEX_DDL, SYNC_LOG_DDL, CUSTOMER_TEAM_DDL, DEAL_OWNER_DDL,
       REFRESH_LOG_DDL, V4_ORDERS_DDL, V4_ORDERS_INDEX_DDL, V4_ORDERS_SHIP_INDEX_DDL, EFFECTIVE_VIEW_DDL)

# ---------------------------------------------------------------- gold (v4)

V4_FRESHNESS_SQL = "SELECT MAX(updated_dt) FROM mcleod_gld_budget_report_v4"

#: Every shipped TMS / TMS3 order since ``V4_FROM``. ``division_team`` applies the
#: §134 DFW-marker rule (a CORP team_id with team TM1-5 is a DFW load). The company is
#: normalised to 4 chars ('TMS ', 'TMS3') — half of the key the workbook rows are matched
#: on; a v4 reload that flipped its padding would otherwise double-count Dec 2020 (review).
V4_ORDERS_SQL = f"""
SELECT rpad(TRIM(v4.company_id), 4)         AS company_id,
       TRIM(v4.id)                           AS order_id,
       v4.origin_actual_departure::date      AS ship_date,
       TRIM(v4.customer_id)                  AS customer_id,
       TRIM(v4.customer_name)                AS customer_name,
       {division_team_id_sql("v4")}          AS division_team,
       COALESCE(v4.total_charge, 0)          AS revenue,
       COALESCE(v4.total_carrier_pay, 0)     AS carrier_pay,
       COALESCE(v4.margin_amt, 0)            AS margin
  FROM mcleod_gld_budget_report_v4 v4
 WHERE v4.company_id = ANY($1::text[])
   AND v4.status = ANY($2::text[])
   AND v4.origin_actual_departure >= $3
   AND v4.team_id = ANY($4::text[])
   AND v4.customer_id IS NOT NULL
   AND TRIM(v4.customer_id) <> ''
"""

#: Every customer × team that shipped, to find the team of its LATEST load. Team
#: applies the §134 DFW-marker rule; ``team_id`` is per order, 30 customers hold two.
V4_TEAMS_SQL = f"""
SELECT TRIM(v4.customer_id)                                 AS customer_id,
       COALESCE({division_team_id_sql("v4")}, '')           AS team_id,
       MAX(v4.origin_actual_departure)::date                AS last_ship,
       COUNT(*)::int                                        AS orders
  FROM mcleod_gld_budget_report_v4 v4
 WHERE v4.company_id = ANY($1::text[])
   AND v4.status = ANY($2::text[])
   AND v4.origin_actual_departure >= $3
   AND v4.customer_id IS NOT NULL
   AND TRIM(v4.customer_id) <> ''
 GROUP BY 1, 2
"""
V4_TEAMS_SINCE = datetime(2020, 1, 1)   # v4 starts 2020-12

# ---------------------------------------------------------------- analytics_hub

STAGE_DDL = """
CREATE TEMP TABLE customer_lifespan_v4_stage (
  company_id TEXT, order_id TEXT, ship_date DATE, customer_id TEXT, customer_name TEXT,
  division TEXT, revenue NUMERIC(14,2), carrier_pay NUMERIC(14,2), margin NUMERIC(14,2),
  PRIMARY KEY (company_id, order_id)
)
"""
STAGE_TABLE = "customer_lifespan_v4_stage"
STAGE_COLUMNS = ("company_id", "order_id", "ship_date", "customer_id", "customer_name",
                 "division", "revenue", "carrier_pay", "margin")
DROP_STAGE_SQL = "DROP TABLE IF EXISTS pg_temp.customer_lifespan_v4_stage"
ANALYZE_STAGE_SQL = "ANALYZE pg_temp.customer_lifespan_v4_stage"
COUNT_STAGE_SQL = "SELECT COUNT(*) FROM pg_temp.customer_lifespan_v4_stage"
COUNT_V4_SQL = "SELECT COUNT(*) FROM customer_lifespan_v4_orders"
TRY_LOCK_SQL = "SELECT pg_try_advisory_lock($1)"
UNLOCK_SQL = "SELECT pg_advisory_unlock($1)"
#: Insert new orders, rewrite only the ones whose values moved (re-rated, re-dated, renamed).
#: Pre-filtered: ON CONFLICT … WHERE alone still LOCKS every conflicting row (and writes WAL)
#: when nothing changed (review 2026-12-02); the ON CONFLICT stays as the safety net.
UPSERT_V4_SQL = """
INSERT INTO customer_lifespan_v4_orders AS t
  (company_id, order_id, ship_date, customer_id, customer_name, division, revenue, carrier_pay, margin)
SELECT s.company_id, s.order_id, s.ship_date, s.customer_id, s.customer_name, s.division,
       s.revenue, s.carrier_pay, s.margin
  FROM pg_temp.customer_lifespan_v4_stage s
  LEFT JOIN customer_lifespan_v4_orders o
         ON o.company_id = s.company_id AND o.order_id = s.order_id
 WHERE o.order_id IS NULL
    OR (o.ship_date, o.customer_id, o.customer_name, o.division, o.revenue, o.carrier_pay, o.margin)
       IS DISTINCT FROM
       (s.ship_date, s.customer_id, s.customer_name, s.division, s.revenue, s.carrier_pay, s.margin)
ON CONFLICT (company_id, order_id) DO UPDATE
   SET ship_date = EXCLUDED.ship_date, customer_id = EXCLUDED.customer_id,
       customer_name = EXCLUDED.customer_name, division = EXCLUDED.division,
       revenue = EXCLUDED.revenue, carrier_pay = EXCLUDED.carrier_pay,
       margin = EXCLUDED.margin, loaded_at = NOW()
 WHERE (t.ship_date, t.customer_id, t.customer_name, t.division, t.revenue, t.carrier_pay, t.margin)
       IS DISTINCT FROM
       (EXCLUDED.ship_date, EXCLUDED.customer_id, EXCLUDED.customer_name, EXCLUDED.division,
        EXCLUDED.revenue, EXCLUDED.carrier_pay, EXCLUDED.margin)
"""
#: An order no longer shipped in v4 (voided, back to available, moved company) leaves.
DELETE_GONE_V4_SQL = """
DELETE FROM customer_lifespan_v4_orders t
 WHERE NOT EXISTS (SELECT 1 FROM pg_temp.customer_lifespan_v4_stage s
                    WHERE s.company_id = t.company_id AND s.order_id = t.order_id)
"""
#: The workbook vs v4 over their overlap. Every count is an ORDER count.
RECON_SQL = """
WITH ex AS (
  SELECT company_id, order_id, ship_date, revenue FROM customer_lifespan_orders
   WHERE source = 'excel' AND ship_date >= $1 AND ship_date <= $2
), m AS (
  SELECT ex.order_id, ex.ship_date AS ex_ship, ex.revenue AS ex_rev,
         v.ship_date AS v_ship, v.revenue AS v_rev
    FROM ex JOIN customer_lifespan_v4_orders v USING (company_id, order_id)
), gap AS (
  SELECT v.revenue FROM customer_lifespan_v4_orders v
   WHERE v.ship_date >= $1 AND v.ship_date <= $2
     AND NOT EXISTS (SELECT 1 FROM customer_lifespan_orders e
                      WHERE e.source = 'excel' AND e.company_id = v.company_id AND e.order_id = v.order_id)
)
SELECT (SELECT COUNT(*) FROM ex)::int                                  AS excel_orders,
       (SELECT COUNT(*) FROM m)::int                                   AS matched,
       (SELECT COALESCE(SUM(ex_rev), 0) FROM m)::float8                AS excel_revenue,
       (SELECT COALESCE(SUM(v_rev), 0) FROM m)::float8                 AS datalake_revenue,
       (SELECT COUNT(*) FROM m WHERE ABS(ex_rev - v_rev) > 1)::int     AS off_over_1usd,
       (SELECT COUNT(*) FROM m WHERE date_trunc('month', ex_ship)
                                  <> date_trunc('month', v_ship))::int AS month_moved,
       (SELECT ARRAY(SELECT ex.order_id FROM ex
                      WHERE NOT EXISTS (SELECT 1 FROM customer_lifespan_v4_orders v
                                         WHERE v.company_id = ex.company_id AND v.order_id = ex.order_id)
                      ORDER BY ex.order_id LIMIT 10))                  AS missing_sample,
       (SELECT COUNT(*) FROM gap)::int                                 AS gap_orders,
       (SELECT COALESCE(SUM(revenue), 0) FROM gap)::float8             AS gap_revenue
"""
LOG_START_SQL = (
    "INSERT INTO customer_lifespan_sync_log (status) VALUES ('running') RETURNING id"
)
LOG_OK_SQL = """
UPDATE customer_lifespan_sync_log
   SET finished_at = NOW(), status = 'ok', v4_rows = $2, stored_v4_rows = $3,
       gap_fills = $4, v4_last_write = $5, reconciliation = $6::jsonb
 WHERE id = $1
"""
LOG_FAILED_SQL = """
UPDATE customer_lifespan_sync_log
   SET finished_at = NOW(), status = 'failed', error = $2
 WHERE id = $1
"""
LAST_OK_SYNC_SQL = """
SELECT finished_at FROM customer_lifespan_sync_log
 WHERE status = 'ok' ORDER BY finished_at DESC LIMIT 1
"""
COUNT_TEAMS_SQL = "SELECT COUNT(*) FROM customer_lifespan_customer_team"
DELETE_TEAMS_SQL = "DELETE FROM customer_lifespan_customer_team"
INSERT_TEAM_SQL = """
INSERT INTO customer_lifespan_customer_team (customer_id, team_id, last_ship) VALUES ($1, $2, $3)
"""
LOG_REFRESH_START_SQL = """
INSERT INTO customer_lifespan_refresh_log (kind, status) VALUES ($1, 'running') RETURNING id
"""
LOG_REFRESH_OK_SQL = """
UPDATE customer_lifespan_refresh_log SET finished_at = NOW(), status = 'ok', row_count = $2 WHERE id = $1
"""
LOG_REFRESH_FAILED_SQL = """
UPDATE customer_lifespan_refresh_log SET finished_at = NOW(), status = 'failed', error = $2 WHERE id = $1
"""
LAST_REFRESH_OK_SQL = """
SELECT MAX(finished_at) FROM customer_lifespan_refresh_log WHERE kind = $1 AND status = 'ok'
"""


def division_of(division_team: str | None) -> str:
    """v4 ``division_team`` → the report's division label.

    Only TEAM1-5 is CORP; anything else (a new team, NULL) is ``OTHER`` — shown
    under "All", never silently inside CORP (review 2026-10-29). Measured
    2026-10-29: TMS since 2026-07-01 holds only TEAM-DFW and TEAM1-5.
    """
    team = (division_team or "").strip()
    if team == DFW_TEAM_ID:
        return "DFW"
    return "CORP" if team in CORP_TEAM_IDS else "OTHER"


def v4_records(rows) -> list[tuple]:
    """v4 rows → stage tuples (``STAGE_COLUMNS`` order) — pure, so a test can pin them."""
    return [
        (r["company_id"], r["order_id"], r["ship_date"], r["customer_id"], r["customer_name"],
         division_of(r["division_team"]), r["revenue"], r["carrier_pay"], r["margin"])
        for r in rows
    ]


def latest_team_records(rows) -> list[tuple]:
    """v4 customer × team rows → (customer, team of its latest load, that date). Pure.

    Two teams on one day: the one with more orders, then by name, so a re-run cannot flip it.
    """
    best: dict[str, tuple] = {}
    for r in rows:
        rank = (r["last_ship"], r["orders"], r["team_id"])
        if r["customer_id"] not in best or rank > best[r["customer_id"]]:
            best[r["customer_id"]] = rank
    return sorted((cid, rank[2], rank[0]) for cid, rank in best.items())


def reconciliation(row) -> dict:
    """``RECON_SQL``'s one row → the JSON the page shows (same keys as round 1). Pure."""
    excel_orders, matched = int(row["excel_orders"]), int(row["matched"])
    excel_rev, v4_rev = float(row["excel_revenue"]), float(row["datalake_revenue"])
    return {
        "window": [EXCEL_UNTIL.isoformat(), EXCEL_LAST_SHIP.isoformat()],
        "excel_orders": excel_orders,
        "matched": matched,
        "missing_in_datalake": excel_orders - matched,
        "missing_sample": list(row["missing_sample"] or []),
        "voided_in_datalake": 0,        # v4 mirrors shipped orders only: a void reads as missing
        "excel_revenue": round(excel_rev, 2),
        "datalake_revenue": round(v4_rev, 2),
        "revenue_diff": round(v4_rev - excel_rev, 2),
        "orders_revenue_off_over_1usd": int(row["off_over_1usd"]),
        "orders_ship_month_moved": int(row["month_moved"]),
        "gap_fill_orders": int(row["gap_orders"]),
        "gap_fill_revenue": round(float(row["gap_revenue"]), 2),
    }


async def _stage_v4(gold, conn, now_cst: datetime) -> tuple[int, datetime]:
    """Stream every shipped v4 order into a session TEMP table, ``CHUNK_ROWS`` at a time.

    Bounded memory (one chunk), and the shared tables are not touched yet. Gold is read
    inside a READ ONLY transaction (a cursor needs one); the hub copies autocommit.
    """
    last_write = await gold.fetchval(V4_FRESHNESS_SQL)
    if last_write is None or now_cst - last_write > MAX_SOURCE_AGE:
        raise RuntimeError(f"budget_report_v4 is stale (last write {last_write}) — sync refused")
    await conn.execute(DROP_STAGE_SQL)
    await conn.execute(STAGE_DDL)
    staged = 0
    async with gold.acquire() as g, g.transaction(readonly=True):
        cursor = await g.cursor(
            V4_ORDERS_SQL, pad_variants(COMPANIES, width=4), list(SHIPPED_STATUSES),
            datetime.combine(V4_FROM, datetime.min.time()), pad_variants(SALES_TEAMS, width=8),
        )
        while chunk := await cursor.fetch(CHUNK_ROWS):
            await conn.copy_records_to_table(STAGE_TABLE, records=v4_records(chunk), columns=STAGE_COLUMNS)
            staged += len(chunk)
    await conn.execute(ANALYZE_STAGE_SQL)
    return staged, last_write


def _rowcount(status: str) -> int:
    """asyncpg command tag ('INSERT 0 12', 'DELETE 3') → 12 / 3."""
    try:
        return int(status.rsplit(" ", 1)[-1])
    except (ValueError, AttributeError):
        return 0


async def _merge(conn, staged: int) -> tuple[int, int, int]:
    """Refuse a shrunk read, then upsert + delete in ONE transaction. Returns (written, removed, kept)."""
    stored = await conn.fetchval(COUNT_V4_SQL) or 0
    if stored > 200 and staged < stored * SHRINK_FLOOR:
        raise RuntimeError(f"v4 returned {staged} orders vs {stored} stored — refusing to shrink")
    async with conn.transaction():
        written = _rowcount(await conn.execute(UPSERT_V4_SQL, timeout=MERGE_TIMEOUT))
        removed = _rowcount(await conn.execute(DELETE_GONE_V4_SQL, timeout=MERGE_TIMEOUT))
        limit = max(MAX_REMOVED_FLOOR, int(stored * MAX_REMOVED_SHARE))
        if removed > limit:  # raising inside the block rolls the whole merge back
            raise RuntimeError(f"v4 sync would remove {removed} orders (limit {limit}) — "
                               "partial gold reload? refused, nothing changed")
        kept = await conn.fetchval(COUNT_V4_SQL)
    return written, removed, kept


async def _check_workbook(hub) -> dict | None:
    """The workbook check. Fails SOFT: the merge already committed, so a failed check must
    not record the sync as failed (that would also re-sync on every startup)."""
    try:
        return reconciliation(await hub.fetchrow(RECON_SQL, EXCEL_UNTIL, EXCEL_LAST_SHIP))
    except Exception as e:  # noqa: BLE001 — logged; the page hides the check
        logger.error("customer lifespan workbook check failed: %s: %s", type(e).__name__, e)
        return None


async def sync_from_datalake(hub, gold, now_cst: datetime) -> dict:
    """Mirror v4 into ``customer_lifespan_v4_orders``, check the workbook, log the run. RAISES.

    One sync at a time: a run that finds another one holding the lock SKIPS (not a
    failure — the other run does the work), so a startup catch-up and the :35 job can
    never apply an older snapshot over a newer one. Stage first (no lock on the shared
    table), refuse a stale / shrunk read or a mass delete, then ONE short transaction.
    The run row is written FIRST, so a crash leaves a ``running``/``failed`` row.
    """
    if hub is None or gold is None:
        raise RuntimeError("customer lifespan sync: analytics_hub or gold pool missing")
    async with hub.acquire() as conn:
        if not await conn.fetchval(TRY_LOCK_SQL, SYNC_LOCK_KEY):
            logger.info("customer lifespan sync skipped: another sync is running")
            return {"skipped": True}
        try:
            log_id = await conn.fetchval(LOG_START_SQL)
            try:
                try:
                    staged, last_write = await _stage_v4(gold, conn, now_cst.replace(tzinfo=None))
                    written, removed, kept = await _merge(conn, staged)
                finally:
                    try:  # a broken connection must not mask the real error
                        await conn.execute(DROP_STAGE_SQL)
                    except Exception as drop_err:  # noqa: BLE001 — logged; the pool discards it
                        logger.warning("customer lifespan stage drop failed: %s", type(drop_err).__name__)
                recon = await _check_workbook(conn)
                await conn.execute(LOG_OK_SQL, log_id, staged, kept,
                                   recon["gap_fill_orders"] if recon else None, last_write,
                                   json.dumps(recon))
                return {"v4_rows": staged, "stored_v4_rows": kept, "written": written,
                        "removed": removed, "matched": recon and recon["matched"],
                        "excel_orders": recon and recon["excel_orders"]}
            except Exception as e:
                await conn.execute(LOG_FAILED_SQL, log_id, f"{type(e).__name__}: {e}"[:500])
                raise
        finally:
            try:
                await conn.execute(UNLOCK_SQL, SYNC_LOCK_KEY)
            except Exception as unlock_err:  # noqa: BLE001 — a closed session frees its locks
                logger.warning("customer lifespan unlock failed: %s", type(unlock_err).__name__)


async def last_ok_sync(hub) -> datetime | None:
    return await hub.fetchval(LAST_OK_SYNC_SQL)


async def sync_customer_teams(hub, gold) -> int:
    """Replace the customer → latest team map in one transaction. RAISES on failure.

    Fetch-then-write; the run row is written first; a read under half the stored
    rows is refused, so a bad night keeps yesterday's teams.
    """
    if hub is None or gold is None:
        raise RuntimeError("customer lifespan teams: analytics_hub or gold pool missing")
    log_id = await hub.fetchval(LOG_REFRESH_START_SQL, "teams")
    try:
        rows = await gold.fetch(V4_TEAMS_SQL, pad_variants(COMPANIES, width=4),
                                list(SHIPPED_STATUSES), V4_TEAMS_SINCE)
        records = latest_team_records(rows)
        stored = await hub.fetchval(COUNT_TEAMS_SQL) or 0
        if not records or len(records) < stored * SHRINK_FLOOR:
            raise RuntimeError(f"v4 returned {len(records)} customers vs {stored} stored — refusing to shrink")
        async with hub.acquire() as conn, conn.transaction():
            await conn.execute(DELETE_TEAMS_SQL)
            await conn.executemany(INSERT_TEAM_SQL, records)
        await hub.execute(LOG_REFRESH_OK_SQL, log_id, len(records))
        return len(records)
    except Exception as e:
        await hub.execute(LOG_REFRESH_FAILED_SQL, log_id, f"{type(e).__name__}: {e}"[:500])
        raise
