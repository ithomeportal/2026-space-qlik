"""Code-made report: HR - Access Log Doors.

Replaces Bruno's legacy Qlik app `4573ff42-c0b5-48ef-9945-20861b7a6f63` (which lives
on the separate `unilink.us.qlikcloud.com` tenant) with a portal-native custom
report that reads the same tables directly.

Data source: `aivn_datalake_gold` — already wired via `get_datalake_gold_pool`
(no new env var needed).

Source tables:
  - `public.zk_gld_onlyfingerprint`   -- one row per ZKTeco fingerprint event
  - `public.timeoff_employee`         -- Graph-synced employee directory

Source tables (cont.):
  - `public.late_arrival_schedule_history` -- DATED expected-arrival rules; a
                                         trigger on `late_arrival_schedule` (the
                                         HR-editable rules) writes it
  - `public.app_auth_users`           -- team + shift roster, READ ONLY (owned
                                         by another system)

Business rules:
  * Expected arrival ("On Time Reference") comes from `late_arrival_schedule`,
    the same table the n8n workflow reads. Most specific rule wins:
    email > full_name > job_title > department. See `_EXPECTED_TIME_LOOKUP`.
    This used to be a hardcoded CASE here — a second copy of the same rules that
    had already drifted (it never learned the Aranza Romero 07:00 override).
  * SHIFT AWARENESS (Aug 2026). An expected_time at or after 12:00 marks an
    overnight shift. Its punches straddle midnight, so they are grouped by the
    EVENING the shift began, not by calendar date, and only a punch within
    [expected-3h, expected+6h] counts as an arrival.
    Before this, the first punch on a calendar date was a night worker's morning
    EXIT badge and got scored as a late arrival — the report was telling five
    recipients that the DFW night team was ~12 hours late every day.
    "No entry badge for this shift" is now absent from the report rather than
    being reported as lateness.
  * The arrival row per (employee, shift date) is the scoring row — later
    punches in that shift are ignored (in/out cycles).
  * `check_minutes` = TRUNC(EXTRACT(EPOCH FROM (expected - actual)) / 60).
      + >= -4    -> on time, incl. the 4 min 59 s grace (ON TIME)
      + <= -5    -> arrived 5+ minutes late  (OUT OF TIME)
      + NULL     -> no rule matched         (NOT ON TIME REFERENCE bucket)
    A true timestamp difference, so it stays correct across midnight. The old
    hour*60+minute form scored a 00:30 arrival against 19:30 as "19h early".

Department normalization:
  The source `timeoff_employee.department` has drift: `Pricin`/`Pricing`, `QA`/
  `Quality Assurance`, `Operations DFW`/`Operations (DFW)`. The CTE normalizes
  to the canonical spelling BEFORE the expected-time rules run, so 50+
  employees who would silently fall into "Not On Time Reference" now get
  scored correctly.

Perf notes:
  * Every query's CTE bounds `event_date BETWEEN $1-1 AND $2+1` FIRST so the
    128K-row table is narrowed before ROW_NUMBER() runs. The one-day overscan is
    deliberate — an overnight shift must be assembled whole before it can be
    attributed to a shift date — and `_scored_cte` narrows back to the exact
    range afterwards.
  * `/trend-30d` and `/by-department` have their own fixed windows so the main
    date filter doesn't change them (per the PDF annotations).
  * Indexes recommended on `zk_gld_onlyfingerprint (event_date)` and
    `zk_gld_onlyfingerprint (email)` -- see docs/SPEC-CUSTOM-REPORTS.md.
"""

from datetime import date, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, Query, Request

from app.clock import cst_today
from app.routers.access_doors_feed_health import add_door_feed_health_route
from app.routers.deps import get_datalake_gold_pool, require_report_access

# --------------------------------------------------------------------------
# SQL fragments (kept at module level, reused by every endpoint)
# --------------------------------------------------------------------------

# Fold drift variants into the canonical department spelling Bruno's rules
# match against. Applied inside the CTE so downstream queries never see drift.
_DEPARTMENT_NORMALIZED = """
  CASE UPPER(TRIM(e.department))
    WHEN 'PRICIN'           THEN 'Pricing'
    WHEN 'QA'               THEN 'Quality Assurance'
    WHEN 'OPERATIONS DFW'   THEN 'Operations (DFW)'
    ELSE NULLIF(TRIM(e.department), '')
  END
"""

