"""Collections Settlement Forecast — P&L Sandbox lines on their pay dates.

Request 2026-12-07 (Finance PDF "Cashflow Nov 30"): Other Incomes and the
recurring cash-out the AP module only sees on the payment day (payroll, loans,
distributions, the SEEK loan, the bank analysis charge, Allie & Ollie) are
projected from the P&L Sandbox **Sdb** value of each month and placed on the
day Finance pays/receives them. Pure functions; the values come from
UNLK-Financial ``GET /pnl-sandbox/cash-lines`` (``cash_forecast_unlk``).

Rules (each one a Finance decision, docs/SPEC-COLLECTIONS-SETTLEMENT-FORECAST.md §8):

* Sdb = the Sandbox's own resolved value (override, else actual) — never
  re-derived here (UNLK-Financial is right when the two disagree).
* ``gl:`` (expense) lines are the account EXCLUDING its ALLIEOTX vendor rows:
  those are A&O reimbursements, already deducted from the A&O net payment
  (user decision 2026-12-07 — "Account excl. ALLIEOTX").
* A month that is CLOSED uses its Sdb. The month in progress and future months
  use their Sdb only when Finance saved an override for it; otherwise the
  latest closed/entered month is CARRIED forward (user decision 2026-12-07), so
  January payroll is never a fabricated $0. Quarterly lines carry the previous
  quarter; the annual Aguinaldo carries last December.
* A date on a Saturday/Sunday is paid the Friday before (``cash_forecast.pay_date``,
  the report's existing rule = Finance's "previous business day"). There is no
  holiday calendar.
* Unknown (UNLK unreachable, a year not loaded) is ``None`` — never $0 (§93).
"""
from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Iterable, Optional

from app.clock import CST
from app.services.cash_forecast import FinanceWeek, pay_date

ALLIEOTX = "ALLIEOTX"
AO_GROSS_KEY = "gp:dfw_gross"
AO_NET_KEY = "gp:dfw_net"
#: The A&O net payment is paid on this day of the month AFTER its production month.
AO_PAY_DAY = 15
#: The PREVIOUS month counts as closed (its Sdb = the ledger) only after this
#: day of the current month: in the first days of a month its GL is still
#: posting, and a half-posted payroll carried forward would read as real
#: (review 2026-12-07). Before it, the month before that is carried.
CLOSE_DAY = 10

#: Rules: ``day`` (fixed day; 31 = month end), ``biweekly`` (half on the 15th,
#: half on the last day), ``quarterly`` (quarter sum on ``day`` of the
#: quarter-end month), ``annual_dec`` (December only, on ``day``), ``entered``
#: (the week the Sandbox entry was saved).
MONTH_END = 31


@dataclass(frozen=True)
class Item:
    column: str
    concept: str
    key: str
    rule: str
    day: int = 0


CASH_IN_COLUMNS = ("ramp_rewards", "cd_interest", "aircraft", "sweep")
CASH_OUT_COLUMNS = (
    "payroll", "loans", "shareholder_distribution", "seek_loan", "analysis_charge", "allie_ollie",
)

