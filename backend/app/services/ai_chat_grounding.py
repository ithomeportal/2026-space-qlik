"""AI chat grounding — which numbers in an answer are backed by data (2026-12-16).

Why: on 2026-12-03 the CEO asked to "list each plant" and the model answered with an
invented table, no report read that turn. The prompt already forbade it; a prompt is not
a check. Everything here is pure text / number work, no I/O:

- ``has_new_figures``     the GATE: figures that are not verbatim repeats of the history
                          or the user's own words need a data tool read in this turn;
- ``unsupported_figures`` the CHECK: every figure against this turn's full tool results;
- ``attribute``           which reports the answer's figures came from (card footer);
- ``mark_cut``            an answer stopped by the token limit never ends mid-number.

A "figure" is money, a percentage or a business count. Dates, years, list numbers, ranks
and ids (TEAM3, §96, order numbers) are not. Values compare unsigned: "lost $6,061" is the
report's -6061.25.
"""

from __future__ import annotations

import math
import re
from bisect import bisect_left
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

# At or above this a bare number ("we owe 1200") identifies an amount; below it, it could
# be anything ("over 2 days") and must not license "2 loads".
_DISTINCT_BARE = 100
# Counts below this match something in almost any report: useless to tell reports apart.
_DISTINCT_COUNT = 10
_MAX_RANK = 50
_MIN_ID_DIGITS = 6

_MONTH = (r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec|ene|abr|ago|dic|"
          r"january|february|march|april|june|july|august|september|october|november|december|"
          r"enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre)")
_NOT_FIGURES = re.compile(
    r"https?://\S+"
    r"|\d{4}-\d{2}-\d{2}(?:[T ]\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:[+-]\d{2}:?\d{2}|Z)?)?"
    r"|\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b"
    r"|\b\d{1,2}-\d{1,2}-\d{4}\b"
    r"|\b\d{1,2}:\d{2}(?::\d{2})?\b"
    rf"|\b{_MONTH}\b\.?\s+\d{{1,2}}(?!\d|,\d{{3}})(?:st|nd|rd|th)?(?:\s*[–—-]\s*(?:{_MONTH}\.?\s+)?\d{{1,2}}(?!\d))?(?:,?\s+(?:19|20)\d{{2}}\b)?"
    rf"|\b\d{{1,2}}\s+(?:de\s+)?{_MONTH}\b(?:\s+(?:de\s+|del\s+)?(?:19|20)\d{{2}})?"
    r"|^[ \t>*_-]*\d{1,2}[.)][*_]*[ \t]"                 # list numbers
    r"|[§#]\s*\d+"
    r"|[A-Za-z_][\w-]*\d[\w-]*"                          # TEAM3, budget-followup-2026
    r"|(?<![\d,.$])(?:19|20)\d{2}(?![\d%]|,\d|\.\d)",    # years
    re.IGNORECASE | re.MULTILINE,
)
_NUMBER = re.compile(
    r"(?<![\w.,])(?P<cur>US\$|MX\$|\$|USD\s|MXN\s)?\s?"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?P<scale>\s?(?:million|millones|thousand|billion)\b|[KkMB]\b|MM\b)?"
    r"(?P<pct>\s?(?:%|percent\b|por\s?ciento\b))?"
    r"(?P<tail>\s(?:USD|MXN|dollars|dólares|dolares|pesos)\b)?"
)
_SCALES = {"k": 1_000, "thousand": 1_000, "m": 1_000_000, "mm": 1_000_000, "million": 1_000_000,
           "millones": 1_000_000, "b": 1_000_000_000, "billion": 1_000_000_000}
_NOUN = (r"(?:loads?|shipments?|orders?|customers?|plants?|carriers?|lanes?|invoices?|bookings?|"
         r"tenders?|trucks?|bookers?|accounts?|deals?|tickets?|units?|"
         r"cargas?|embarques?|env[ií]os?|viajes?|[oó]rdenes|clientes?|plantas?|facturas?|"
         r"transportistas?|rutas?|camiones)")
_NOUN_AFTER = re.compile(rf"^[*_]*\s+(?:(?!days?\b|d[ií]as?\b)[A-Za-zÀ-ÿ-]+\s+){{0,2}}{_NOUN}\b", re.IGNORECASE)
_NOUN_BEFORE = re.compile(rf"\b{_NOUN}[*_]*\s*(?:[:=]|\bis\b|\bare\b|\bwas\b|\bwere\b)\s*[*_]*$", re.IGNORECASE)


