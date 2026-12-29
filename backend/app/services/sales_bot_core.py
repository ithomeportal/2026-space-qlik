"""Sales-Bot Performance — pure definitions (request 2026-12-01, "BOT Dashboard.pdf").

The report reads the AI sales agent's own database (``sales_agent``, written by
/BOT/seamless-pipedrive, watched by /BOT/botsales-console). The router fetches
ONE row per company for the window; everything here is pure and offline-tested:
the window, the filter bar, the Pipedrive stage bucket, and every aggregate.

Definitions (owner PDF notes, page 2-3):

* **Companies sourced** — companies the bot sourced in the window (``sourced_on``),
  emailed or not (request 2026-12-03; the console's "Companies sourced" card).
* **Companies contacted** — distinct companies with ≥1 SENT email in the window.
* **Emails sent** — SENT emails in the window, at those companies.
* **Companies in Pipedrive** ("Active") — a contacted company whose agent deal is
  still in Pipedrive: open at a tracked stage, Won or Lost. Deleted, moved to the
  Deactivated pipeline, any other column, or no deal yet = **Other**.
* **Engaged accounts** — Active, at any stage past On Hold (New Lead … Won/Lost).
* **Reply rate %** — Engaged ÷ Active.
* **Decision-maker (success) rate %** — Reached DM … Won/Lost ÷ Active.
* **Industry stage %** — n ÷ (Contacted − Other)  (PDF: Apparel New Lead 2 ÷ 85).

⚠ A deal's stage is where it stands NOW (``deal_snapshots``, refreshed by every
sequencer run); the window selects WHICH companies (emailed in it), never which
stage. Same rule as the console's industry table.

⚠ Stages are matched by SQUASHED name (letters+digits, lower) — the agent's
AUTOBOT pipeline and the reps' DEALS pipeline carry the same column names under
different ids, and live names are 'On HOLD' / 'New LEAD'.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

# ── Roster ───────────────────────────────────────────────────────────────────
# Rep keys are the agent's (`companies.assigned_rep`, domain/reps.ts). Division
# from the owner's PDF (page 5, "Action needed" mock): Eduardo + Miguel = CORP,
# Iris + Patricio = DFW. Both left in Dec-2026 and stay listed for their history; Jennifer
# took over the DFW desk (owner, 2026-12-29).
REPS: tuple[tuple[str, str, str], ...] = (
    ("eduardo", "Eduardo", "CORP"),
    ("iris", "Iris", "DFW"),
    ("jennifer", "Jennifer", "DFW"),
    ("miguel", "Miguel", "CORP"),
    ("patricio", "Patricio", "DFW"),
)
REP_KEYS: tuple[str, ...] = tuple(k for k, _, _ in REPS)
REP_NAME = {k: n for k, n, _ in REPS}
REP_DIVISION = {k: d for k, _, d in REPS}
DIVISIONS = ("CORP", "DFW")


def rep_name(rep: str | None) -> str:
    return REP_NAME.get(rep or "", (rep or "—").capitalize())


def rep_division(rep: str | None) -> str:
    return REP_DIVISION.get(rep or "", "—")


# ── Industries and stages ────────────────────────────────────────────────────
# Sales' pursued industries in THEIR order, spelled exactly as companies.industry
# (two carry commas). Others the agent contacted earlier follow, so the table's
# Total always equals the Companies Contacted card.
PURSUED_INDUSTRIES: tuple[str, ...] = (
    "Apparel & Fashion",
    "Automotive",
    "Consumer Goods & Retail",
    "Electronics & Hardware",
    "Food & Beverage",
    "Household, Personal, & Beauty",
    "Manufacturing & engineering",
    "Metals, Mining & Materials",
)

OPEN_STAGES: tuple[tuple[str, str], ...] = (
    ("onhold", "On Hold"),
    ("newlead", "New Lead"),
    ("reacheddm", "Reached DM"),
    ("scheduledcustomermeeting", "Scheduled Customer Meeting"),
    ("receivedlanestoquote", "Received Lanes to Quote"),
    ("quoted", "Quoted"),
    ("rateacceptedinbusiness", "Rate Accepted in Business"),
)
CLOSED_STAGES: tuple[tuple[str, str], ...] = (("won", "Won"), ("lost", "Lost"))
STAGES: tuple[tuple[str, str], ...] = OPEN_STAGES + CLOSED_STAGES
STAGE_KEYS: tuple[str, ...] = tuple(k for k, _ in STAGES)
STAGE_LABEL = dict(STAGES) | {"other": "Other"}
OTHER = "other"
# Engaged = past On Hold; decision-maker = Reached DM onward (incl. Won/Lost).
ENGAGED_KEYS = frozenset(STAGE_KEYS[1:])
DM_KEYS = frozenset(STAGE_KEYS[2:])
_OPEN_KEYS = frozenset(k for k, _ in OPEN_STAGES)


def squash(name: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def stage_bucket(deal_id: Any, status: str | None, pipeline: str | None, stage: str | None) -> str:
    """Where the company's agent deal stands now → a STAGE_KEYS key or ``other``."""
    if deal_id is None or status is None:
        return OTHER  # no deal yet, or not read yet — not confirmed in Pipedrive
    if status == "won":
        return "won"
    if status == "lost":
        return "lost"
    if status != "open":
        return OTHER  # deleted
    if squash(pipeline) == "deactivated" or squash(stage) == "deactivated":
        return OTHER
    key = squash(stage)
    return key if key in _OPEN_KEYS else OTHER


