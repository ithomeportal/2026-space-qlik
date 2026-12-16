"""The loop refuses numbers no tool returned (2026-12-16) + standing rules on the route.

Scripted model, real route, real in-process reads (fakes from test_ai_chat.py).
"""

from __future__ import annotations

import json
import logging
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from app.routers import ai_chat
from app.services import ai_chat_agent, ai_chat_rules, ai_chat_tools
from app.services.ai_chat_agent import UNGROUNDED_ANSWER
from app.services.ai_chat_grounding import CUT_NOTE
from tests.test_ai_chat import (  # noqa: F401
    AUTH,
    USER_ID,
    _ask,
    _build_app,
    _Pool,
    _resp,
    _Script,
    _text,
    _tool,
    configured,
)

INVENTED = "**PCA MARYSVILLE**: 12 loads, $3,300, 15.00%"
READ = _tool("get_report_section", {"report_key": "hd-spot", "section": "summary"})


@pytest.fixture
def client():
    return TestClient(_build_app([]))


def _script(monkeypatch, *responses, **kw):
    script = _Script(*responses, **kw)
    monkeypatch.setattr(ai_chat_agent, "create_message", script)
    return script


def _check(monkeypatch, mode):
    monkeypatch.setattr(ai_chat_tools.settings, "AI_CHAT_NUMBER_CHECK", mode, raising=False)


# ---------------------------------------------------------------- the gate


def test_invented_figures_are_discarded_and_a_tool_is_forced(client, monkeypatch):
    script = _script(monkeypatch, _resp(_text(INVENTED)), _resp(READ), _resp(_text("Covered profit: $12,346")))
    body = _ask(client, "List each plant").json()
    assert body["answer"] == "Covered profit: $12,346"
    assert [c["tool_choice"] for c in script.calls] == ["auto", "required", "auto"]
    assert "MARYSVILLE" not in json.dumps(script.calls[1]["messages"]), "the discarded draft must not anchor the retry"
    assert script.calls[1]["messages"][-1]["content"] == ai_chat_agent.GROUNDING_NOTE
    assert body["reports_used"][0]["key"] == "hd-spot"


def test_still_ungrounded_after_one_retry_is_an_honest_message(client, monkeypatch):
    script = _script(monkeypatch, _resp(_text(INVENTED)), _resp(_tool("list_reports", {})), _resp(_text(INVENTED)))
    body = _ask(client).json()
    assert body["answer"] == UNGROUNDED_ANSWER and body["reports_used"] == []
    assert len(script.calls) == 3


def test_a_refused_or_failed_read_grounds_nothing(client, monkeypatch):
    denied = _tool("get_report_section", {"report_key": "losses-lanes", "section": "summary"})
    _script(monkeypatch, _resp(denied), _resp(_text("You lost $5,000")), _resp(denied), _resp(_text("You lost $5,000")))
    assert _ask(client).json()["answer"] == UNGROUNDED_ANSWER


def test_freshness_alone_grounds_nothing(client, monkeypatch):
    fresh = _tool("get_report_section", {"report_key": "hd-spot", "section": "freshness"})
    _script(monkeypatch, _resp(fresh), _resp(_text("Profit $12,346")), repeat_last=True)
    assert _ask(client).json()["answer"] == UNGROUNDED_ANSWER


def test_the_forced_final_answer_is_gated_too(client, monkeypatch):
    monkeypatch.setattr(ai_chat_agent, "TOOL_PHASE_DEADLINE_SECONDS", 0.0)
    script = _script(monkeypatch, _resp(_tool("list_reports", {})), _resp(_text(INVENTED)))
    assert _ask(client).json()["answer"] == UNGROUNDED_ANSWER
    assert len(script.calls) == 2, "no time left: no retry"


