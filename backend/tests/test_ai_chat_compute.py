"""AI chat `compute` — arithmetic by code, never by the model (2026-12-01).

CEO: "it isn't a system that generates information, it only reads existing reports?"
after the assistant refused to add up the PCA plants. These pin that the new tool:
- is exact (Decimal, to the cent) and says what it used / skipped;
- reads the section's FULL rows, not the 6000-char preview the model sees;
- flags a list that may have been cut by a LIMIT (possibly_capped);
- goes through the SAME gates as get_report_section (catalog, access, allowlist,
  in-process call as the user), and refuses a malformed request before any read;
- is the only arithmetic path the prompt allows.
"""

from __future__ import annotations

import json
import uuid
from decimal import Decimal

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from app.routers import ai_chat, bot_identity
from app.routers.deps import require_user
from app.services import ai_chat_agent, ai_chat_tools, bot_assertion
from app.services.ai_chat_compute import (
    CAP_SIZES,
    ComputeInputError,
    compute,
    locate_rows,
    to_decimal,
)

PROXY = "proxy-secret-compute"
IDENTITY = {"sub": "u-9", "email": "ceo@unilinktransportation.com", "name": "C", "roles": ["EXEC"]}
AUTH = {"Authorization": "Bearer " + json.dumps(IDENTITY), "X-Proxy-Secret": PROXY}

ROWS = [
    {"customer": "PCA WACO", "loads": 153, "profit": "22500.05", "team": "TEAM2"},
    {"customer": "pca phoenix", "loads": 92, "profit": 19600.10, "team": "TEAM3"},
    {"customer": "PCAMATIC INC", "loads": 7, "profit": 100, "team": "TEAM2"},
    {"customer": "CENTRAL TEXAS CORRUGATED", "loads": 304, "profit": "$100,471.00", "team": "TEAM1"},
    {"customer": "PCA ASHLAND OH", "loads": 20, "profit": None, "team": "TEAM2"},
    {"customer": "ACME CORP", "loads": 1, "profit": "1", "team": "TEAM4"},  # 6 rows: not a top-5 size
]


def _calc(rows=ROWS, **kw):
    kw.setdefault("rows_path", "data.rows")
    kw.setdefault("where_raw", None)
    kw.setdefault("group_by_raw", None)
    return compute({"data": {"rows": rows}}, **kw)


# ---------------------------------------------------------------- the arithmetic


def test_pca_total_by_prefix_is_exact_and_excludes_lookalikes():
    out = _calc(metrics_raw=[{"op": "sum", "column": "loads"}, {"op": "sum", "column": "profit"},
                             {"op": "count"}],
                where_raw=[{"column": "customer", "op": "starts_with", "value": "PCA "}])
    loads, profit, count = out["metrics"]
    assert loads["value"] == "265"
    # 22500.05 + 19600.10, with ASHLAND's null profit SKIPPED and reported as skipped.
    assert profit["value"] == "42100.15" and profit["rows_used"] == 2 and profit["rows_skipped"] == 1
    assert count["value"] == 3
    assert out["rows_matched"] == 3 and out["rows_in_section"] == 6
    assert out["computed_by"].startswith("portal code")
    assert out["possibly_capped"] is False


def test_decimal_not_float():
    out = _calc(rows=[{"v": 0.1}, {"v": 0.2}], metrics_raw=[{"op": "sum", "column": "v"}])
    assert out["metrics"][0]["value"] == "0.3"


@pytest.mark.parametrize("raw,expected", [
    ("$100,471.00", Decimal("100471.00")), ("15.3%", Decimal("15.3")), (" -6,061 ", Decimal(-6061)),
    (12, Decimal(12)), ("n/a", None), (None, None), (True, None), ("", None), (float("nan"), None),
])
def test_to_decimal(raw, expected):
    assert to_decimal(raw) == expected


def test_avg_min_max():
    out = _calc(metrics_raw=[{"op": "avg", "column": "loads"}, {"op": "min", "column": "loads"},
                             {"op": "max", "column": "loads"}])
    assert [m["value"] for m in out["metrics"]] == ["96.1667", "1", "304"]
    assert out["metrics"][0]["kind"].startswith("simple average")
    assert out["metrics"][1]["row"]["customer"] == "ACME CORP"
    assert out["metrics"][2]["row"]["customer"] == "CENTRAL TEXAS CORRUGATED"


def test_numeric_filters_and_ne():
    out = _calc(metrics_raw=[{"op": "count"}],
                where_raw=[{"column": "loads", "op": "gte", "value": 92},
                           {"column": "team", "op": "ne", "value": "team1"}])
    assert out["metrics"][0]["value"] == 2


