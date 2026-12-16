"""The multi-turn answer eval (tools/eval_analyst_thread.py): scoring, fixtures, and one
whole thread with a scripted model, so a green run means the harness works offline."""

from __future__ import annotations

import asyncio
import json

import pytest

from app.customer_groups import CUSTOMER_GROUPS
from app.main import app
from app.services import ai_chat_agent
from app.services import ai_chat_tools as t
from tests.test_ai_chat import _resp, _Script, _text, _tool
from tools import eval_analyst_thread as ev

THREADS = json.loads(ev.THREADS.read_text())["threads"]
TURNS = [turn for thread in THREADS for turn in thread["turns"]]


def test_ids_are_unique_and_the_thread_covers_the_failures():
    ids = [x["id"] for x in TURNS]
    assert len(ids) == len(set(ids))
    assert {"plants-list", "ctc-missing", "margin-with-ctc", "compare", "unbilled-over-2", "revenue-last-month"} <= set(ids)


def test_every_customer_group_has_rows():
    assert set(ev.GROUP_ROWS) == set(CUSTOMER_GROUPS)


def test_no_personal_data_in_the_set():
    text = ev.THREADS.read_text().lower()
    assert "@" not in text and "teams" not in text


@pytest.mark.parametrize("turn", TURNS, ids=lambda x: x["id"])
def test_expected_calls_are_real_and_figures_parse(turn):
    for figure in turn.get("figures", []):
        assert ev.states_figure(figure, figure)
    for call in turn.get("calls", []):
        assert call["tool"] in t.TOOL_NAMES
        args = call["args"]
        if call["tool"] == "get_report_section":
            spec = t.get_route_table(app)[f"/api/custom/{args['report_key']}/{args['section']}"]
            assert set(args.get("params", {})) <= set(spec.params) and args["section"] in t.SECTION_ALLOWLIST


def test_scoring():
    turn = {"figures": ["$54,000", "18%"], "mentions": ["CTC"], "never": ["noted"],
            "calls": [{"tool": "compute", "args": {}}]}
    assert ev.failures_of(turn, "CTC: $54,000.00, 18.0%", [("compute", {})], []) == []
    bad = ev.failures_of(turn, "Noted: $1", [], ["$1"])
    assert len(bad) == 6


def test_a_thread_runs_through_the_real_tools(monkeypatch):
    call = _tool("get_report_section", {"report_key": "ceo-executive", "section": "customer-groups",
                                        "params": {"group": ["PCA", "Home Depot", "GM"], "range": "last_month"}})
    script = _Script(_resp(call), _resp(_text("PCA + CTC $54,000; Home Depot $80,000; GM (incl. Ryder) $20,000")))
    monkeypatch.setattr(ai_chat_agent, "create_message", script)
    compare = next(x for x in TURNS if x["id"] == "compare")
    (result,) = asyncio.run(ev.run_thread({"id": "x", "turns": [compare]}))
    assert result["pass"], result["failures"]


def test_unbilled_turn_passes_with_the_portal_total(monkeypatch):
    script = _Script(_resp(_tool("unbilled_backlog", {"over_days": 2})),
                     _resp(_text("150 shipments delivered more than 2 days ago are not billed: $300,000.")))
    monkeypatch.setattr(ai_chat_agent, "create_message", script)
    turn = next(x for x in TURNS if x["id"] == "unbilled-over-2")
    (result,) = asyncio.run(ev.run_thread({"id": "x", "turns": [{**turn, "figures": ["$300,000", "150 loads"]}]}))
    assert result["pass"], result["failures"]


def test_it_refuses_to_run_without_the_token(monkeypatch):
    monkeypatch.setattr(t.settings, "LOCAL_LLM_ANALYST_TOKEN", "", raising=False)
    with pytest.raises(SystemExit):
        ev.main([])
    assert ev.main(["--list"]) == 0