def test_required_refused_by_the_server_is_the_honest_message_not_a_502(client, monkeypatch):
    async def model(**kwargs):
        if kwargs["tool_choice"] == "required":
            req = httpx.Request("POST", "https://x")
            raise httpx.HTTPStatusError("400", request=req, response=httpx.Response(400, request=req))
        return _resp(_text(INVENTED))

    monkeypatch.setattr(ai_chat_agent, "create_message", model)
    resp = _ask(client)
    assert resp.status_code == 200 and resp.json()["answer"] == UNGROUNDED_ANSWER


@pytest.mark.parametrize("message,history,answer", [
    ("what is AVG per day?", [], "Average profit per business day over the last 12 Mon-Sat business days."),
    ("say it shorter", [{"role": "user", "content": "PCA?"},
                        {"role": "assistant", "content": "PCA moved 332 loads for $73,483 (15.28%)."}],
     "PCA: 332 loads, $73,483, 15.28%."),
    ("write to Juan: we owe him $1,200 for 2 loads", [], "Juan, we owe you $1,200 for 2 loads."),
    ("thanks", [], "You're welcome."),
])
def test_wording_definitions_and_drafts_need_no_tool(client, monkeypatch, message, history, answer):
    script = _script(monkeypatch, _resp(_text(answer)))
    assert _ask(client, message, history=history).json()["answer"] == answer
    assert len(script.calls) == 1


def test_a_figure_derived_from_history_needs_the_portal(client, monkeypatch):
    history = [{"role": "user", "content": "PCA + CTC"},
               {"role": "assistant", "content": "Revenue $931,458, profit $174,431"}]
    script = _script(monkeypatch, _resp(_text("Combined margin: 18.73%")), _resp(READ), _resp(_text("done")))
    _ask(client, "you make the necessary calculations", history=history)
    assert script.calls[1]["tool_choice"] == "required"


# ---------------------------------------------------------------- token limit


def test_an_answer_cut_by_the_token_limit_says_so(client, monkeypatch):
    _script(monkeypatch, _resp(READ), _resp(_text("Profit $12,346\nand $12,3"), finish="length"))
    assert _ask(client).json()["answer"] == f"Profit $12,346\n\n{CUT_NOTE}"


# ---------------------------------------------------------------- the number check


def test_log_mode_is_the_default_and_never_changes_the_answer(client, monkeypatch, caplog):
    from app.config import Settings

    assert Settings.model_fields["AI_CHAT_NUMBER_CHECK"].default == "log"
    _check(monkeypatch, "log")
    _script(monkeypatch, _resp(READ), _resp(_text("Covered $12,346 and $99,999")))
    with caplog.at_level(logging.WARNING):
        body = _ask(client, "a very private question").json()
    assert body["answer"] == "Covered $12,346 and $99,999"
    (line,) = [r.getMessage() for r in caplog.records if "number-check" in r.getMessage()]
    assert "unsupported=1/2" in line and "$99,999" in line
    assert "private" not in line


def test_nothing_is_logged_when_every_figure_is_supported(client, monkeypatch, caplog):
    _check(monkeypatch, "log")
    _script(monkeypatch, _resp(READ), _resp(_text("Covered $12,346")))
    with caplog.at_level(logging.WARNING):
        _ask(client)
    assert "number-check" not in caplog.text


def test_off_mode_checks_nothing(client, monkeypatch, caplog):
    _check(monkeypatch, "off")
    _script(monkeypatch, _resp(READ), _resp(_text("$99,999")))
    with caplog.at_level(logging.WARNING):
        assert _ask(client).json()["answer"] == "$99,999"
    assert "number-check" not in caplog.text


def test_an_unknown_mode_means_log(monkeypatch):
    _check(monkeypatch, "block-everything")
    assert ai_chat_agent.number_check_mode() == "log"
    _check(monkeypatch, " Enforce ")
    assert ai_chat_agent.number_check_mode() == "enforce"