# ── Window ───────────────────────────────────────────────────────────────────
RANGES = ("today", "week", "month", "all", "custom")
DEFAULT_RANGE = "all"
MAX_SEARCH = 100


@dataclass(frozen=True)
class Window:
    """Central calendar days, both ends inclusive. None = open end."""

    key: str
    start: date | None
    end: date | None


def resolve_window(key: str, start: date | None, end: date | None, today: date) -> Window:
    if key == "today":
        return Window(key, today, today)
    if key == "week":  # Monday-start, like the console's date_trunc('week')
        return Window(key, today - timedelta(days=today.weekday()), today)
    if key == "month":
        return Window(key, today.replace(day=1), today)
    if key == "custom":
        if start and end and start > end:
            raise ValueError("From must be on or before To")
        return Window(key, start, end)
    return Window("all", None, None)


def in_window(d: date | None, w: Window) -> bool:
    if d is None:
        return False
    return (w.start is None or d >= w.start) and (w.end is None or d <= w.end)


# ── Filter bar ───────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Filters:
    """Everything but the window. Empty = Any."""

    search: str = ""
    division: str = ""
    rep: str = ""
    industry: str = ""
    state: str = ""
    in_pipedrive: str = ""  # "" | "yes" | "no"


def _haystack(row: Mapping[str, Any]) -> str:
    rep = row.get("assigned_rep")
    parts = (row.get("name"), row.get("domain"), row.get("industry"), rep, rep_name(rep), row.get("state"))
    return " ".join(str(p) for p in parts if p).lower()


def matches(row: Mapping[str, Any], f: Filters, *, use_pipedrive: bool = True) -> bool:
    """Attribute filters on a company row (needs ``bucket`` when use_pipedrive)."""
    rep = row.get("assigned_rep")
    if f.rep and rep != f.rep:
        return False
    if f.division and rep_division(rep) != f.division:
        return False
    if f.industry and row.get("industry") != f.industry:
        return False
    if f.state and (row.get("state") or "") != f.state:
        return False
    if use_pipedrive and f.in_pipedrive:
        active = row.get("bucket", OTHER) != OTHER
        if (f.in_pipedrive == "yes") != active:
            return False
    term = f.search.strip().lower()
    return not term or term in _haystack(row)


# ── Aggregates ───────────────────────────────────────────────────────────────
def pct(n: int, d: int) -> float | None:
    return round(100.0 * n / d, 1) if d else None