def test_group_by_sorts_by_first_metric_and_gives_an_overall():
    out = _calc(metrics_raw=[{"op": "sum", "column": "loads"}], group_by_raw="team")
    assert [g["group"] for g in out["groups"]] == ["TEAM1", "TEAM2", "TEAM3", "TEAM4"]
    assert out["groups"][1]["metrics"][0]["value"] == "180"
    assert out["overall"][0]["value"] == "577"
    keys = list(out)
    assert keys.index("overall") < keys.index("groups"), "a cut list must never hide the overall"
    assert out["group_count"] == 4


def test_a_list_of_a_typical_limit_size_is_flagged_possibly_capped():
    rows = [{"v": 1}] * 200
    assert 200 in CAP_SIZES
    out = _calc(rows=rows, metrics_raw=[{"op": "sum", "column": "v"}])
    assert out["possibly_capped"] is True and "PARTIAL" in out["note"]
    out = _calc(rows=[{"v": 1}] * 37, metrics_raw=[{"op": "sum", "column": "v"}], limit_param=37)
    assert out["possibly_capped"] is True


def test_locate_rows_finds_the_only_list_and_lists_candidates_otherwise():
    assert locate_rows({"data": {"rows": [{"a": 1}]}, "window": {}}, None)[0] == "data.rows"
    with pytest.raises(ComputeInputError, match="data.a, data.b"):
        locate_rows({"data": {"a": [{"x": 1}], "b": [{"y": 1}]}}, None)
    with pytest.raises(ComputeInputError, match="no list at"):
        locate_rows({"data": {"a": [{"x": 1}]}}, "data.zzz")


@pytest.mark.parametrize("metrics,where,group_by,match", [
    ([], None, None, "metrics"),
    ([{"op": "median", "column": "loads"}], None, None, "op in"),
    ([{"op": "sum"}], None, None, "column"),
    ([{"op": "sum", "column": "nope"}], None, None, "unknown column"),
    ([{"op": "count"}], [{"column": "customer", "op": "regex", "value": "x"}], None, "op in"),
    ([{"op": "count"}], [{"column": "customer", "op": "eq", "value": True}], None, "string or a number"),
    ([{"op": "count"}], None, "nope", "unknown column"),
])
def test_malformed_requests_are_refused(metrics, where, group_by, match):
    with pytest.raises(ComputeInputError, match=match):
        _calc(metrics_raw=metrics, where_raw=where, group_by_raw=group_by)


# ---------------------------------------------------------------- through the loop


class _Pool:
    async def fetch(self, sql, *args):
        if "FROM reports r" in sql:
            return [
                {"custom_path": "/reports/ceo-executive", "title": "CEO Executive", "description": "x",
                 "roles": ["exec"]},
                {"custom_path": "/reports/hd-spot", "title": "HD Spot", "description": "x",
                 "roles": ["other"]},
            ]
        return []

    async def fetchrow(self, sql, *args):
        return None


BIG = [{"customer": f"PCA PLANT {i:03d}" if i % 2 else f"OTHER {i:03d}", "profit": "100.25",
        "lane": "x" * 80} for i in range(140)]


def _app(seen):
    app = FastAPI()
    app.state.pool = _Pool()
    app.middleware("http")(bot_identity.bot_assertion_route_guard)
    app.include_router(ai_chat.router, prefix="/api")

    @app.get("/api/custom/ceo-executive/customers")
    async def customers(request: Request, range: str | None = None, user: dict = Depends(require_user)):
        seen.append({"user": user, "query": dict(request.query_params)})
        return {"success": True, "data": {"profit_by_customer": BIG}}

    @app.get("/api/custom/hd-spot/summary")
    async def hd(request: Request, user: dict = Depends(require_user)):
        seen.append({"hd": True})
        raise HTTPException(403)

    return app


def _tool(name, inp):
    return {"id": f"call_{uuid.uuid4().hex[:8]}", "type": "function",
            "function": {"name": name, "arguments": json.dumps(inp)}}


def _resp(*blocks):
    """An OpenAI chat-completions body, as the local vLLM returns it."""
    text = "".join(b["_text"] for b in blocks if "_text" in b)
    calls = [b for b in blocks if "function" in b]
    message = {"role": "assistant", "content": text or None, "tool_calls": calls or None}
    return {"choices": [{"message": message, "finish_reason": "tool_calls" if calls else "stop"}]}


