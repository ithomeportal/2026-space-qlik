"""The planner eval harness (tools/eval_local_planner.py) — its scoring and its golden set.

The golden set is only useful if every accepted answer is a call the assistant could
really make: a known tool and, for report reads, an allowlisted LIVE section that takes
the params the answer names. A renamed section would otherwise fail every model
silently and read as "the local model is bad".
"""

from __future__ import annotations

import json

import pytest

from app.main import app
from app.services import ai_chat_tools as t
from tools import eval_local_planner as ev


def test_scoring_matches_subsets_case_insensitively_with_wildcards():
    accept = {"tool": "get_report_section",
              "args": {"report_key": "ceo-executive", "params": {"group": "PCA", "start_date": "*"}}}
    good = {"report_key": "CEO-Executive", "section": "x", "params": {"group": "pca", "start_date": "2026-11-01"}}
    assert ev.call_matches(accept, "get_report_section", good)
    assert ev.call_matches(accept, "get_report_section", {**good, "params": {**good["params"], "group": ["PCA"]}})
    assert not ev.call_matches(accept, "compute", good)
    assert not ev.call_matches(accept, "get_report_section", {**good, "params": {"group": "PCA"}})
    assert not ev.score_item({"accept": [accept]}, None)


def test_summary_counts_and_lists_failures():
    s = ev.summarize([{"id": "a", "pass": True}, {"id": "b", "pass": False}])
    assert s == {"total": 2, "passed": 1, "accuracy": 0.5, "failed_ids": ["b"]}


GOLDEN = json.loads(ev.GOLDEN.read_text())["items"]
HOLDOUT = json.loads(ev.HOLDOUT.read_text())["items"]


def test_golden_set_has_unique_ids_and_the_ceo_question():
    ids = [i["id"] for i in GOLDEN]
    assert len(ids) == len(set(ids)) and len(ids) >= 20
    assert "pca-combined" in ids


def test_holdout_is_separate_from_the_golden_set():
    ids = [i["id"] for i in HOLDOUT]
    assert len(ids) == len(set(ids)) and len(ids) >= 10
    assert not set(ids) & {i["id"] for i in GOLDEN}
    assert not {i["q"] for i in HOLDOUT} & {i["q"] for i in GOLDEN}


def test_golden_flag_selects_the_item_set(capsys):
    assert ev.main(["--golden", str(ev.HOLDOUT), "--list"]) == 0
    out = capsys.readouterr().out
    assert "h-sum-prefix" in out and "pca-combined" not in out


@pytest.mark.parametrize("item", GOLDEN + HOLDOUT, ids=lambda i: i["id"])
def test_every_accepted_answer_is_a_real_call(item):
    table = t.get_route_table(app)
    for accept in item["accept"]:
        assert accept["tool"] in t.TOOL_NAMES
        args = accept.get("args") or {}
        if accept["tool"] not in ("get_report_section", "compute") or "report_key" not in args:
            continue
        prefix = t.REPORT_ROUTE_PREFIX.get(args["report_key"], args["report_key"])
        assert args["report_key"] in t.CATALOG_KEYS
        assert args["section"] in t.SECTION_ALLOWLIST
        spec = table[f"/api/custom/{prefix}/{args['section']}"]
        assert set(args.get("params", {})) <= set(spec.params), (item["id"], args)


def test_discovery_answers_come_from_the_live_catalog():
    reports = json.loads(ev._discovery_answer("list_reports", {}))
    assert any(r["key"] == "ceo-executive" for r in reports)
    assert not any("payroll" in r["key"] for r in reports)
    sections = json.loads(ev._discovery_answer("list_report_sections", {"report_key": "ceo-executive"}))
    assert any(s["section"] == "customer-groups" for s in sections["sections"])