# IT department employees are excluded from this report (requested by HR — IT
# staff keep irregular hours so their punches are noise in the on-time metric).
# The REPLACE strips periods so dot-style spellings ("I.T.", "I.T") collapse to
# "IT". Covered variants: "IT", "I.T.", "I.T", "Information Technology",
# "IT Support" (any "IT " prefix). Case + trailing whitespace normalised via
# UPPER(TRIM(...)). NULL departments pass through (Graph-sync drift safety).
#
# 🔴 2026-09-11 — THIS FILTER HAD NEVER EXCLUDED ANYBODY.
#
# It was appended to the `LEFT JOIN public.app_auth_users u ON ...` clause, one
# line below it and indented as if it belonged to the FROM list. In a LEFT JOIN
# an ON-clause predicate cannot remove a row: it only decides whether the RIGHT
# side matches. So for every IT employee it quietly set `u.*` to NULL and passed
# the punch straight through. Measured the day it was found: 7 IT people in the
# last 7 days, out of 87. The comment said "applied inside the JOIN so every
# endpoint drops them uniformly", which is exactly what a reader would check and
# exactly what was not happening — the intent was documented, never executed.
#
# ⚠ A filter in the wrong clause does not error and does not look wrong. It is
# the mirror image of the 2026-08-21 window-as-WHERE bug one file over: there a
# predicate that should have ordered was filtering and DELETED people; here a
# predicate that should have filtered was joining and deleted nobody. Both
# render perfectly. Whenever a filter lives next to a LEFT JOIN, check which
# clause it is actually in.
#
# It is now applied in the WHERE, where it does what it says.
#
# ⚠ EXCEPT the people named in late_arrival_report_override (requested
# 2026-09-11: "This specific users are no longer an exception even if they are
# inside IT division"). Keyed on E-MAIL ONLY — a department or job_title key
# would re-admit all 29 people in IT with every page rendering perfectly, which
# is the precise opposite of the standing rule. Same table, same semantics as
# n8n workflow PSanv3Sz1qS9yMbf; the two surfaces must agree, so change both.
_EXCLUDE_IT_SQL = """
  AND (
    EXISTS (
      SELECT 1 FROM public.late_arrival_report_override o
       WHERE o.active
         AND o.include_it
         AND lower(btrim(o.email)) = lower(btrim(e.email))
    )
    OR e.department IS NULL
    OR (
      UPPER(REPLACE(TRIM(e.department), '.', '')) NOT IN ('IT', 'INFORMATION TECHNOLOGY')
      AND UPPER(REPLACE(TRIM(e.department), '.', '')) NOT LIKE 'IT %'
    )
  )
"""

# Expected-arrival timestamp for this row. NULL when no rule matches -> the
# row falls in the "Not On Time Reference" bucket. Order matters: the
# `Operations (DFW) / Operations Intern` exception must come BEFORE the
# general `Operations (DFW) -> 06:30` rule.
#
# DATED (2026-12-15). A day is scored with the rule in force THAT day, read from
# the history table, never with today's value. HR moved DFW 07:30 -> 06:30 on
# 12-14 and today's value would have turned 260 correct December arrivals into
# lates. `g.seg_from` is the first day of a span in which no rule changed. When no
# version covers the day (a rule created later), the open version is used, so a
# new rule never turns earlier days into "Not On Time Reference".
# Table + semantics: /BOT/n8n-mcp sql/late-arrival-schedule-history.sql. Mirrors
# n8n sql/dfw-attendance-arrivals.sql - change both together.
_HISTORY_TABLE = "public.late_arrival_schedule_history"
_EXPECTED_TIME_LOOKUP = f"""
  (
    SELECT s.expected_time
      FROM {_HISTORY_TABLE} s
     WHERE ((s.valid_from <= g.seg_from
             AND (s.valid_to IS NULL OR g.seg_from < s.valid_to))
            OR s.valid_to IS NULL)
       AND (s.email      IS NULL OR lower(btrim(s.email))      = p.em)
       AND (s.full_name  IS NULL OR lower(btrim(s.full_name))  = lower(p.nm))
       AND (s.job_title  IS NULL OR lower(btrim(s.job_title))  = lower(p.jt))
       AND (s.department IS NULL OR lower(btrim(s.department)) = lower(p.dep))
     ORDER BY (s.valid_from <= g.seg_from) DESC,
              (s.email      IS NOT NULL)::int * 1000
            + (s.full_name  IS NOT NULL)::int * 100
            + (s.job_title  IS NOT NULL)::int * 10
            + (s.department IS NOT NULL)::int DESC,
              s.id
     LIMIT 1
  )
"""


def _segment_join(alias: str, day_expr: str) -> str:
    return f"""
        LEFT JOIN person_rule {alias}
          ON {alias}.em = p.em
         AND {alias}.rule_key = ({_RULE_KEY.replace('k.', 'p.')})
         AND {day_expr} >= {alias}.seg_from
         AND ({alias}.seg_to IS NULL OR {day_expr} < {alias}.seg_to)
    """