#: The PDF tables, one row each. Keys are UNLK Sandbox row keys (no dash).
ITEMS: tuple[Item, ...] = (
    Item("ramp_rewards", "Ramp Rewards (7000-04 RAMP REW)", "other_rev:700004::RAMP REW", "day", 1),
    Item("cd_interest", "CD Interest Income – Seek (7000-16)", "other_rev:700016", "quarterly", 15),
    Item("aircraft", "Aircraft Income (7000-18)", "other_rev:700018", "entered"),
    Item("sweep", "Sweep Account (7000-24)", "other_rev:700024", "day", MONTH_END),
    Item("payroll", "Payroll US Employee Wages (6100-01)", "gl:610001", "biweekly"),
    Item("payroll", "Payroll US Emp. Tax (6100-02)", "gl:610002", "biweekly"),
    Item("payroll", "Payroll US Fee (6100-04)", "gl:610004", "biweekly"),
    Item("payroll", "Payroll IMSS / HONO (6100-10)", "gl:610010", "biweekly"),
    Item("payroll", "Payroll IMSS-HS / HONO-HS fee (6100-15)", "gl:610015", "biweekly"),
    Item("payroll", "Emp. US Medical Benefits (6100-03)", "gl:610003", "day", MONTH_END),
    Item("payroll", "Payroll US Officer (6100-05)", "gl:610005", "day", MONTH_END),
    Item("payroll", "Bonus CORP / DFW (6100-11)", "gl:610011", "day", MONTH_END),
    Item("payroll", "Finiquitos CORP / DFW (6100-12)", "gl:610012", "day", MONTH_END),
    Item("payroll", "HS MX Emp. Health Ins (6100-14)", "gl:610014", "day", MONTH_END),
    Item("payroll", "Aguinaldo IMSS / HONO (6100-13)", "gl:610013", "annual_dec", 15),
    Item("loans", "BMWGROUP, RR Cillian (2100-23)", "ltl:210023", "day", 18),
    Item("loans", "BALBOACA, Agreement 513976 McLeod (2100-24)", "ltl:210024", "day", 26),
    Item("loans", "LEARJENA, Learjet loan (2100-31)", "ltl:210031", "day", 5),
    Item("loans", "LAMBOPAY, Lamborghini Urus loan (2100-44)", "ltl:210044", "day", 25),
    Item("loans", "LEAFBACT, Barracuda (2100-45)", "ltl:210045", "day", 21),
    Item("loans", "TXPBRAM1, TxPB 2024 RAM 1500 (2100-47)", "ltl:210047", "day", 5),
    # Finance 2026-12-21 ("also feed the cashflow in Space"); paid by bank on the 10th.
    Item("loans", "CANONFIL, Canon Financial – Lenovo Server SR650 V4 (2100-48)", "ltl:210048", "day", 10),
    Item("shareholder_distribution", "HELOC credit / Shareholder distribution (3000-03)",
         "equity:300003", "day", 1),
    Item("seek_loan", "Transfer to SEEK – equipment rent loan (1800-04)", "ic:180004", "day", MONTH_END),
    Item("analysis_charge", "Analysis service charge (6110-05 PROSPETX)", "gl:611005", "day", 10),
)


@dataclass(frozen=True)
class SandboxYear:
    """One year of ``/pnl-sandbox/cash-lines`` (TMS)."""
    year: int
    accounts: dict[str, dict[int, float]]
    overridden: dict[str, frozenset[int]] = field(default_factory=dict)
    vendors: dict[str, dict[int, float]] = field(default_factory=dict)
    vendor_overridden: dict[str, frozenset[int]] = field(default_factory=dict)
    entered_at: dict[str, dict[int, datetime]] = field(default_factory=dict)


def _months(raw: Optional[dict]) -> dict[int, float]:
    return {int(m): float(v) for m, v in (raw or {}).items() if v is not None}


def _stamp(v: str) -> datetime:
    dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def parse_cash_lines(payload: dict) -> SandboxYear:
    """Validate + convert the UNLK reply. Raises ``ValueError`` on a bad shape."""
    if not isinstance(payload, dict) or "year" not in payload or "accounts" not in payload:
        raise ValueError("cash-lines reply has no year/accounts")
    return SandboxYear(
        year=int(payload["year"]),
        accounts={k: _months(v) for k, v in payload["accounts"].items()},
        overridden={k: frozenset(int(m) for m in v) for k, v in (payload.get("overridden") or {}).items()},
        vendors={k: _months(v) for k, v in (payload.get("vendors") or {}).items()},
        vendor_overridden={k: frozenset(int(m) for m in v)
                           for k, v in (payload.get("vendor_overridden") or {}).items()},
        entered_at={k: {int(m): _stamp(s) for m, s in v.items() if s}
                    for k, v in (payload.get("entered_at") or {}).items()},
    )


Sandbox = dict[int, SandboxYear]


def _shift(y: int, m: int, delta: int) -> tuple[int, int]:
    idx = y * 12 + (m - 1) + delta
    return idx // 12, idx % 12 + 1


def _on(y: int, m: int, day: int) -> date:
    return date(y, m, min(day, calendar.monthrange(y, m)[1]))


