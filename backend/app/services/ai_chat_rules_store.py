"""AI chat standing rules — storage (table ai_chat_user_rules, analytics_hub).

The ONLY thing the AI chat writes. Every statement is parameterised and keyed on the
``user_id`` of the VERIFIED caller (bot assertion or proxy identity), never on anything in
the message. The model cannot reach this module: it is not a tool.

DDL: ``migrations/2026_12_16_ai_chat_user_rules.sql``. Until it is applied (or when the
database fails) every function raises ``RulesUnavailable``: the chat answers without rules
and never says one was saved.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

from app.services.ai_chat_rules import MAX_ACTIVE_RULES, Rule

logger = logging.getLogger(__name__)

LIST_SQL = """
    SELECT rule_no, rule_text
      FROM ai_chat_user_rules
     WHERE user_id = $1 AND deleted_at IS NULL
     ORDER BY rule_no
     LIMIT $2
"""
# One statement: the number and the 30-rule cap come from the same snapshot. A concurrent
# save that takes the same number hits the primary key, inserts nothing, and is retried.
INSERT_SQL = """
    INSERT INTO ai_chat_user_rules (user_id, rule_no, rule_text)
    SELECT $1::uuid, COALESCE(MAX(rule_no), 0) + 1, $2::text
      FROM ai_chat_user_rules
     WHERE user_id = $1::uuid
    HAVING COUNT(*) FILTER (WHERE deleted_at IS NULL) < $3::int
    ON CONFLICT DO NOTHING
    RETURNING rule_no
"""
FORGET_SQL = """
    UPDATE ai_chat_user_rules
       SET deleted_at = now()
     WHERE user_id = $1 AND rule_no = $2 AND deleted_at IS NULL
    RETURNING rule_no
"""
_INSERT_ATTEMPTS = 2
# A locked or slow table must not eat the answer's time budget.
DB_TIMEOUT_SECONDS = 5.0


class RulesUnavailable(Exception):
    """The rules table is missing or the database failed."""


class TooManyRules(Exception):
    """The user already has MAX_ACTIVE_RULES active rules."""


def _user_id(identity: dict) -> uuid.UUID:
    try:
        return uuid.UUID(str(identity.get("sub")))
    except ValueError:
        raise RulesUnavailable("identity has no user id") from None


async def _fetch(pool: Any, what: str, sql: str, *args: Any) -> list:
    try:
        return await asyncio.wait_for(pool.fetch(sql, *args), timeout=DB_TIMEOUT_SECONDS)
    except Exception as exc:  # missing table, grant, timeout: the chat goes on
        # Type only: a driver message can quote the rule text.
        logger.warning("ai-chat rules %s failed: %s", what, type(exc).__name__)
        raise RulesUnavailable(what) from exc


async def list_rules(pool: Any, identity: dict) -> list[Rule]:
    rows = await _fetch(pool, "list", LIST_SQL, _user_id(identity), MAX_ACTIVE_RULES)
    return [Rule(int(r["rule_no"]), r["rule_text"]) for r in rows]


async def save_rule(pool: Any, identity: dict, text: str) -> tuple[Rule, bool]:
    """(the stored rule, True when new). An active rule with the same text is returned as is."""
    user_id = _user_id(identity)
    for _ in range(_INSERT_ATTEMPTS):
        active = await list_rules(pool, identity)
        same = next((r for r in active if r.text.lower() == text.lower()), None)
        if same is not None:
            return same, False
        if len(active) >= MAX_ACTIVE_RULES:
            raise TooManyRules
        rows = await _fetch(pool, "save", INSERT_SQL, user_id, text, MAX_ACTIVE_RULES)
        if rows:
            return Rule(int(rows[0]["rule_no"]), text), True
    logger.warning("ai-chat rules save gave no row after %d attempts", _INSERT_ATTEMPTS)
    raise RulesUnavailable("save")


async def forget_rule(pool: Any, identity: dict, number: int) -> bool:
    """Soft-delete one of the caller's own active rules; False when there is none."""
    return bool(await _fetch(pool, "forget", FORGET_SQL, _user_id(identity), number))