# A shift whose expected start is at or after noon runs overnight, so its punches
# straddle midnight. Group them by the EVENING the shift began — otherwise the
# first punch on a calendar date is the night worker's morning EXIT badge and it
# gets scored as a late arrival. That is what produced
# "Ruben Aguilera | 06:30 AM | 7:12 AM | 42 min" for a man whose shift had just
# ended at 07:12, and -729 min for colleagues who arrived on time at 18:39.
# ⚠ ONLY back-date a punch that could actually belong to that shift (2026-08-21).
# Back-dating every pre-noon punch was one of two ways a STALE rule deleted a
# person from this report. Jorge De Leon moved to days but kept a 19:30 rule, so
# his 06:27 punch was attributed to YESTERDAY's shift — outside whatever date
# range the user was looking at. His manager reported "he badged, the door
# opened, but the records do not show". Both mechanisms had to go; fixing only
# the window below would have left the row on the wrong day.
# The bound is the shift's own window, not a new number. Mirrors
# /BOT/n8n-mcp sql/late-arrival-shift-aware.sql — change both together.
#
# ⚠ WEEKDAY RULES (2026-11-18). A punch is tested against the PREVIOUS day's
# start (`ex_prev`), because the shift it might belong to began yesterday — and
# yesterday can be a different weekday rule. Antonio Pena works nights 18:00
# Mon-Fri but a DAY shift at 08:00 on Saturday (Katerine, 2026-11-17: "los
# sábados que llega a las 8am el reporte busca la huella cercana a las 6pm").
_BACKDATE_PREDICATE = """
    (a.ex_prev >= TIME '12:00'
     AND a.event_time::time < TIME '12:00'
     AND a.event_time <= (a.event_time::date - 1) + a.ex_prev + INTERVAL '6 hours')
"""
_SHIFT_DATE_EXPR = f"""
  CASE WHEN {_BACKDATE_PREDICATE} THEN a.event_time::date - 1
       ELSE a.event_time::date
  END
"""
# The start the chosen shift date is scored against: the back-dated shift's own
# (yesterday's) start, else today's. Same predicate, so the two cannot disagree.
_SHIFT_EXPECTED_EXPR = f"""
  CASE WHEN {_BACKDATE_PREDICATE} THEN a.ex_prev
       ELSE a.ex_today
  END
"""

# Per-weekday start, keyed on e-mail only (table + rationale:
# /BOT/n8n-mcp sql/late-arrival-schedule-weekday.sql). `weekday` is
# EXTRACT(dow) of the SHIFT date, 0 = Sunday. A LEFT JOIN on its unique
# (email, weekday) key — at most one row, so it can never fan a punch out, and
# uncorrelated, so it hashes instead of running a subplan per punch.
_WEEKDAY_TABLE = "public.late_arrival_schedule_weekday"


def _weekday_join(alias: str, day_expr: str) -> str:
    return f"""
        LEFT JOIN {_WEEKDAY_TABLE} {alias}
          ON {alias}.active
         AND lower(btrim({alias}.email)) = s.em
         AND {alias}.weekday = EXTRACT(dow FROM {day_expr})::int
    """

# Only a punch near the expected start counts as an arrival. Two things follow:
# a night worker badging OUT at 07:00 is no longer scored as a late arrival, and
# "no entry badge recorded for this shift" stops being reported as lateness.
_ARRIVAL_WINDOW = "INTERVAL '3 hours'", "INTERVAL '6 hours'"

# Team label, derived from the datalake auth roster — the only directory whose
# team + shift assignment matches the org's own DFW roster person for person, and
# where "Team 5" is actually defined (TM5 = Ali Cisneros + Kraufeerg Derflingher).
# Read-only: that table belongs to another system, so gaps surface as
# "Unassigned" rather than being patched from here.
_TEAM_LABEL_EXPR = """
  CASE
    WHEN u.shift = 'nightshift'     THEN 'Night'
    WHEN u.shift = 'weekend'        THEN 'Weekend'
    WHEN u.team_id ~ '^TM[0-9]+$'   THEN 'Team ' || substring(u.team_id from 3)
    WHEN u.team_id ~ '^TEAM[0-9]+$' THEN 'Team ' || substring(u.team_id from 5)
    ELSE 'Unassigned'
  END
"""

# Integer-minute delta (expected - actual). Positive = on time, negative = late.
#
# A true timestamp difference, not hour*60+minute of each side. The old clock
# arithmetic broke across midnight — a 00:30 arrival against a 19:30 expected
# computed as "19 hours early" — and it disagreed with the n8n workflow by up to
# a minute. Both now truncate the same epoch difference.
_CHECK_MINUTES_EXPR = """
  TRUNC(EXTRACT(EPOCH FROM (expected - event_time)) / 60)::int
"""

