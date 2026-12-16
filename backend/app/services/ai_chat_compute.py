"""AI chat `compute` — arithmetic done by CODE over a report section's full rows.

Why (CEO, 2026-12-01): "it isn't a system that generates information, it only reads
existing reports?" The assistant refused to add up 28 PCA plants because the prompt
forbids it to do arithmetic — rightly: a language model adding numbers in its head
is how invented figures happen. This tool keeps that rule and removes the refusal:
the model only DESCRIBES the calculation (which rows, which filter, which column,
which operation); Python does it exactly, with Decimal, over the section's FULL
JSON (not the 6000-char preview the model sees).

Honesty rules, all enforced here, never left to the prompt:
- every result carries how many rows it used, how many it skipped (non-numeric /
  missing) and the filter it applied;
- a list whose length equals a typical page / LIMIT size (or the `limit` param the
  model passed) is flagged ``possibly_capped`` — the report may have cut it, so a
  total over it may be partial;
- no expression language: a closed set of operations and filter operators.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

MAX_METRICS = 6
MAX_FILTERS = 4
MAX_IN_VALUES = 30
MAX_GROUPS_RETURNED = 25
# The tool result (report, params, freshness + this) is cut at 6000 chars; the computation
# keeps itself under this budget by dropping trailing groups and SAYING so (augie review).
COMPUTE_RESULT_BUDGET = 4200
MAX_PATH_DEPTH = 4
# Row counts that are almost always a LIMIT / page size, not a natural population.
CAP_SIZES = frozenset({3, 5, 10, 15, 20, 25, 30, 40, 50, 75, 100, 150, 200, 250, 300, 500, 1000,
                       2000, 5000})
# A row carrying one of these is part of a ranking (a top-N list), never a full population.
RANK_KEYS = frozenset({"rank", "position", "rn", "row_number"})
# A row that IS a total already (summing it again double-counts).
TOTAL_FLAG_KEYS = frozenset({"is_total", "isTotal", "total_row", "is_totals"})
TOTAL_LABELS = frozenset({"TOTAL", "TOTALS", "GRAND TOTAL", "TOTAL COMPANY", "ALL"})
# Only these columns can carry a total label. Entity names (customer, carrier, vendor) never do:
# a real customer named "TOTAL" or "ALL" must be summed (AP review 2026-12-01).
TOTAL_LABEL_KEYS = frozenset({"label", "group", "team", "division", "category", "row", "segment",
                              "scope", "level", "type"})
_AVG_PLACES = Decimal("0.0001")
_RATIO_PLACES = Decimal("0.000001")
_PERCENT_PLACES = Decimal("0.01")
METRIC_OPS = ("sum", "count", "avg", "min", "max", "ratio")
FILTER_OPS = ("eq", "ne", "in", "starts_with", "contains", "gt", "gte", "lt", "lte")

COMPUTE_TOOL_DEFINITION: dict[str, Any] = {
    "name": "compute",
    "description": (
        "Exact arithmetic over ONE report section's rows, done by the portal in code — use it "
        "whenever the answer needs a total, count, average, min/max, ratio or a per-group figure the "
        "report does not state itself (e.g. summing several customers, counting rows that match "
        "a filter). It reads the section with the same access rules as get_report_section, over "
        "its FULL rows (not the truncated preview). Give the list with `rows` (a dotted path such "
        "as data.rows; omit it when the section has a single list). Call it directly — there is no need "
        "to read the section with get_report_section first. Never do arithmetic yourself."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "report_key": {"type": "string"},
            "section": {"type": "string"},
            "params": {
                "type": "object",
                "description": "Same filters as get_report_section.",
                "additionalProperties": {
                    "type": ["string", "integer", "number", "boolean", "array"],
                    "items": {"type": "string"},
                },
            },
            "rows": {"type": "string", "description": "Dotted path to the list of row objects."},
            "where": {
                "type": "array",
                "maxItems": MAX_FILTERS,
                "description": "Row filters, all must match (case-insensitive for text). in = any of a list.",
                "items": {
                    "type": "object",
                    "properties": {
                        "column": {"type": "string"},
                        "op": {"type": "string", "enum": list(FILTER_OPS)},
                        "value": {"type": ["string", "number", "array"],
                                  "items": {"type": ["string", "number"]}},
                    },
                    "required": ["column", "op", "value"],
                    "additionalProperties": False,
                },
            },
            "group_by": {"type": "string", "description": "Optional column to group by."},
            "metrics": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_METRICS,
                "items": {
                    "type": "object",
                    "properties": {
                        "op": {"type": "string", "enum": list(METRIC_OPS)},
                        "column": {"type": "string", "description": "Not needed for count."},
                        "denominator": {
                            "type": "string",
                            "description": "ratio only: sum(column) / sum(denominator), e.g. margin % = "
                                           "profit / revenue.",
                        },
                    },
                    "required": ["op"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["report_key", "section", "metrics"],
        "additionalProperties": False,
    },
}


class ComputeInputError(ValueError):
    """The calculation request is malformed or does not fit the section's data."""