@dataclass(frozen=True)
class Figure:
    kind: str       # money | pct | count
    value: Decimal  # unsigned, scaled ("$1.53M" -> 1530000)
    unit: Decimal   # the last digit shown ("$1.53M" -> 10000)
    raw: str


def _is_rank_cell(line_before: str, value: Decimal) -> bool:
    """The first cell of a table row holding a small integer is a rank, not a count."""
    return not line_before.strip(" |*_") and value <= _MAX_RANK and value == value.to_integral_value()


def _count_context(text: str, start: int, end: int, digits: str, value: Decimal) -> bool:
    if "," in digits:
        return True
    if len(digits) >= _MIN_ID_DIGITS and "." not in digits:
        return False  # an order / invoice number
    before = text[text.rfind("\n", 0, start) + 1:start]
    stop = text.find("\n", end)
    after = text[end:stop if stop != -1 else len(text)]
    if _NOUN_AFTER.match(after) or _NOUN_BEFORE.search(before):
        return True
    left, right = before.rstrip(" *_"), after.lstrip(" *_")
    in_cell = (left.endswith("|") and (not right or right.startswith("|"))) or (
        not left and right.startswith("|"))
    return in_cell and not _is_rank_cell(before, value)


def _numbers(text: str) -> tuple[list[Figure], list[Decimal]]:
    """(business figures, every other bare number) of ``text``."""
    masked = _NOT_FIGURES.sub(lambda m: " " * len(m.group(0)), text or "")
    figures: list[Figure] = []
    bare: list[Decimal] = []
    for m in _NUMBER.finditer(masked):
        digits = m.group("num")
        scale = Decimal(_SCALES.get((m.group("scale") or "").strip().lower(), 1))
        value = Decimal(digits.replace(",", "")) * scale
        decimals = len(digits.partition(".")[2])
        unit = scale.scaleb(-decimals)
        raw = m.group(0).strip()
        if m.group("pct"):
            if value != 100:  # "at 100%" is wording, not a measurement
                figures.append(Figure("pct", value, unit, raw))
        elif m.group("cur") or m.group("tail"):
            figures.append(Figure("money", value, unit, raw))
        elif scale != 1 or _count_context(masked, m.start("num"), m.end(), digits, value):
            figures.append(Figure("count", value, unit, raw))
        else:
            bare.append(value)
    return figures, bare


def extract_figures(text: str) -> list[Figure]:
    """The money, percentages and business counts stated in ``text``, in order."""
    return _numbers(text)[0]


# Wording requests that can only be about the last answer ...
_REWORD = re.compile(
    r"\b(short(?:er|en)|rephrase|reword|rewrite|translate|in (?:english|spanish|one line)|m[aá]s corto|"
    r"traduce|draft|redacta|en (?:ingl[eé]s|espa[nñ]ol))\b", re.IGNORECASE)
# ... and those that are only when they point back to it ("summarize that", not "summarize PCA").
_REWORD_IF_BACK = re.compile(
    r"\b(summari[sz]e|e-?mail|bullets?|format|resume|resumen|correo)\b", re.IGNORECASE)
_POINTS_BACK = re.compile(
    r"\b(it|this|that|these|those|above|last answer|esto|eso|estos|esos|lo anterior)\b", re.IGNORECASE)
# A period makes it a new question: "summarize September" once relabelled October's figures.
_PERIOD = re.compile(
    rf"\b(?:{_MONTH}|today|yesterday|week|month|quarter|year|[mqyw]td|q[1-4]|hoy|ayer|semana|mes|trimestre|a[nñ]o|"
    r"(?:19|20)\d{2})\b", re.IGNORECASE)


def is_rewording(message: str) -> bool:
    """The user wants the last answer said differently, so its figures may be repeated."""
    text = message or ""
    if _PERIOD.search(text):
        return False
    return bool(_REWORD.search(text) or (_REWORD_IF_BACK.search(text) and _POINTS_BACK.search(text)))