# ⚠ DISPLAY ONLY. Monterrey -> Chicago, for the two timestamps a user reads.
#
# The scanner is one building in Monterrey, Nuevo Leon, and writes naive
# America/Monterrey wall clock; `late_arrival_schedule.expected_time` is stored on
# that same clock. So SCORING stays raw-vs-raw — `_CHECK_MINUTES_EXPR` above must
# keep reading the unconverted `expected` and `event_time`, or the five scope
# clones and the DFW digest would each need re-verifying.
#
# ⚠ Mexico dropped DST in 2022 and Monterrey is not a border municipality, so it
# is UTC-6 all year while Chicago is UTC-5 for ~7.5 months. The gap is +1 h until
# the first Sunday in November and 0 h after — NEVER a constant. `AT TIME ZONE`
# twice is the only correct form; `+ INTERVAL '1 hour'` is right today and
# silently wrong from 2026-11-01.
#
# Converting both sides equally leaves punctuality untouched; converting one side
# would make every arrival an hour later than its expected time. Mirrors
# /BOT/n8n-mcp sql/late-arrival-shift-aware.sql — change both together.
def _as_cst(column: str) -> str:
    return f"({column} AT TIME ZONE 'America/Monterrey' AT TIME ZONE 'America/Chicago')"


# The three mutually-exclusive buckets a `scored` row falls into. Written ONCE,
# here, and reused by every endpoint in this module, by every scope-locked clone
# in `scoped_access_doors.py`, and by the DFW delays digest. Before this, the
# pair was re-typed at nine call sites; a report that re-types the definition of
# its own headline metric is a report that will one day disagree with itself
# (SPEC-CODE-RULES §69 — one metric, one named definition).
#
# ⚠ "Not on time reference" is NOT "on time". A row with no matching rule in
# `late_arrival_schedule` cannot be scored at all, so it must be counted in
# neither bucket — folding it into ON_TIME would flatter every rate, and folding
# it into OUT_OF_TIME would accuse people the report has no expectation for.
_NOT_ON_TIME_REF_PREDICATE = "expected IS NULL"
# GRACE (HR, 2026-10-19): 4 min 59 s after the scheduled start is still On Time;
# Out of Time starts at 5 minutes. check_minutes is TRUNCated toward zero, so a
# 4:59 arrival reads -4 (on time) and 5:00 reads -5 (out of time). Same rule as
# /BOT/n8n-mcp's daily Late Arrivals, DFW Attendance Flags and Presence reports —
# change all of them together.
LATE_GRACE_MINUTES = 5
_ON_TIME_PREDICATE = (
    f"(expected IS NOT NULL AND {_CHECK_MINUTES_EXPR} >= -{LATE_GRACE_MINUTES - 1})"
)

# OUT OF TIME: 5 or more truncated minutes late. Exactly the complement of
# _ON_TIME_PREDICATE on rows that have an expected time.
_OUT_OF_TIME_PREDICATE = (
    f"(expected IS NOT NULL AND {_CHECK_MINUTES_EXPR} <= -{LATE_GRACE_MINUTES})"
)

# Plain-language wording for the same rule, so an e-mail/tooltip explaining
# "Out of Time" cannot drift from the SQL that computes it.
OUT_OF_TIME_DEFINITION = (
    "A day is counted Out of Time when the employee's first badge-in for that "
    "shift is later than their scheduled start time by 5 minutes or more "
    "(4 min 59 s grace). Days with no scheduled start on file are not "
    "scored at all \u2014 they count as neither on time nor out of time."
)


# One directory row per e-mail (2026-12-10). Three active people also have an old
# deleted record with another job title; joining both doubled their punches and
# the page showed either title at random. A record with a department comes first
# (a blank one would drop the person from every department page; same order as
# the n8n DFW Attendance and Presence rosters), then the live record. A person
# whose only record is deleted is KEPT. The IT exclusion reads the chosen record.
_DIRECTORY_CTE = """
    directory AS MATERIALIZED (
        SELECT DISTINCT ON (TRIM(t.email))
               TRIM(t.email) AS email_key,
               t.email, t.display_name, t.job_title, t.department
          FROM public.timeoff_employee t
         WHERE COALESCE(t.email, '') <> ''
         ORDER BY TRIM(t.email),
                  (NULLIF(TRIM(t.department), '') IS NULL),
                  (t.is_deleted IS TRUE),
                  (t.account_enabled IS TRUE) DESC,
                  t.updated_at DESC NULLS LAST,
                  t.id
    )"""

# NULL-safe identity of the columns a schedule rule can match on. A row's text
# form is hashable and keeps NULL apart from ''; `=` on each column would drop
# the rule of anyone with no job title or department.
_RULE_KEY = "ROW(k.nm, k.jt, k.dep)::text"