def test_enforce_retries_once_listing_the_figures(client, monkeypatch):
    _check(monkeypatch, "enforce")
    script = _script(monkeypatch, _resp(READ), _resp(_text("Covered $99,999")), _resp(_text("Covered $12,346")))
    assert _ask(client).json()["answer"] == "Covered $12,346"
    draft, note = script.calls[2]["messages"][-2:]
    assert draft == {"role": "assistant", "content": "Covered $99,999"}
    assert note["role"] == "user" and "$99,999" in note["content"]


def test_enforce_shows_a_caveat_when_the_retry_fails(client, monkeypatch):
    _check(monkeypatch, "enforce")
    script = _script(monkeypatch, _resp(READ), _resp(_text("Covered $99,999")), repeat_last=True)
    answer = _ask(client).json()["answer"]
    assert answer.startswith("Covered $99,999") and "⚠" in answer and answer.count("$99,999") == 2
    assert len(script.calls) == 3


def test_enforce_also_covers_the_forced_final_answer(client, monkeypatch):
    _check(monkeypatch, "enforce")
    monkeypatch.setattr(ai_chat_agent, "MAX_TOOL_ROUNDS", 1)
    script = _script(monkeypatch, _resp(READ), _resp(_text("$99,999")), _resp(_text("$12,346")))
    assert _ask(client).json()["answer"] == "$12,346"
    assert [c["tool_choice"] for c in script.calls] == ["auto", "none", "none"]


# ---------------------------------------------------------------- standing rules


class _RulesPool(_Pool):
    """ai_chat_user_rules in memory; every statement must be keyed on the verified user."""

    def __init__(self, broken=False):
        self.rows: list[dict] = []
        self.broken = broken
        self.writes: list[str] = []

    async def fetch(self, sql, *args):
        if "ai_chat_user_rules" not in sql:
            return await super().fetch(sql, *args)
        if self.broken:
            raise RuntimeError('relation "ai_chat_user_rules" does not exist')
        assert args[0] == uuid.UUID(USER_ID)
        active = [r for r in self.rows if not r["deleted"]]
        if sql.lstrip().startswith("SELECT"):
            return active
        self.writes.append(sql)
        if "INSERT" in sql:
            row = {"rule_no": len(self.rows) + 1, "rule_text": args[1], "deleted": False}
            self.rows.append(row)
            return [row]
        hit = [r for r in active if r["rule_no"] == args[1]]
        for r in hit:
            r["deleted"] = True
        return hit


def _rules_client(pool):
    app = _build_app([])
    app.state.pool = pool
    return TestClient(app)


RULE_MESSAGE = "always include CTC in the entire PCA numbers what is the total margin"


def test_a_rule_is_saved_by_code_and_injected_next_time(monkeypatch):
    pool = _RulesPool()
    script = _script(monkeypatch, _resp(_text("Sure.")), repeat_last=True)
    client = _rules_client(pool)
    answer = _ask(client, RULE_MESSAGE).json()["answer"]
    assert answer == "Sure.\n\n" + ai_chat_rules.saved_note(1)
    assert pool.rows[0]["rule_text"] == "always include CTC in the entire PCA numbers"
    _ask(client, "PCA in November")
    assert "Rule #1: always include CTC in the entire PCA numbers" in script.calls[-1]["system"]
    assert _ask(client, RULE_MESSAGE).json()["answer"].endswith(ai_chat_rules.duplicate_note(1))
    assert len(pool.rows) == 1


def test_list_and_forget_never_reach_the_model(monkeypatch):
    pool = _RulesPool()
    pool.rows = [{"rule_no": 1, "rule_text": "show totals first", "deleted": False}]
    script = _script(monkeypatch)
    client = _rules_client(pool)
    assert "#1" in _ask(client, "My rules").json()["answer"]
    assert "deleted" in _ask(client, "forget rule 1").json()["answer"]
    assert "no active rule #1" in _ask(client, "olvida la regla 1").json()["answer"]
    assert "no saved rules" in _ask(client, "mis reglas").json()["answer"]
    assert script.calls == []