def _tally(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    contacted = emails = 0
    stages = {k: 0 for k in STAGE_KEYS}
    other = 0
    for r in rows:
        contacted += 1
        emails += int(r.get("emails") or 0)
        b = r.get("bucket", OTHER)
        if b == OTHER:
            other += 1
        else:
            stages[b] += 1
    active = contacted - other
    engaged = sum(stages[k] for k in ENGAGED_KEYS)
    dm = sum(stages[k] for k in DM_KEYS)
    return {
        "contacted": contacted,
        "emails": emails,
        "active": active,
        "other": other,
        "stages": stages,
        "engaged": engaged,
        "dm": dm,
        "engaged_pct": pct(engaged, active),
        "reply_rate": pct(engaged, active),
        "dm_rate": pct(dm, active),
    }


def contacted_rows(rows: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [r for r in rows if int(r.get("emails") or 0) > 0]


def sourced_rows(rows: Sequence[Mapping[str, Any]], w: Window) -> list[Mapping[str, Any]]:
    """Companies the bot SOURCED in the window, emailed or not — the Companies Sourced card
    and the Companies tab's "All sourced" list (request 2026-12-03, like the console's card)."""
    return [r for r in rows if w.key == "all" or in_window(r.get("sourced_on"), w)]


def summary(contacted: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    t = _tally(contacted)
    return {k: t[k] for k in ("contacted", "active", "emails", "engaged", "engaged_pct", "reply_rate", "dm", "dm_rate")}


def by_industry(contacted: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    groups: dict[str, list[Mapping[str, Any]]] = {}
    for r in contacted:
        groups.setdefault(str(r.get("industry") or "—"), []).append(r)
    extra = sorted(k for k in groups if k not in PURSUED_INDUSTRIES)
    order = list(PURSUED_INDUSTRIES) + extra

    def row(name: str, members: Sequence[Mapping[str, Any]], pursued: bool) -> dict[str, Any]:
        t = _tally(members)
        return {
            "industry": name,
            "pursued": pursued,
            "contacted": t["contacted"],
            "other": t["other"],
            "stages": t["stages"],
            "stage_pct": {k: pct(n, t["active"]) for k, n in t["stages"].items()},
        }

    rows = [row(n, groups.get(n, []), n in PURSUED_INDUSTRIES) for n in order]
    return {"rows": rows, "total": row("Total", list(contacted), True)}


def by_exec(contacted: Sequence[Mapping[str, Any]], f: Filters) -> dict[str, Any]:
    out = []
    for key, name, division in REPS:
        if (f.rep and f.rep != key) or (f.division and f.division != division):
            continue
        t = _tally([r for r in contacted if r.get("assigned_rep") == key])
        out.append({"rep": key, "salesperson": name, "division": division, **_exec_cols(t)})
    # A company whose rep is not on the roster (a 5th rep, NULL) still counts in the
    # Total — give it its own row so the Total is always the sum of the rows.
    leftover = [r for r in contacted if r.get("assigned_rep") not in REP_NAME]
    if leftover:
        t = _tally(leftover)
        out.append({"rep": "_other", "salesperson": "Unassigned / other", "division": "—", **_exec_cols(t)})
    total = _tally(contacted)
    return {"rows": out, "total": {"rep": "", "salesperson": "Total", "division": "", **_exec_cols(total)}}


def _exec_cols(t: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "contacted": t["contacted"],
        "emails": t["emails"],
        "active": t["active"],
        "engaged": t["engaged"],
        "reply_rate": t["reply_rate"],
        "dm": t["dm"],
        "dm_rate": t["dm_rate"],
    }


def company_out(r: Mapping[str, Any]) -> dict[str, Any]:
    rep = r.get("assigned_rep")
    sourced = r.get("sourced_on")
    b = r.get("bucket", OTHER)
    return {
        "id": r.get("id"),
        "company": r.get("name"),
        "domain": r.get("domain"),
        "industry": r.get("industry"),
        "revenue_usd": r.get("revenue_usd"),
        "employees": r.get("employee_band"),
        "salesperson": rep_name(rep),
        "division": rep_division(rep),
        "state": r.get("state"),
        "sourced_on": sourced.isoformat() if isinstance(sourced, date) else sourced,
        "contacts": int(r.get("contacts") or 0),
        "emails": int(r.get("emails") or 0),
        "in_pipedrive": b != OTHER,
        "stage": STAGE_LABEL.get(b, "Other"),
        "stage_order": STAGE_KEYS.index(b) if b in STAGE_KEYS else len(STAGE_KEYS),
    }


# ── Action needed ────────────────────────────────────────────────────────────
# A reply is WAITING while its REPLY_RECEIVED item is open in the console (the
# rep clicks "Mark done" after answering) AND the rep has not moved the deal on
# from On Hold. A deal at New Lead or beyond means the rep is already on it.
WAITING_BUCKETS = frozenset({"onhold", OTHER})
_LAST = datetime.max.replace(tzinfo=timezone.utc)


def action_needed(events: Sequence[Mapping[str, Any]], f: Filters) -> list[dict[str, Any]]:
    """One row per (company, reply address); oldest wait first."""
    groups: dict[tuple[Any, str], dict[str, Any]] = {}
    for e in events:
        bucket = stage_bucket(e.get("deal_id"), e.get("deal_status"), e.get("pipeline_name"), e.get("stage_name"))
        if bucket not in WAITING_BUCKETS:
            continue
        row = {**e, "assigned_rep": e.get("assigned_rep") or e.get("rep")}
        if not matches(row, f, use_pipedrive=False):
            continue
        reply_to = e.get("email") or (f"(colleague) @{e['recipient_domain']}" if e.get("recipient_domain") else "—")
        key = (e.get("company_id"), reply_to)
        received = e.get("received_at")
        g = groups.get(key)
        if g is None:
            groups[key] = {
                "division": rep_division(row["assigned_rep"]),
                "salesperson": rep_name(row["assigned_rep"]),
                "company": e.get("name") or e.get("recipient_domain") or "—",
                "industry": e.get("industry"),
                "reply_to": reply_to,
                "waiting_since": received,
                "last_reply": received,
                "replies": 1,
                "stage": STAGE_LABEL.get(bucket, "Other"),
            }
        else:
            g["replies"] += 1
            if received and (g["waiting_since"] is None or received < g["waiting_since"]):
                g["waiting_since"] = received
            if received and (g["last_reply"] is None or received > g["last_reply"]):
                g["last_reply"] = received
    # received_at is tz-aware; a naive datetime.max would raise TypeError on a missing one.
    rows = sorted(groups.values(), key=lambda g: g["waiting_since"] or _LAST)
    for g in rows:
        for k in ("waiting_since", "last_reply"):
            v = g[k]
            g[k] = v.isoformat() if isinstance(v, datetime) else v
    return rows