def _first_punch_cte(start_placeholder: str, end_placeholder: str) -> str:
    """CTE body (no leading `WITH`) yielding every punch in range, annotated with
    normalized department + job_title + name + team, and the employee's expected
    arrival time from `late_arrival_schedule`.

    The placeholders ($1, $2, ...) are passed in by the caller — they must
    line up with the corresponding values in the params list.

    The scan is widened by a day either side of the requested range: a night
    shift that began the evening before the window, or ends the morning after,
    must be assembled whole before it can be attributed to the right shift date.
    """
    before, after = _ARRIVAL_WINDOW
    return f"""
    {_DIRECTORY_CTE},
    punches AS MATERIALIZED (
        SELECT
            TRIM(z.full_name)                                AS nm,
            lower(btrim(COALESCE(m.email, z.email)))         AS em,
            z.event_time,
            TRIM(e.job_title)                                AS jt,
            {_DEPARTMENT_NORMALIZED}                         AS dep,
            {_TEAM_LABEL_EXPR}                               AS team,
            COALESCE(e.display_name, z.full_name)            AS ident
        FROM public.zk_gld_onlyfingerprint z
        -- 2026-10-14: a badge whose scanner record has no e-mail (or a wrong
        -- one) is attached by EXACT scanner name. Juan Pablo Mendez (DFW) was
        -- enrolled with none and was in no KPI here for seven months. Mirrors
        -- the `zk` CTE in n8n sql/late-arrival-shift-aware.sql; the table and
        -- its rationale: n8n sql/zk-badge-email-map.sql.
        LEFT JOIN public.zk_badge_email_map m
          ON m.active
         AND lower(btrim(m.scanner_name)) = lower(btrim(z.full_name))
        JOIN directory e
          ON TRIM(COALESCE(m.email, z.email)) = e.email_key
        -- LEFT, never INNER: two DFW people have no row in the auth roster and
        -- an inner join would silently drop them from every KPI.
        LEFT JOIN public.app_auth_users u
          ON lower(btrim(u.email)) = lower(btrim(e.email))
        WHERE z.event_date BETWEEN ({start_placeholder}::date - 1)
                               AND ({end_placeholder}::date + 1)
         -- The table holds card punches (4) as well as fingerprints (1) since
         -- 2026-09-28. 200 is the exit button pressed from inside: never an
         -- arrival. Excluded rather than allow-listing 1/4, so an unseen verify
         -- mode adds a person instead of deleting one. Mirrors n8n
         -- sql/late-arrival-shift-aware.sql.
         AND z.verify_mode_no IS DISTINCT FROM 200
         -- ⚠ IN THE WHERE, NOT IN THE LEFT JOIN'S ON CLAUSE. It sat there until
         -- 2026-09-11 and therefore excluded nobody — see _EXCLUDE_IT_SQL.
         {_EXCLUDE_IT_SQL}
    ),
    rule_segments AS MATERIALIZED (
        -- Spans of days in which no schedule rule changed. The first starts two
        -- days before the range: a punch on the overscan day can belong to the
        -- shift that began the evening before it.
        SELECT d AS seg_from, lead(d) OVER (ORDER BY d) AS seg_to
        FROM (SELECT {start_placeholder}::date - 2 AS d
              UNION
              SELECT c.d
                FROM (SELECT valid_from AS d FROM {_HISTORY_TABLE}
                      UNION SELECT valid_to FROM {_HISTORY_TABLE}) c
               WHERE c.d > {start_placeholder}::date - 2
                 AND c.d <= {end_placeholder}::date + 1) x
    ),
    person_rule AS MATERIALIZED (
        -- 2026-12-10: the rule lookup runs once per PERSON (and, since
        -- 2026-12-15, per span of unchanged rules), never per punch.
        -- As a column of `scheduled` the planner inlined it into every later
        -- CASE (22 subplans per punch): 09-01 -> 12-10 took 36-60 s against a
        -- 42 s timeout and HR saw an empty page.
        SELECT p.em, p.rule_key, g.seg_from, g.seg_to,
               {_EXPECTED_TIME_LOOKUP} AS base_time
        FROM (SELECT DISTINCT em, nm, jt, dep, {_RULE_KEY} AS rule_key
                FROM punches k) p
        CROSS JOIN rule_segments g
    ),
    scheduled AS MATERIALIZED (
        -- LEFT: a person with no rule keeps every punch (base times NULL).
        -- Spans never overlap, so neither join can fan a punch out.
        SELECT p.*, rt.base_time AS base_today, rp.base_time AS base_prev
        FROM punches p
        {_segment_join('rt', 'p.event_time::date')}
        {_segment_join('rp', 'p.event_time::date - 1')}
    ),
    weekday_rules AS (
        -- A weekday row REPLACES the base rule for that day. `ex_today` is the
        -- start of a shift beginning on the punch's own date, `ex_prev` of one
        -- that began the day before (the overnight case).
        SELECT s.*,
               COALESCE(wt.expected_time, s.base_today) AS ex_today,
               COALESCE(wp.expected_time, s.base_prev) AS ex_prev
        FROM scheduled s
        {_weekday_join('wt', 's.event_time::date')}
        {_weekday_join('wp', 's.event_time::date - 1')}
    ),
    attributed AS (
        SELECT a.*,
               {_SHIFT_DATE_EXPR}     AS shift_date,
               {_SHIFT_EXPECTED_EXPR} AS expected_time
        FROM weekday_rules a
    ),
    windowed AS (
        -- A person with no rule counts as in-window by definition: there is no
        -- expected start to be near, and they already have a bucket
        -- ("Not On Time Reference"). Keeping them TRUE preserves their ranking.
        SELECT w.*,
               (w.expected_time IS NULL
                OR (w.event_time >= w.shift_date + w.expected_time - {before}
               AND  w.event_time <= w.shift_date + w.expected_time + {after})
               ) AS in_window
        FROM attributed w
    ),
    first_punch AS (
        -- ⚠ The window ORDERS; it must never filter (2026-08-21).
        --
        -- As a WHERE it deleted anyone whose rule matched none of their punches:
        -- the row never reached any endpoint, so the person was absent from the
        -- portal entirely rather than merely unscored. Jorge De Leon was
        -- invisible that way for 17 of 21 days, and two colleagues with the same
        -- stale rule were never noticed at all.
        --
        -- An in-window punch still wins and is scored exactly as before. When a
        -- person has none, their earliest punch survives with `expected = NULL`,
        -- which puts them in the existing "Not On Time Reference" bucket — seen,
        -- and correctly excluded from both percentages. Scoring them instead
        -- would read a 06:27 punch against a 19:30 rule as 13 hours EARLY and
        -- silently inflate the on-time rate.
        SELECT
            r.nm, r.em, r.jt, r.dep, r.team, r.event_time,
            r.shift_date AS event_date,
            CASE WHEN r.expected_time IS NULL OR NOT r.in_window THEN NULL
                 ELSE r.shift_date + r.expected_time END AS expected,
            ROW_NUMBER() OVER (
                PARTITION BY r.shift_date, r.ident
                ORDER BY r.in_window DESC, r.event_time ASC
            ) AS rn
        FROM windowed r
    )
    """


