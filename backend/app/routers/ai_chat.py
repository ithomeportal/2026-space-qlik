"""AI chat — POST /api/custom/ai-chat/ask (contract SPEC-CONTRACTS.md §3).

Optional ``"mode": "daily_brief"`` (contract §5) adds the daily-brief prompt block.

Called by the teams-chat-ai Teams bot with `X-Bot-Assertion` (or, unchanged, by
the portal proxy). Answers a question by letting Claude call three read-only
tools that execute IN-PROCESS as the asking user (`app.services.ai_chat_tools`),
so every number comes from a report the user can already open.

Standing rules (2026-12-16): the exact messages "my rules" / "forget rule N" (EN/ES) are
answered here, before the model; a rule stated in a question is saved by code after the
answer, for the verified caller only (`ai_chat_rules*.py`). Everything else is read-only.

Errors: 401/403 auth (bot_identity), 422 validation, 429 throttle,
503 {"detail":"ai chat not configured"} without LOCAL_LLM_ANALYST_TOKEN,
502 {"detail":"ai model call failed"} when the model call fails (detail logged).
Design + lessons: docs/SPEC-AI-CHAT.md.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.clock import cst_now
from app.config import settings
from app.routers.bot_identity import require_ai_chat_user
from app.routers.deps import get_pool
from app.routers.read_only_guard import READ_ONLY_EMAILS
from app.services import ai_chat_agent
from app.services import ai_chat_daily_brief as daily_brief
from app.services import ai_chat_rules as rules
from app.services import ai_chat_rules_store as rules_store
from app.services.ai_chat_tools import ToolSession, open_inprocess_client

router = APIRouter(prefix="/custom/ai-chat", tags=["ai-chat"])
logger = logging.getLogger(__name__)

# Model budget. The hub's portal relay gives up at 115 s, and the rule read / save around
# the answer take up to 5 s each; answering 504 first lets it print "timed out" instead of a dead connection. Up to 7 model calls + tools.
AI_CHAT_TIMEOUT_SECONDS = 100.0


# ⚠ Module-level models only — inside a factory they 500 /openapi.json.
class HistoryItem(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., max_length=4000)


class AskRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    history: list[HistoryItem] = Field(default_factory=list, max_length=10)
    # Contract §5: the bot sends "daily_brief" for "How is the day looking?". Anything
    # else (other strings, wrong case, numbers) is a 422; null/absent = a normal question.
    mode: Literal["daily_brief"] | None = None


class ReportUsed(BaseModel):
    key: str
    title: str
    path: str


class AskResponse(BaseModel):
    answer: str
    data_as_of: str | None
    reports_used: list[ReportUsed]
    tools_used: list[str]
    generated_at: str
    # daily_brief only: the per-team scoreboard for the Teams card (null otherwise).
    brief: dict | None = None


def _is_read_only(user: dict) -> bool:
    """`read_only_guard` lets /ask through because asking is a read. Storing a rule is not,
    and a bot call carries no proxy identity for the guard to look at."""
    return str(user.get("email") or "").strip().lower() in READ_ONLY_EMAILS


async def _run_rule_command(command: tuple[str, int | None], pool, user: dict) -> str:
    """The reply to "my rules" / "forget rule N". The model is not involved."""
    _name, number = command
    try:
        if number is None:
            return rules.list_text(await rules_store.list_rules(pool, user))
        if _is_read_only(user):
            return rules.READ_ONLY_NOTE
        return rules.forgotten_text(number, await rules_store.forget_rule(pool, user, number))
    except rules_store.RulesUnavailable:
        return rules.UNAVAILABLE_TEXT


async def _save_stated_rule(message: str, pool, user: dict) -> str | None:
    """Store the standing rule the message states, if any; the line to add to the answer."""
    text = rules.detect_rule(message)
    if text is None:
        return None
    if _is_read_only(user):
        return rules.READ_ONLY_NOTE
    if len(text) > rules.MAX_RULE_CHARS:
        return rules.TOO_LONG_NOTE
    try:
        rule, is_new = await rules_store.save_rule(pool, user, text)
    except rules_store.TooManyRules:
        return rules.TOO_MANY_NOTE
    except rules_store.RulesUnavailable:
        return rules.NOT_SAVED_NOTE
    return rules.saved_note(rule.number) if is_new else rules.duplicate_note(rule.number)


async def _active_rules(pool, user: dict) -> list[rules.Rule]:
    try:
        return await rules_store.list_rules(pool, user)
    except rules_store.RulesUnavailable:  # logged by the store; the chat works without rules
        return []


@router.post("/ask", response_model=AskResponse)
async def ask(
    body: AskRequest,
    request: Request,
    user: dict = Depends(require_ai_chat_user),
) -> AskResponse:
    if not settings.LOCAL_LLM_ANALYST_TOKEN:
        raise HTTPException(status_code=503, detail="ai chat not configured")

    pool = get_pool(request)
    command = rules.parse_command(body.message) if body.mode is None else None
    if command is not None:
        return AskResponse(answer=await _run_rule_command(command, pool, user), data_as_of=None,
                           reports_used=[], tools_used=[], generated_at=cst_now().isoformat())

    standing = await _active_rules(pool, user)
    async with open_inprocess_client(request.app) as client:
        session = ToolSession(app=request.app, identity=user, pool=pool, client=client)
        try:
            answer = await asyncio.wait_for(
                ai_chat_agent.run_conversation(
                    message=body.message,
                    history=[h.model_dump() for h in body.history],
                    session=session,
                    mode=body.mode,
                    rules=standing,
                ),
                timeout=AI_CHAT_TIMEOUT_SECONDS,
            )
        except ai_chat_agent.ModelCallError:
            raise HTTPException(status_code=502, detail="ai model call failed") from None
        except TimeoutError:
            logger.warning("ai-chat answer exceeded %ss (tools used: %s)",
                           AI_CHAT_TIMEOUT_SECONDS, session.tools_used)
            raise HTTPException(status_code=504, detail="ai chat timed out") from None

    # The card footer prints the first report as the source and this stamp as its age.
    used = session.reports_for(answer)
    # After the answer: a question that failed is asked again, and would save twice.
    note = await _save_stated_rule(body.message, pool, user) if body.mode is None else None
    return AskResponse(
        answer=f"{answer}\n\n{note}" if note else answer,
        data_as_of=session.data_as_of([r["key"] for r in used]),
        reports_used=[ReportUsed(**r) for r in used],
        tools_used=list(session.tools_used),
        generated_at=cst_now().isoformat(),
        brief=daily_brief.scoreboard_of(session.brief) if session.brief else None,
    )