def test_a_missing_table_never_breaks_the_chat_or_claims_a_save(monkeypatch, caplog):
    _script(monkeypatch, _resp(_text("Sure.")), repeat_last=True)
    client = _rules_client(_RulesPool(broken=True))
    with caplog.at_level(logging.WARNING):
        answer = _ask(client, RULE_MESSAGE).json()["answer"]
    assert answer == "Sure.\n\n" + ai_chat_rules.NOT_SAVED_NOTE and "📌" not in answer
    assert "rules list failed" in caplog.text and "CTC" not in caplog.text
    assert _ask(client, "my rules").json()["answer"] == ai_chat_rules.UNAVAILABLE_TEXT
    assert _ask(client, "forget rule 1").json()["answer"] == ai_chat_rules.UNAVAILABLE_TEXT


def test_limits_are_refused_out_loud(monkeypatch):
    pool = _RulesPool()
    _script(monkeypatch, _resp(_text("Sure.")), repeat_last=True)
    client = _rules_client(pool)
    long_rule = "always include " + "x" * 300
    assert _ask(client, long_rule).json()["answer"].endswith(ai_chat_rules.TOO_LONG_NOTE)
    pool.rows = [{"rule_no": i, "rule_text": f"rule {i}", "deleted": False} for i in range(1, 31)]
    assert _ask(client, RULE_MESSAGE).json()["answer"].endswith(ai_chat_rules.TOO_MANY_NOTE)
    assert pool.writes == []


def test_a_read_only_account_stores_and_deletes_nothing(monkeypatch):
    pool = _RulesPool()
    pool.rows = [{"rule_no": 1, "rule_text": "show totals first", "deleted": False}]
    _script(monkeypatch, _resp(_text("Sure.")), repeat_last=True)
    monkeypatch.setattr(ai_chat, "READ_ONLY_EMAILS", frozenset({json.loads(AUTH["Authorization"][7:])["email"]}))
    client = _rules_client(pool)
    assert _ask(client, RULE_MESSAGE).json()["answer"].endswith(ai_chat_rules.READ_ONLY_NOTE)
    assert _ask(client, "forget rule 1").json()["answer"] == ai_chat_rules.READ_ONLY_NOTE
    assert pool.writes == []


def test_a_failed_answer_saves_no_rule(monkeypatch):
    async def boom(**_):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(ai_chat_agent, "create_message", boom)
    pool = _RulesPool()
    assert _ask(_rules_client(pool), RULE_MESSAGE).status_code == 502
    assert pool.writes == []


def test_the_assistant_writes_to_that_one_table_only():
    import inspect
    import re

    from app.services import ai_chat_rules_store as store

    sql = [v for k, v in vars(store).items() if k.endswith("_SQL")]
    assert len(sql) == 3 and all("user_id = $1" in s for s in sql)
    assert "DELETE" not in " ".join(sql).upper().replace("DELETED_AT", "")
    for module in (ai_chat_agent, ai_chat_tools, ai_chat):
        assert not re.search(r"\b(INSERT INTO|UPDATE \w+ SET|DELETE FROM)\b", inspect.getsource(module))
    assert set(re.findall(r"(?:INTO|UPDATE|FROM)\s+(\w+)", " ".join(sql))) == {"ai_chat_user_rules"}


# ---------------------------------------------------------------- the prompt


def test_prompt_forbids_promising_to_remember():
    p = " ".join(ai_chat_agent.SYSTEM_PROMPT.split())
    assert "You cannot save or remember anything yourself" in p


def test_prompt_routes_the_ceo_questions():
    p = " ".join(ai_chat_agent.SYSTEM_PROMPT.split())
    assert "unbilled_backlog" in p and "over_days=2" in p
    assert "customer-search" in p
    assert "HOME_DEPOT" in p and "billed through Ryder" in p


def test_prompt_and_tools_stay_small():
    """32k context: the prompt and the tool schemas leave room for the results."""
    tools = json.dumps(ai_chat_agent.OPENAI_TOOLS)
    assert len(ai_chat_agent.SYSTEM_PROMPT) < 10_000 and len(tools) < 6_000