def _scored_cte(
    start_placeholder: str,
    end_placeholder: str,
    alias: str = "scored",
) -> str:
    """CTE that keeps only the arrival row per (employee, shift date), then
    narrows back to the requested range.

    Input: `first_punch`. Output: one row per (employee, shift). The expected
    timestamp is already attached upstream, because shift-date attribution needs
    the expected time to know whether the shift crosses midnight.

    The range filter belongs HERE, not in `first_punch`: that CTE deliberately
    over-scans by a day either side so overnight shifts can be assembled whole.
    Narrowing after `rn` is computed is safe — `rn` partitions by shift_date, so
    dropping whole shift dates cannot renumber the ones that remain."""
    return f"""
    {alias} AS (
        SELECT nm, jt, dep, team, event_date, event_time, expected
        FROM first_punch
        WHERE rn = 1
          AND event_date BETWEEN {start_placeholder}::date AND {end_placeholder}::date
          -- 🔴 DOOR OUTAGE DAYS (2026-11-23). The 2ND FLOOR reader (~80 % of
          -- punches) was dark 11-16 11:28 -> 11-18 14:19 MTY (fingerprint
          -- re-registration); the few who badged at 3F Door hours later read as
          -- Out of Time. A shift date listed in public.door_feed_outage_day
          -- (n8n sql/door-feed-outage-day.sql — shared with DFW Attendance and
          -- Presence) is not scored by any report here. By SHIFT date
          -- (`event_date` is the shift date), after `rn`, like the range above.
          AND NOT EXISTS (
              SELECT 1 FROM public.door_feed_outage_day o
               WHERE o.active
                 AND o.outage_date = first_punch.event_date
          )
    )
    """


router = APIRouter(tags=["hr-access-doors"], prefix="/custom/hr-access-doors")
# Per-reader door-data health (2026-11-18) — see access_doors_feed_health.py.
add_door_feed_health_route(router, require_report_access("hr-access-doors"))


# --------------------------------------------------------------------------
# /filters  -- dropdown options for department / name / job_title
# --------------------------------------------------------------------------
@router.get("/filters")
async def filters(
    request: Request,
    _user: dict = Depends(require_report_access("hr-access-doors")),
):
    """Distinct departments, job titles, and employee names seen in the last
    90 days. Scoped to 90d so the dropdowns stay tight (ex-employees age out).
    """
    pool = get_datalake_gold_pool(request)
    since = cst_today() - timedelta(days=90)

    rows = await pool.fetch(
        f"""
        WITH {_first_punch_cte('$1', 'CURRENT_DATE')},
        {_scored_cte('$1', 'CURRENT_DATE')}
        SELECT DISTINCT dep AS department, jt AS job_title, nm AS full_name
        FROM scored
        """,
        since,
    )
    departments = sorted({r["department"] for r in rows if r["department"]})
    job_titles = sorted({r["job_title"] for r in rows if r["job_title"]})
    names = sorted({r["full_name"] for r in rows if r["full_name"]})

    return {
        "success": True,
        "data": {
            "departments": departments,
            "job_titles": job_titles,
            "names": names,
            "today": cst_today().isoformat(),
        },
    }