@dataclass(frozen=True)
class Metric:
    op: str
    column: str | None
    denominator: str | None = None

    @property
    def name(self) -> str:
        if self.denominator:
            return f"{self.op}_{self.column}_per_{self.denominator}"
        return f"{self.op}_{self.column}" if self.column else self.op


@dataclass(frozen=True)
class Filter:
    column: str
    op: str
    value: Any


def _name(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 80:
        raise ComputeInputError(f"{what} must be a column name")
    return value.strip()


def parse_metrics(raw: Any) -> list[Metric]:
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_METRICS:
        raise ComputeInputError(f"metrics must be a list of 1-{MAX_METRICS} items")
    metrics = []
    for item in raw:
        if not isinstance(item, dict) or item.get("op") not in METRIC_OPS:
            raise ComputeInputError(f"each metric needs op in {', '.join(METRIC_OPS)}")
        column = item.get("column")
        if item["op"] == "count":
            metrics.append(Metric("count", None if column in (None, "") else _name(column, "column")))
        elif item["op"] == "ratio":
            metrics.append(Metric("ratio", _name(column, "ratio column"),
                                  _name(item.get("denominator"), "ratio denominator")))
        else:
            metrics.append(Metric(item["op"], _name(column, f"{item['op']} column")))
    return metrics


def _check_value(value: Any) -> None:
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        raise ComputeInputError("filter value must be a string or a number (a list only with op in)")
    if isinstance(value, str) and len(value) > 100:
        raise ComputeInputError("filter value is too long")


def parse_filters(raw: Any) -> list[Filter]:
    if raw in (None, []):
        return []
    if not isinstance(raw, list) or len(raw) > MAX_FILTERS:
        raise ComputeInputError(f"where must be a list of at most {MAX_FILTERS} filters")
    filters = []
    for item in raw:
        if not isinstance(item, dict) or item.get("op") not in FILTER_OPS:
            raise ComputeInputError(f"each filter needs op in {', '.join(FILTER_OPS)}")
        value = item.get("value")
        if item["op"] == "in":
            if not isinstance(value, list) or not 1 <= len(value) <= MAX_IN_VALUES:
                raise ComputeInputError(f"in needs a list of 1-{MAX_IN_VALUES} values")
            for one in value:
                _check_value(one)
        else:
            _check_value(value)
        if item["op"] in ("gt", "gte", "lt", "lte") and to_decimal(value) is None:
            raise ComputeInputError(f"{item['op']} needs a number (dates are not compared) — use eq / starts_with")
        filters.append(Filter(_name(item.get("column"), "filter column"), item["op"], value))
    return filters


def to_decimal(value: Any) -> Decimal | None:
    """A JSON number or numeric string ("1,234.50", "$12", "15.3%") as Decimal; else None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        try:
            result = Decimal(str(value))
        except InvalidOperation:
            return None
        return result if result.is_finite() else None
    if isinstance(value, str):
        text = value.strip().replace(",", "").replace("$", "").rstrip("%").strip()
        if not text:
            return None
        try:
            result = Decimal(text)
        except InvalidOperation:
            return None
        return result if result.is_finite() else None
    return None


def _list_paths(node: Any, prefix: str = "", depth: int = 0) -> list[str]:
    """Dotted paths of every list of objects inside ``node`` (bounded depth)."""
    if depth > MAX_PATH_DEPTH:
        return []
    found: list[str] = []
    if isinstance(node, list) and node and all(isinstance(x, dict) for x in node):
        found.append(prefix)
    elif isinstance(node, dict):
        for key, value in node.items():
            found.extend(_list_paths(value, f"{prefix}.{key}" if prefix else str(key), depth + 1))
    return found


def locate_rows(result: Any, path: Any) -> tuple[str, list[dict]]:
    """The row list at ``path`` (or the only one, when path is omitted)."""
    if path in (None, ""):
        candidates = _list_paths(result)
        if len(candidates) != 1:
            listed = ", ".join(candidates[:12]) or "none"
            raise ComputeInputError(f"say which list with `rows` — lists of rows here: {listed}")
        path = candidates[0]
    if not isinstance(path, str) or len(path) > 120:
        raise ComputeInputError("rows must be a dotted path")
    node: Any = result
    for part in path.split("."):
        if isinstance(node, dict) and part in node:
            node = node[part]
        else:
            listed = ", ".join(_list_paths(result)[:12]) or "none"
            raise ComputeInputError(f"no list at '{path}' — lists of rows here: {listed}")
    if not isinstance(node, list):
        raise ComputeInputError(f"'{path}' is not a list")
    return path, [r for r in node if isinstance(r, dict)]


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip().upper()


def _equal(cell: Any, value: Any) -> bool:
    left, right = to_decimal(cell), to_decimal(value)
    if left is not None and right is not None:
        return left == right
    return _text(cell) == _text(value)


def _matches(row: dict, flt: Filter) -> bool:
    if flt.column not in row:
        return False
    cell = row[flt.column]
    if flt.op == "in":
        return any(_equal(cell, v) for v in flt.value)
    if flt.op in ("gt", "gte", "lt", "lte"):
        left, right = to_decimal(cell), to_decimal(flt.value)
        if left is None or right is None:
            return False
        return {"gt": left > right, "gte": left >= right, "lt": left < right, "lte": left <= right}[flt.op]
    if flt.op == "eq":
        return _equal(cell, flt.value)
    if flt.op == "ne":
        return not _equal(cell, flt.value)
    # The filter value is NOT trimmed: "PCA " (with its space) must not match "PCAMATIC".
    needle = "" if flt.value is None else str(flt.value).upper()
    if flt.op == "starts_with":
        return _text(cell).startswith(needle)
    return needle in _text(cell)  # contains


def _exact(value: Decimal) -> str:
    """Exact, at the source's own scale (a sum of cents stays in cents; ratios keep digits)."""
    return format(value, "f")


def _avg(total: Decimal, count: int) -> str:
    try:
        return format((total / count).quantize(_AVG_PLACES, rounding=ROUND_HALF_UP), "f")
    except InvalidOperation:  # beyond the context precision
        return format(total / count, "f")


def _label(row: dict) -> dict:
    """The identifying text fields of a row (for min / max: WHICH row, not a guess)."""
    labels = {k: v[:80] for k, v in row.items() if isinstance(v, str) and to_decimal(v) is None}
    return dict(list(labels.items())[:3])


def is_total_row(row: dict) -> bool:
    if any(row.get(k) for k in TOTAL_FLAG_KEYS):
        return True
    return any(isinstance(row.get(k), str) and row[k].strip().upper() in TOTAL_LABELS
               for k in TOTAL_LABEL_KEYS)


def _ratio(metric: Metric, rows: list[dict]) -> dict[str, Any]:
    """sum(column) / sum(denominator) over the rows that carry both (one population, §96)."""
    pairs = [(n, d) for r in rows if (n := to_decimal(r.get(metric.column))) is not None
             and (d := to_decimal(r.get(metric.denominator))) is not None]
    top = sum((n for n, _ in pairs), Decimal(0))
    bottom = sum((d for _, d in pairs), Decimal(0))
    out: dict[str, Any] = {
        "metric": metric.name, "rows_used": len(pairs), "rows_skipped": len(rows) - len(pairs),
        "numerator_sum": _exact(top), "denominator_sum": _exact(bottom),
        "kind": "weighted ratio: sum / sum, not an average of the row ratios",
    }
    if bottom <= 0:  # a negative denominator flips the sign: a loss would read as a margin (§113)
        return {**out, "value": None, "note": "the denominator sum is not positive, so there is no ratio"}
    value = top / bottom
    return {**out, "value": format(value.quantize(_RATIO_PLACES, rounding=ROUND_HALF_UP), "f"),
            "as_percent": format((value * 100).quantize(_PERCENT_PLACES, rounding=ROUND_HALF_UP), "f")}


def _evaluate(metric: Metric, rows: list[dict]) -> dict[str, Any]:
    if metric.op == "ratio":
        return _ratio(metric, rows)
    if metric.op == "count":
        if metric.column is None:
            return {"metric": metric.name, "value": len(rows), "rows_used": len(rows)}
        used = [r for r in rows if r.get(metric.column) not in (None, "")]
        return {"metric": metric.name, "value": len(used), "rows_used": len(used),
                "rows_skipped": len(rows) - len(used)}
    pairs = [(n, r) for r in rows if (n := to_decimal(r.get(metric.column))) is not None]
    numbers = [n for n, _ in pairs]
    out: dict[str, Any] = {"metric": metric.name, "rows_used": len(numbers),
                           "rows_skipped": len(rows) - len(numbers)}
    if not numbers:
        out["value"] = None
    elif metric.op == "sum":
        out["value"] = _exact(sum(numbers, Decimal(0)))
    elif metric.op == "avg":
        out["value"] = _avg(sum(numbers, Decimal(0)), len(numbers))
        out["kind"] = "simple average of the row values (not weighted)"
    else:
        value, row = (min if metric.op == "min" else max)(pairs, key=lambda p: p[0])
        out["value"] = _exact(value)
        out["row"] = _label(row)
    return out


def _sort_key(group: dict) -> tuple:
    first = group["metrics"][0]["value"] if group["metrics"] else None
    number = to_decimal(first)
    return (number is None, -(number or 0), str(group["group"]))


def compute(result: Any, *, rows_path: Any, metrics_raw: Any, where_raw: Any,
            group_by_raw: Any, limit_param: Any = None) -> dict[str, Any]:
    """Run the calculation; raises ComputeInputError on a malformed request."""
    metrics = parse_metrics(metrics_raw)
    filters = parse_filters(where_raw)
    group_by = None if group_by_raw in (None, "") else _name(group_by_raw, "group_by")
    path, listed = locate_rows(result, rows_path)
    rows = [r for r in listed if not is_total_row(r)]
    columns = set().union(*(r.keys() for r in rows)) if rows else set()
    wanted = {c for m in metrics for c in (m.column, m.denominator) if c} | {f.column for f in filters}
    if group_by:
        wanted.add(group_by)
    missing = sorted(c for c in wanted if rows and c not in columns)
    if missing:
        raise ComputeInputError(
            f"unknown column(s) {', '.join(missing)} — columns here: {', '.join(sorted(columns)[:30])}"
        )
    matched = [r for r in rows if all(_matches(r, f) for f in filters)]
    capped = (len(listed) in CAP_SIZES
              or (isinstance(limit_param, int) and len(listed) >= limit_param)
              or any(k in RANK_KEYS for k in columns))
    out: dict[str, Any] = {
        "computed_by": "portal code (exact), not the assistant",
        "rows": path,
        "rows_in_section": len(rows),
        "rows_excluded_as_totals": len(listed) - len(rows),
        "rows_matched": len(matched),
        "where": [{"column": f.column, "op": f.op, "value": f.value} for f in filters],
        "possibly_capped": capped,
    }
    if capped:
        out["note"] = (
            f"The section returned {len(listed)} rows, a typical top-N / page / limit size or a ranked "
            "list: it may be cut, so these results may be PARTIAL. Say so, or use a section that states "
            "the total."
        )
    if group_by is None:
        out["metrics"] = [_evaluate(m, matched) for m in metrics]
        return out
    buckets: dict[str, list[dict]] = {}
    for row in matched:
        key = row.get(group_by)
        buckets.setdefault("(blank)" if key in (None, "") else str(key), []).append(row)
    groups = sorted(
        ({"group": k, "metrics": [_evaluate(m, v) for m in metrics]} for k, v in buckets.items()),
        key=_sort_key,
    )
    # overall + the note come BEFORE the list, so a cut list never hides them.
    out["group_by"] = group_by
    out["group_count"] = len(groups)
    out["overall"] = [_evaluate(m, matched) for m in metrics]
    shown = groups[:MAX_GROUPS_RETURNED]
    while True:
        sized = {**out, "groups_shown": len(shown), "groups": shown}
        if len(shown) < len(groups):
            sized = {**out, "groups_shown": len(shown),
                     "groups_note": f"showing {len(shown)} of {len(groups)} groups (largest first); "
                                    "the overall figures cover every group",
                     "groups": shown}
        if len(shown) <= 1 or len(json.dumps(sized, default=str)) <= COMPUTE_RESULT_BUDGET:
            return sized
        shown = shown[:-1]