class _Script:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    async def __call__(self, **kwargs):
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})
        return self.responses.pop(0)


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setattr(ai_chat_tools.settings, "PROXY_SHARED_SECRET", PROXY, raising=False)
    monkeypatch.setattr(ai_chat_tools.settings, "LOCAL_LLM_ANALYST_TOKEN", "analyst-test-token", raising=False)
    monkeypatch.setattr(ai_chat_tools.settings, "SPACE_AI_MODEL", "", raising=False)
    bot_assertion.reset_state()
    ai_chat_tools.invalidate_route_cache()
    yield


def _run(monkeypatch, tool_input, seen):
    script = _Script(_resp(_tool("compute", tool_input)),
                     _resp({"_text": "done"}))
    monkeypatch.setattr(ai_chat_agent, "create_message", script)
    client = TestClient(_app(seen))
    resp = client.post("/api/custom/ai-chat/ask", json={"message": "PCA total?"}, headers=AUTH)
    assert resp.status_code == 200, resp.text
    (msg,) = [m for m in script.calls[1]["messages"] if m["role"] == "tool"]
    prefix = ai_chat_agent.TOOL_ERROR_PREFIX
    result = {"is_error": msg["content"].startswith(prefix), "content": msg["content"].removeprefix(prefix)}
    return resp.json(), result


def test_compute_reads_the_full_rows_beyond_the_preview(monkeypatch):
    seen: list = []
    assert len(json.dumps(BIG)) > ai_chat_tools.TOOL_RESULT_MAX_CHARS, "fixture must exceed the preview"
    body, result = _run(monkeypatch, {
        "report_key": "ceo-executive", "section": "customers", "params": {"range": "ytd"},
        "metrics": [{"op": "sum", "column": "profit"}, {"op": "count"}],
        "where": [{"column": "customer", "op": "starts_with", "value": "PCA "}],
    }, seen)
    assert result["is_error"] is False
    payload = json.loads(result["content"])
    calc = payload["computation"]
    assert calc["rows"] == "data.profit_by_customer"
    assert calc["rows_in_section"] == 140 and calc["rows_matched"] == 70
    assert calc["metrics"][0]["value"] == "7017.50"  # 70 × 100.25, every row, not the preview's
    assert seen[0]["user"]["sub"] == "u-9" and seen[0]["query"] == {"range": "ytd"}
    assert body["tools_used"] == ["compute"]
    assert body["reports_used"][0]["key"] == "ceo-executive"


def test_compute_on_a_report_the_user_cannot_open_never_reads_it(monkeypatch):
    seen: list = []
    _body, result = _run(monkeypatch, {"report_key": "hd-spot", "section": "summary",
                                       "metrics": [{"op": "count"}]}, seen)
    assert result["content"] == "no access to hd-spot"
    assert seen == []


def test_malformed_compute_is_refused_before_any_read(monkeypatch):
    seen: list = []
    _body, result = _run(monkeypatch, {"report_key": "ceo-executive", "section": "customers",
                                       "metrics": [{"op": "median", "column": "profit"}]}, seen)
    assert result["is_error"] is True and "op in" in result["content"]
    assert seen == []


def test_compute_rejects_a_section_outside_the_allowlist(monkeypatch):
    seen: list = []
    _body, result = _run(monkeypatch, {"report_key": "ceo-executive", "section": "digest-email",
                                       "metrics": [{"op": "count"}]}, seen)
    assert result["is_error"] is True and "not readable" in result["content"]
    assert seen == []


# ---------------------------------------------------------------- the prompt


def test_prompt_sends_arithmetic_to_compute_and_never_to_the_model():
    p = " ".join(ai_chat_agent.SYSTEM_PROMPT.split())
    assert "never do arithmetic in your head" in p
    assert "call the compute tool" in p
    assert "possibly_capped" in p
    assert "never invent" in p.lower()


def test_prompt_knows_the_pca_group_includes_ctc():
    """Owner 2026-12-16 (reverses 12-01): CTC is in PCA, with both subtotals always shown."""
    p = " ".join(ai_chat_agent.SYSTEM_PROMPT.split())
    assert "customer-groups with group=PCA" in p
    assert 'every "PCA ..." plant plus Central Texas Corrugated, CTC' in p
    assert "always show the PCA plants subtotal, the CTC subtotal and the combined total" in p
    assert "NOT part of the PCA" not in p


# ---------------------------------------------------------------- review 2026-12-01 (MEDIUM items)