# --------------------------------------------------------------------------
# /kpis  -- the 6 cards: Log-In / Not-On-Ref / On Time / Out Time / % On / % Out
# --------------------------------------------------------------------------
@router.get("/kpis")
async def kpis(
    request: Request,
    start_date: Optional[date] = Query(None, description="YYYY-MM-DD, default today"),
    end_date: Optional[date] = Query(None, description="YYYY-MM-DD, default today"),
    department: Optional[str] = Query(None),
    name: Optional[str] = Query(None),
    job_title: Optional[str] = Query(None),
    _user: dict = Depends(require_report_access("hr-access-doors")),
):
    """KPI counts for the selected window + filters.

    Percentages use `scored_rows - not_on_time_ref` as the denominator,
    matching Bruno's Qlik formula exactly.
    """
    pool = get_datalake_gold_pool(request)
    s, e = _resolve_window(start_date, end_date)

    params: list = [s, e]
    filters_sql = _build_filters_sql(params, department, name, job_title)

    row = await pool.fetchrow(
        f"""
        WITH {_first_punch_cte('$1', '$2')},
             {_scored_cte('$1', '$2')}
        SELECT
          COUNT(DISTINCT nm)                                           AS log_in_employees,
          COUNT(*) FILTER (WHERE {_NOT_ON_TIME_REF_PREDICATE})                     AS not_on_time_ref,
          COUNT(*) FILTER (WHERE {_ON_TIME_PREDICATE})           AS on_time,
          COUNT(*) FILTER (WHERE {_OUT_OF_TIME_PREDICATE})          AS out_of_time,
          COUNT(*)                                                     AS total_rows
        FROM scored
        WHERE 1=1 {filters_sql}
        """,
        *params,
    )

    data = dict(row) if row else {}
    denom = int(data.get("total_rows") or 0) - int(data.get("not_on_time_ref") or 0)
    data["pct_on_time"] = (
        float(data["on_time"]) / denom if denom > 0 else None
    )
    data["pct_out_of_time"] = (
        float(data["out_of_time"]) / denom if denom > 0 else None
    )
    data["window"] = {"start": s.isoformat(), "end": e.isoformat()}
    return {"success": True, "data": data}


# --------------------------------------------------------------------------
# /rows  -- the big Access Log Doors table (paginated)
# --------------------------------------------------------------------------
@router.get("/rows")
async def rows(
    request: Request,
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    department: Optional[str] = Query(None),
    name: Optional[str] = Query(None),
    job_title: Optional[str] = Query(None),
    sort: str = Query("event_time_desc"),
    page: int = Query(1, ge=1),
    limit: int = Query(100, ge=1, le=500),
    _user: dict = Depends(require_report_access("hr-access-doors")),
):
    """Per-row table: Name, Event Date, Access Log Door, Job Title, Check,
    On Time Reference. Paginated + sortable."""
    pool = get_datalake_gold_pool(request)
    s, e = _resolve_window(start_date, end_date)

    sort_sql = {
        "event_time_desc": "event_time DESC, nm DESC",
        "event_time_asc": "event_time ASC, nm ASC",
        "check_desc": "check_minutes DESC NULLS LAST",
        "check_asc": "check_minutes ASC NULLS LAST",
        "name_asc": "nm ASC, event_time DESC",
        "department": "dep ASC, nm ASC",
    }.get(sort, "event_time DESC, nm DESC")

    offset = (page - 1) * limit
    params: list = [s, e]
    filters_sql = _build_filters_sql(params, department, name, job_title)

    count_params = list(params)
    params.extend([limit, offset])

    rows_out = await pool.fetch(
        f"""
        WITH {_first_punch_cte('$1', '$2')},
             {_scored_cte('$1', '$2')}
        SELECT
          nm                    AS full_name,
          event_date::text      AS event_date,
          {_as_cst('event_time')} AS event_time,
          jt                    AS job_title,
          dep                   AS department,
          {_as_cst('expected')} AS on_time_reference,
          CASE WHEN expected IS NULL THEN NULL ELSE {_CHECK_MINUTES_EXPR} END AS check_minutes
        FROM scored
        WHERE 1=1 {filters_sql}
        ORDER BY {sort_sql}
        LIMIT ${len(params) - 1} OFFSET ${len(params)}
        """,
        *params,
    )

    total = await pool.fetchval(
        f"""
        WITH {_first_punch_cte('$1', '$2')},
             {_scored_cte('$1', '$2')}
        SELECT COUNT(*)
        FROM scored
        WHERE 1=1 {filters_sql}
        """,
        *count_params,
    )

    data = [
        {
            "full_name": r["full_name"],
            "event_date": r["event_date"],
            "event_time": r["event_time"].isoformat() if r["event_time"] else None,
            "job_title": r["job_title"],
            "department": r["department"],
            "on_time_reference": (
                r["on_time_reference"].isoformat() if r["on_time_reference"] else None
            ),
            "check_minutes": r["check_minutes"],
        }
        for r in rows_out
    ]
    return {
        "success": True,
        "data": data,
        "meta": {
            "total": total or 0,
            "page": page,
            "limit": limit,
            "window": {"start": s.isoformat(), "end": e.isoformat()},
        },
    }