class _Resolver:
    """Month values with the closed / override / carry-forward rule."""

    def __init__(self, sandbox: Sandbox, today: date):
        self.sb = sandbox
        self.cur = (today.year, today.month)
        prev = _shift(today.year, today.month, -1)
        #: Months strictly before this one are closed (ledger complete).
        self.closed_before = self.cur if today.day > CLOSE_DAY else prev

    # -- raw Sdb ---------------------------------------------------------
    def _raw(self, key: str, y: int, m: int) -> Optional[float]:
        yr = self.sb.get(y)
        if yr is None:
            return None
        if "::" in key:
            return yr.vendors.get(key, {}).get(m, 0.0)
        value = yr.accounts.get(key, {}).get(m, 0.0)
        if key.startswith("gl:"):  # account EXCLUDING its A&O reimbursement rows
            value -= yr.vendors.get(f"{key}::{ALLIEOTX}", {}).get(m, 0.0)
        return value

    def _overridden(self, key: str, y: int, m: int) -> bool:
        yr = self.sb.get(y)
        if yr is None:
            return False
        table = yr.vendor_overridden if "::" in key else yr.overridden
        return m in table.get(key, frozenset())

    def _firm(self, keys: Iterable[str], y: int, m: int, calendar_close: bool = False) -> bool:
        """Closed (ledger complete) or entered by Finance. ``calendar_close``:
        any ended month counts (A&O — the production month is what is paid)."""
        limit = self.cur if calendar_close else self.closed_before
        return (y, m) < limit or any(self._overridden(k, y, m) for k in keys)

    def monthly(self, key: str, y: int, m: int, step: int = 1, limit: int = 24
                ) -> tuple[Optional[float], bool]:
        """(value, carried). Walks back ``step`` months until a firm month."""
        carried = False
        for _ in range(limit):
            if y not in self.sb:
                return None, carried
            if self._firm((key,), y, m):
                return self._raw(key, y, m), carried
            carried = True
            y, m = _shift(y, m, -step)
        return None, carried

    def quarter(self, key: str, y: int, qm: int) -> tuple[Optional[float], bool]:
        """Quarter sum ending in month ``qm``; an unentered future quarter carries the last one."""
        carried = False
        for _ in range(8):
            months = [_shift(y, qm, -i) for i in range(3)]
            if any(yy not in self.sb for yy, _ in months):
                return None, carried
            if self._firm((key,), y, qm) or any(self._overridden(key, yy, mm) for yy, mm in months):
                return sum(self._raw(key, yy, mm) or 0.0 for yy, mm in months), carried
            carried = True
            y, qm = _shift(y, qm, -3)
        return None, carried

    def allie_ollie(self, y: int, m: int) -> tuple[Optional[float], bool]:
        """A&O net payment for production month (y, m): the Sandbox's A&O share of
        the TEAM-DFW margin (``gp:dfw_gross − gp:dfw_net`` = 75 % when the 10 %
        floor does not bind) minus every ALLIEOTX deduction row (they are
        negative credits in the GL, so the deduction is their negated sum)."""
        carried = False
        for _ in range(24):
            yr = self.sb.get(y)
            if yr is None:
                return None, carried
            ded_keys = [k for k in yr.vendors if k.startswith("gl:") and k.endswith(f"::{ALLIEOTX}")]
            if self._firm([AO_GROSS_KEY, *ded_keys], y, m, calendar_close=True):
                share = (yr.accounts.get(AO_GROSS_KEY, {}).get(m, 0.0)
                         - yr.accounts.get(AO_NET_KEY, {}).get(m, 0.0))
                deductions = -sum(yr.vendors[k].get(m, 0.0) for k in ded_keys)
                return share - deductions, carried
            carried = True
            y, m = _shift(y, m, -1)
        return None, carried


@dataclass(frozen=True)
class Event:
    column: str
    concept: str
    when: date
    amount: Optional[float]
    carried: bool
    basis: str  # the Sandbox month (or quarter) the amount comes from


def _month_span(weeks: list[FinanceWeek]) -> list[tuple[int, int]]:
    first = _shift(weeks[0].start.year, weeks[0].start.month, -1)
    # One month past the horizon: a Sat/Sun 1st right after it pays the Friday inside it.
    last = _shift(weeks[-1].end.year, weeks[-1].end.month, 1)
    out, cur = [], first
    while cur <= last:
        out.append(cur)
        cur = _shift(*cur, 1)
    return out