def test_total_rows_inside_the_list_are_never_summed_again():
    rows = [{"team": "CORP", "profit": 10}, {"team": "DFW", "profit": 5},
            {"team": "TOTAL", "profit": 15}, {"team": "x", "profit": 99, "is_total": True}]
    out = _calc(rows=rows, metrics_raw=[{"op": "sum", "column": "profit"}])
    assert out["metrics"][0]["value"] == "15"
    assert out["rows_excluded_as_totals"] == 2


@pytest.mark.parametrize("rows", [
    [{"v": 1}] * 5,                                   # a top-5 list
    [{"v": 1}] * 15,
    [{"rank": i, "v": 1} for i in range(7)],          # a ranked list of any length
])
def test_top_n_and_ranked_lists_are_flagged_possibly_capped(rows):
    assert _calc(rows=rows, metrics_raw=[{"op": "sum", "column": "v"}])["possibly_capped"] is True


def test_precision_is_kept_for_ratios_and_large_values():
    out = _calc(rows=[{"m": 0.1234}, {"m": 0.2}], metrics_raw=[{"op": "sum", "column": "m"},
                                                                {"op": "avg", "column": "m"}])
    assert [m["value"] for m in out["metrics"]] == ["0.3234", "0.1617"]
    big = _calc(rows=[{"v": "1e30"}, {"v": 1}], metrics_raw=[{"op": "avg", "column": "v"}])
    assert big["metrics"][0]["value"].startswith("5000000000000000000000000000")


def test_numeric_comparison_on_a_date_is_refused():
    with pytest.raises(ComputeInputError, match="needs a number"):
        _calc(metrics_raw=[{"op": "count"}], where_raw=[{"column": "d", "op": "gt", "value": "2026-11-01"}])


def test_many_groups_are_capped_with_a_note_before_the_list():
    rows = [{"g": f"G{i:03d}", "v": i} for i in range(80)]
    out = _calc(rows=rows, metrics_raw=[{"op": "sum", "column": "v"}], group_by_raw="g")
    assert out["group_count"] == 80 and len(out["groups"]) == 25
    keys = list(out)
    assert keys.index("groups_note") < keys.index("groups")
    assert out["groups"][0]["group"] == "G079"


def test_a_read_all_user_sees_every_report_in_list_reports():
    """2026-12-01: under the generic 6000-char cap the CEO saw 34 of 68 reports."""
    from app.services.ai_chat_tools import (
        CATALOG_KEYS,
        CUSTOM_REPORTS,
        LIST_REPORTS_MAX_CHARS,
        REPORT_ROUTE_PREFIX,
        _dump,
        _first_line,
        _is_denied,
    )

    rows = [{"key": r["key"], "title": r["title"], "description": _first_line(r.get("description"))}
            for r in CUSTOM_REPORTS
            if r["key"] in CATALOG_KEYS and not _is_denied(r["key"], REPORT_ROUTE_PREFIX.get(r["key"], r["key"]))]
    text = _dump(rows, LIST_REPORTS_MAX_CHARS)
    assert "truncated" not in text, f"{len(text)} chars — raise LIST_REPORTS_MAX_CHARS or trim more"
    assert len(json.loads(text)) == len(rows)


def test_a_real_customer_named_total_is_summed_not_dropped():
    rows = [{"customer": "TOTAL", "profit": 7}, {"customer": "ALL", "profit": 3},
            {"customer": "ACME", "profit": 1}, {"team": "TOTAL", "profit": 11},
            {"customer": "B", "profit": 2}, {"customer": "C", "profit": 2}]
    out = _calc(rows=rows, metrics_raw=[{"op": "sum", "column": "profit"}])
    assert out["metrics"][0]["value"] == "15" and out["rows_excluded_as_totals"] == 1


def test_many_wide_groups_fit_the_budget_and_say_how_many_are_shown():
    """augie review 2026-12-01: 24 groups x many metrics were cut mid-list with no flag."""
    from app.services.ai_chat_compute import COMPUTE_RESULT_BUDGET

    rows = [{"customer": f"CUSTOMER NUMBER {i:03d} WITH A LONG NAME", "v": i, "w": i * 2}
            for i in range(24) for _ in range(3)]
    metrics = [{"op": op, "column": c} for op in ("sum", "min", "max") for c in ("v", "w")]
    out = _calc(rows=rows, metrics_raw=metrics, group_by_raw="customer")
    assert len(json.dumps(out)) <= COMPUTE_RESULT_BUDGET
    assert out["group_count"] == 24 and out["groups_shown"] == len(out["groups"]) < 24
    assert "of 24 groups" in out["groups_note"]
    assert len(out["overall"]) == 6