# --------------------------------------------------------------------------
# /trend-30d  -- rolling 30-day line chart (ignores main date + dept filter)
# --------------------------------------------------------------------------
@router.get("/trend-30d")
async def trend_30d(
    request: Request,
    name: Optional[str] = Query(None),
    job_title: Optional[str] = Query(None),
    _user: dict = Depends(require_report_access("hr-access-doors")),
):
    """On-Time vs Out-of-Time per day, fixed-window last 30 days.

    Bruno's PDF: "It should not change with the date filter. Show just the
    previous 30 days." Also ignores department per the same annotation.
    """
    pool = get_datalake_gold_pool(request)
    end = cst_today()
    start = end - timedelta(days=29)  # inclusive 30-day window

    params: list = [start, end]
    filters_sql = _build_filters_sql(params, None, name, job_title)

    rows_out = await pool.fetch(
        f"""
        WITH {_first_punch_cte('$1', '$2')},
             {_scored_cte('$1', '$2')}
        SELECT
          event_date::text AS event_date,
          COUNT(*) FILTER (WHERE {_ON_TIME_PREDICATE})  AS on_time,
          COUNT(*) FILTER (WHERE {_OUT_OF_TIME_PREDICATE}) AS out_of_time
        FROM scored
        WHERE 1=1 {filters_sql}
        GROUP BY event_date
        ORDER BY event_date ASC
        """,
        *params,
    )
    return {
        "success": True,
        "data": [dict(r) for r in rows_out],
        "meta": {"window": {"start": start.isoformat(), "end": end.isoformat()}},
    }


# --------------------------------------------------------------------------
# /by-department  -- bar chart (ignores department filter)
# --------------------------------------------------------------------------
@router.get("/by-department")
async def by_department(
    request: Request,
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    name: Optional[str] = Query(None),
    job_title: Optional[str] = Query(None),
    _user: dict = Depends(require_report_access("hr-access-doors")),
):
    """On-Time vs Out-of-Time per department for the selected window.

    Honors the date filter + name/job_title. Ignores the department filter
    (per the PDF: "It should not change with the department filter.").
    """
    pool = get_datalake_gold_pool(request)
    s, e = _resolve_window(start_date, end_date)

    params: list = [s, e]
    filters_sql = _build_filters_sql(params, None, name, job_title)

    rows_out = await pool.fetch(
        f"""
        WITH {_first_punch_cte('$1', '$2')},
             {_scored_cte('$1', '$2')}
        SELECT
          COALESCE(dep, '—')                                              AS department,
          COUNT(*) FILTER (WHERE {_ON_TIME_PREDICATE})              AS on_time,
          COUNT(*) FILTER (WHERE {_OUT_OF_TIME_PREDICATE})             AS out_of_time,
          COUNT(*) FILTER (WHERE {_NOT_ON_TIME_REF_PREDICATE})                        AS unscored
        FROM scored
        WHERE 1=1 {filters_sql}
        GROUP BY COALESCE(dep, '—')
        ORDER BY (
          COUNT(*) FILTER (WHERE {_ON_TIME_PREDICATE})
          + COUNT(*) FILTER (WHERE {_OUT_OF_TIME_PREDICATE})
        ) DESC
        """,
        *params,
    )
    return {
        "success": True,
        "data": [dict(r) for r in rows_out],
        "meta": {"window": {"start": s.isoformat(), "end": e.isoformat()}},
    }


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def _resolve_window(start_date: Optional[date], end_date: Optional[date]) -> tuple[date, date]:
    """Both default to today; swap if inverted. The user-facing filter default
    matches Bruno's Qlik spec: `Date (default value = today)`."""
    today = cst_today()
    s = start_date or today
    e = end_date or start_date or today
    if s > e:
        s, e = e, s
    return s, e


def _build_filters_sql(
    params: list,
    department: Optional[str],
    name: Optional[str],
    job_title: Optional[str],
) -> str:
    """Append filter values to `params` and return the AND fragment.

    Caller must have already pushed the date-window params ($1 and $2) onto
    `params` before invoking this helper.
    """
    parts: list[str] = []
    if department:
        params.append(department)
        parts.append(f"dep = ${len(params)}")
    if name:
        params.append(name)
        parts.append(f"nm = ${len(params)}")
    if job_title:
        params.append(job_title)
        parts.append(f"jt = ${len(params)}")
    return ("".join(f" AND {p}" for p in parts)) if parts else ""