def has_new_figures(answer: str, known_texts: Iterable[str], lookups: Iterable[Any] = ()) -> bool:
    """True when ``answer`` states a figure that is not a verbatim repeat of ``known_texts``
    (the conversation history and the user's own message). Rounding is NOT a repeat.
    ``lookups`` (name searches, report lists) may back a COUNT ("2 customers match"), never
    an amount or a percentage."""
    figures = extract_figures(answer)
    if not figures:
        return False
    typed: set[tuple[str, Decimal]] = set()
    distinct: set[Decimal] = set()
    for text in known_texts:
        known, bare = _numbers(text)
        typed |= {(f.kind, f.value) for f in known}
        distinct |= {v for v in [*bare, *(f.value for f in known)] if v >= _DISTINCT_BARE}
    new = [f for f in figures if (f.kind, f.value) not in typed and f.value not in distinct]
    reference = _reference(lookups) if new else []
    return any(f.kind != "count" or not _supported(f, reference) or not reference for f in new)


# ---------------------------------------------------------------- tool results


def _walk(node: Any, out: list[float]) -> None:
    if isinstance(node, bool) or node is None:
        return
    if isinstance(node, int | float | Decimal):
        out.append(abs(float(node)))
    elif isinstance(node, str):
        if not any(c.isdigit() for c in node):
            return
        try:
            number = Decimal(node.strip())
        except InvalidOperation:
            figures, bare = _numbers(node)
            out.extend(float(v) for v in [*(f.value for f in figures), *bare])
        else:
            if number.is_finite():
                out.append(abs(float(number)))
    elif isinstance(node, dict):
        for value in node.values():
            _walk(value, out)
    elif isinstance(node, list | tuple):
        out.append(float(len(node)))  # "18 plants" is a list's length
        for value in node:
            _walk(value, out)


def _reference(payloads: Iterable[Any], texts: Iterable[str] = ()) -> list[float]:
    numbers: list[float] = []
    for payload in payloads:
        _walk(payload, numbers)
    for text in texts:
        figures, bare = _numbers(text)
        numbers.extend(float(v) for v in [*(f.value for f in figures), *bare])
    return sorted(n for n in numbers if math.isfinite(n))


def _in_reference(value: float, unit: float, exact: bool, reference: list[float]) -> bool:
    """A reference number that rounds (or truncates) to the figure as shown."""
    slack = 1e-9 * max(1.0, abs(value))
    low = value - slack if exact else value - unit / 2 - slack
    high = value + slack if exact else value + unit - slack
    i = bisect_left(reference, low)
    return i < len(reference) and reference[i] <= high


def _supported(figure: Figure, reference: list[float]) -> bool:
    if figure.value == 0:
        return True  # an empty result states no zero
    value, unit = float(figure.value), float(figure.unit)
    exact = figure.kind == "count" and figure.unit == 1
    if _in_reference(value, unit, exact, reference):
        return True
    # Some reports carry 0.1528 for 15.28 %.
    return figure.kind == "pct" and _in_reference(value / 100, unit / 100, False, reference)


def unsupported_figures(answer: str, payloads: Iterable[Any], texts: Iterable[str]) -> list[str]:
    """Figures of ``answer`` found in no tool result, history turn or user text (as written)."""
    figures = extract_figures(answer)
    if not figures:
        return []
    reference = _reference(payloads, texts)
    return list(dict.fromkeys(f.raw for f in figures if not _supported(f, reference)))


def attribute(answer: str, records: Iterable[tuple[frozenset[str], Any]]) -> list[str]:
    """Report keys whose results support the answer's figures: the fewest reads that cover
    them, best first. [] when nothing distinctive matches (the caller then lists them all)."""
    figures = {(f.kind, f.value): f for f in extract_figures(answer)
               if f.value and (f.kind != "count" or f.value >= _DISTINCT_COUNT)}
    support: dict[frozenset[str], set] = {}
    for keys, payload in records:
        reference = _reference([payload])
        found = {k for k, f in figures.items() if _supported(f, reference)}
        support[keys] = support.get(keys, set()) | found
    chosen: list[str] = []
    missing = set(figures)
    while support:
        best = max(support, key=lambda k: len(support[k] & missing))
        gain = support.pop(best) & missing
        if not gain:
            break
        missing -= gain
        chosen.extend(k for k in sorted(best) if k not in chosen)
    return chosen


# ---------------------------------------------------------------- token limit


CUT_NOTE = "_(This answer was cut at the length limit. Ask for fewer rows or one part at a time.)_"


def mark_cut(text: str) -> str:
    """Drop the unfinished last line (or word): a cut "$73,4" reads as a real amount."""
    head, newline, _partial = text.rstrip().rpartition("\n")
    kept = head if newline and head.strip() else text.rstrip().rpartition(" ")[0]
    return f"{kept.rstrip()}\n\n{CUT_NOTE}".strip()
