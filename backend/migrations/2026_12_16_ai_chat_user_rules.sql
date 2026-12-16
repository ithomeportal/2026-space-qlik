-- ============================================================================
-- Migration: ai_chat_user_rules
-- ⚠ TARGET DATABASE: analytics_hub (the Space hub DB, env DATABASE_URL), NOT the datalake.
-- Date:     2026-12-16
-- Purpose:  Standing rules a user gives the AI chat ("always include CTC in the PCA
--           numbers"). Written and read only by app/services/ai_chat_rules_store.py,
--           always for the verified caller. The assistant's report tools never touch it.
--
-- Soft delete: "forget rule N" sets deleted_at; numbers are never reused, so an old
-- "Saved as your rule #3" in a chat can never point at a different rule.
--
-- Run as avnadmin. OWNER must end up as the app role: a table left owned by avnadmin
-- fails in production with 42501 (SPEC-EXEC-MEETING-RECRUITMENT, 2026-08-17).
-- Idempotent: re-running is harmless. The chat works without this table (no rules).
-- ============================================================================

BEGIN;

-- The foreign key briefly locks public.users: give up rather than queue behind a long query.
SET LOCAL lock_timeout = '10s';

CREATE TABLE IF NOT EXISTS public.ai_chat_user_rules (
    user_id     uuid         NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    rule_no     integer      NOT NULL CHECK (rule_no > 0),      -- per user, shown as "#N"
    rule_text   varchar(300) NOT NULL CHECK (length(btrim(rule_text)) > 0),
    created_at  timestamptz  NOT NULL DEFAULT now(),
    deleted_at  timestamptz,                                    -- NULL = active
    CONSTRAINT ai_chat_user_rules_pkey PRIMARY KEY (user_id, rule_no)
);

-- One active copy of a rule per user, whatever its casing.
CREATE UNIQUE INDEX IF NOT EXISTS ai_chat_user_rules_active_text_uq
    ON public.ai_chat_user_rules (user_id, lower(rule_text))
    WHERE deleted_at IS NULL;

ALTER TABLE public.ai_chat_user_rules OWNER TO spaceqlik_hub_app;

COMMIT;