def _events_for(item: Item, res: _Resolver, y: int, m: int) -> list[Event]:
    basis = f"{y}-{m:02d}"
    if item.rule == "day":
        v, c = res.monthly(item.key, y, m)
        return [Event(item.column, item.concept, _on(y, m, item.day), v, c, basis)]
    if item.rule == "biweekly":
        v, c = res.monthly(item.key, y, m)
        half = None if v is None else v / 2
        return [Event(item.column, item.concept, _on(y, m, d), half, c, basis) for d in (15, MONTH_END)]
    if item.rule == "quarterly" and m % 3 == 0:
        v, c = res.quarter(item.key, y, m)
        return [Event(item.column, item.concept, _on(y, m, item.day), v, c, f"{y}-Q{m // 3}")]
    if item.rule == "annual_dec" and m == 12:
        v, c = res.monthly(item.key, y, m, step=12, limit=3)
        return [Event(item.column, item.concept, _on(y, m, item.day), v, c, basis)]
    return []


def _entered_events(item: Item, res: _Resolver) -> list[Event]:
    """``entered`` lines: every saved month of every loaded year — an entry saved
    this week for an OLD month is cash this week. A re-save moves it to the
    re-save week (the Sandbox keeps only the latest edit time per month)."""
    out = []
    for y, yr in sorted(res.sb.items()):
        for m, stamp in sorted(yr.entered_at.get(item.key, {}).items()):
            out.append(Event(item.column, item.concept, stamp.astimezone(CST).date(),
                             res._raw(item.key, y, m), False, f"{y}-{m:02d}"))
    return out


def build_events(sandbox: Sandbox, today: date, weeks: list[FinanceWeek]) -> list[Event]:
    """Every scheduled Sandbox amount whose pay date can land in ``weeks``."""
    res = _Resolver(sandbox, today)
    events: list[Event] = []
    for item in ITEMS:
        if item.rule == "entered":
            events.extend(_entered_events(item, res))
    for y, m in _month_span(weeks):
        for item in ITEMS:
            events.extend(_events_for(item, res, y, m))
        prod_y, prod_m = _shift(y, m, -1)
        v, c = res.allie_ollie(prod_y, prod_m)
        events.append(Event("allie_ollie", f"Allie & Ollie net payment ({prod_y}-{prod_m:02d})",
                            _on(y, m, AO_PAY_DAY), v, c, f"{prod_y}-{prod_m:02d}"))
    return [e for e in events if e.amount is None or abs(e.amount) >= 0.005]


def place(events: list[Event], weeks: list[FinanceWeek], loaded: bool) -> list[dict]:
    """Per week: ``{column: {"amount", "carried", "items"}}``.

    ``loaded`` False (UNLK unreachable) ⇒ every column unknown (``None``).
    """
    columns = CASH_IN_COLUMNS + CASH_OUT_COLUMNS
    out = []
    for wk in weeks:
        cells: dict[str, dict] = {}
        for col in columns:
            hits = [e for e in events if e.column == col
                    and wk.start <= (pay_date(e.when) or e.when) <= wk.end]
            unknown = not loaded or any(e.amount is None for e in hits)
            cells[col] = {
                "amount": None if unknown else round(sum(e.amount for e in hits), 2),  # type: ignore[misc]
                "carried": any(e.carried for e in hits),
                "items": [
                    {"concept": e.concept, "date": (pay_date(e.when) or e.when).isoformat(),
                     "amount": None if e.amount is None else round(e.amount, 2),
                     "carried": e.carried, "basis": e.basis}
                    for e in hits
                ],
            }
        out.append(cells)
    return out


def years_needed(weeks: list[FinanceWeek]) -> list[int]:
    """Sandbox years to load: every month touched (+ the month before, for A&O),
    plus the previous year when a December is in range (the Aguinaldo carry)."""
    span = _month_span(weeks)
    years = {y for y, _ in span}
    if any(m == 12 for _, m in span) or any(m <= 2 for _, m in span):
        years.add(min(years) - 1)
    return sorted(years)
