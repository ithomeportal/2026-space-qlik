"""compute: the `in` filter and the weighted ratio metric (2026-12-16).

2026-12-06: "margin % for all PCA including CTC" needed sum(profit) / sum(revenue) over an
OR of names; compute had AND-only filters and no ratio, so the answer was "I could not".
"""

from __future__ import annotations

import json

import pytest

from app.services.ai_chat_compute import (
    COMPUTE_TOOL_DEFINITION,
    ComputeInputError,
    compute,
    parse_filters,
    parse_metrics,
)

ROWS = [
    {"customer": "PCA WACO", "revenue": 1000, "profit": "100.50", "loads": 4},
    {"customer": "Central Texas Corrugated ", "revenue": 3000, "profit": 900, "loads": 6},
    {"customer": "HOME DEPOT", "revenue": 5000, "profit": 50, "loads": 9},
    {"customer": "NO REVENUE YET", "revenue": None, "profit": 70, "loads": 0},
]
RATIO = {"op": "ratio", "column": "profit", "denominator": "revenue"}


def _calc(metrics, where=None, group_by=None, rows=ROWS):
    return compute({"data": rows}, rows_path="data", metrics_raw=metrics, where_raw=where, group_by_raw=group_by)


def test_in_matches_any_listed_value_case_insensitively():
    out = _calc([{"op": "count"}], [{"column": "customer", "op": "in",
                                     "value": ["pca waco", "CENTRAL TEXAS CORRUGATED"]}])
    assert out["rows_matched"] == 2
    assert out["where"][0]["value"] == ["pca waco", "CENTRAL TEXAS CORRUGATED"]


def test_in_compares_numbers_as_numbers():
    assert _calc([{"op": "count"}], [{"column": "loads", "op": "in", "value": ["4", 9]}])["rows_matched"] == 2


@pytest.mark.parametrize("flt", [
    {"column": "customer", "op": "in", "value": []},
    {"column": "customer", "op": "in", "value": "PCA WACO"},
    {"column": "customer", "op": "in", "value": ["x"] * 31},
    {"column": "customer", "op": "in", "value": [{"a": 1}]},
    {"column": "customer", "op": "in", "value": [True]},
    {"column": "customer", "op": "in", "value": ["x" * 101]},
    {"column": "customer", "op": "eq", "value": ["PCA WACO"]},
])
def test_bad_in_filters_are_refused(flt):
    with pytest.raises(ComputeInputError):
        parse_filters([flt])


def test_ratio_is_weighted_sum_over_sum():
    (m,) = _calc([RATIO], [{"column": "customer", "op": "in",
                            "value": ["PCA WACO", "Central Texas Corrugated"]}])["metrics"]
    assert m["metric"] == "ratio_profit_per_revenue"
    assert m["value"] == "0.250125" and m["as_percent"] == "25.01"
    assert m["numerator_sum"] == "1000.50" and m["denominator_sum"] == "4000"
    assert "weighted" in m["kind"]


def test_a_row_missing_one_side_is_left_out_of_both_and_counted():
    (m,) = _calc([RATIO])["metrics"]
    assert m["numerator_sum"] == "1050.50" and m["rows_used"] == 3 and m["rows_skipped"] == 1


@pytest.mark.parametrize("revenue", [0, -5])
def test_a_non_positive_denominator_gives_no_ratio(revenue):
    (m,) = _calc([RATIO], rows=[{"profit": 5, "revenue": revenue}])["metrics"]
    assert m["value"] is None and "as_percent" not in m and "not positive" in m["note"]


def test_ratio_works_per_group():
    out = _calc([RATIO], [{"column": "revenue", "op": "gt", "value": 0}], "customer")
    assert out["groups"][0]["group"].startswith("Central Texas") and out["groups"][0]["metrics"][0]["as_percent"] == "30.00"
    assert out["overall"][0]["as_percent"] == "11.67"


def test_ratio_needs_both_columns():
    with pytest.raises(ComputeInputError, match="denominator"):
        parse_metrics([{"op": "ratio", "column": "profit"}])
    with pytest.raises(ComputeInputError, match="unknown column"):
        _calc([{**RATIO, "denominator": "sales"}])


def test_schema_offers_both():
    text = json.dumps(COMPUTE_TOOL_DEFINITION)
    assert '"ratio"' in text and '"in"' in text and '"denominator"' in text
