from datetime import datetime

from pydantic import field_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    DATABASE_URL: str = ""
    # Aiven aivn_datalake_gold — source for code-made reports (e.g. eSavings from Carriers)
    SAVINGS_DATABASE_URL: str = ""
    # Aiven automations_db — source for n8n-produced tables
    # (e.g. contract_performance_analysis powering Track Award Loads)
    AUTOMATIONS_DATABASE_URL: str = ""
    # Aiven it_route — IT ROUTE, the in-house ticketing app that replaced
    # FreshService on 2026-08-24 (all FS history imported). Read-only role
    # spaceqlik_itroute_ro, SELECT on "Ticket" + "User" only. Powers IT Tickets
    # Mgmt. (fresh_services_unlk, the old FreshService mirror, froze 2026-04-15.)
    IT_ROUTE_DATABASE_URL: str = ""
    # Aiven unilink_portal_ap — the AP_module app's own DB (carriers +
    # fmcsa_sms_data). Read-only. Powers the Carrier SMS Score report.
    # Percent-encode $ -> %24 in the URL (Render strips $$).
    AP_DATABASE_URL: str = ""
    # Aiven modern_pricing_portal — the quoting portal's own DB. Read-only,
    # SELECT on spot_report_condensed + fuel_diesel_weekly + fuel_diesel_forecast
    # ONLY (role spaceqlik_pricing_ro; the fuel GRANTs added 2026-10-31).
    # Source of the HD Spot funnel (offered/quoted/awarded) and of the Ops
    # Portal KPI chart's "Fuel" measure (EIA diesel $/gal).
    # Percent-encode $ -> %24 in the URL (Render strips $$).
    PRICING_DATABASE_URL: str = ""
    # Aiven recruit_unilink — the Jobs portal's own DB (jobs.unilinktransportation.com).
    # Read-only, SELECT on "Position" and "FreshServiceTicket" ONLY
    # (role spaceqlik_recruit_ro). Source of open roles and offboarding exits for
    # the Exec Meeting – Recruitment report. Password is alphanumeric on purpose,
    # so no percent-encoding is needed on Render.
    RECRUIT_DATABASE_URL: str = ""
    # UNLK-Financial DB (read-only) — exchange_rates table (Banxico FIX = DOF).
    # Optional: used only to PREFILL a suggested FX on Bonus Calculator; the
    # HR board-pinned rate is authoritative. Percent-encode $ -> %24 in the URL.
    FINANCIAL_DATABASE_URL: str = ""
    # McLeod cash-flow mirror `cashflow_prod` on the shared unilink-apps-postgres
    # host (NOT Aiven). Read-only role spaceqlik_cashflow_ro, SELECT on
    # customer_info ONLY. Source of the Ops Portal "Cust Credit" tab (By Order
    # container, 2026-11-30). Optional: unset = that tab 503s, nothing else.
    # Never derive it from another URL — it is a different server.
    CASHFLOW_DATABASE_URL: str = ""
    # The AI sales agent's own DB `sales_agent` (Aiven, /BOT/seamless-pipedrive).
    # Read-only role spaceqlik_salesagent_ro, column-level SELECT (no message
    # bodies, no suppression list). Sales-Bot Performance report only; unset =
    # that report 503s, nothing else. Never derived from another URL.
    SALES_AGENT_DATABASE_URL: str = ""
    # UNLK-Financial API (HTTPS) for the Collections Settlement Forecast's P&L
    # Sandbox lines (request 2026-12-07): base URL ending in /api/v1, and the
    # scoped read-only key sent as X-Space-Service-Key (= UNLK
    # SPACE_CASHFLOW_API_KEY; opens GET /pnl-sandbox/cash-lines ONLY). Unset =
    # the Sandbox columns read as unknown ("—"), nothing else breaks.
    UNLK_API_URL: str = ""
    UNLK_SPACE_API_KEY: str = ""
    RESEND_API_KEY: str = ""
    ALLOWED_ORIGINS: str = "http://localhost:3000"
    TIMEOFF_DATABASE_URL: str = ""
    SEED_SECRET: str = "change-me-in-production"

    # Shared secret proving a request came from our Next.js proxy.
    #
    # `require_user` trusts the JSON identity in the Authorization header, since
    # the proxy has already validated the NextAuth session. But this backend is
    # directly reachable on the public internet, so without a secret ANY caller
    # could assert `roles:["admin"]` with a one-line curl and read every report.
    # The proxy sends this as `X-Proxy-Secret`; the backend compares it with
    # `hmac.compare_digest`.
    #
    # ⚠ Deliberately FAIL-OPEN when empty: enforcement switches on only once the
    # value is set on Render. That makes the rollout order safe (deploy code →
    # set Vercel → set Render) with no window where the frontend is sending a
    # header the backend rejects, or vice versa. `main.py` logs a loud warning at
    # startup while it is unset. MUST be identical to Vercel's PROXY_SHARED_SECRET.
    PROXY_SHARED_SECRET: str = ""

    # Machine bearer for external schedulers (n8n) that PULL a rendered report
    # digest — currently only
    # `GET /api/custom/ops-portal-overview/team-digest-email`.
    #
    # Deliberately NOT PROXY_SHARED_SECRET: that secret's entire meaning is
    # "this request came through our Vercel proxy, so the identity in the
    # Authorization header is trustworthy". Handing it to a third-party
    # scheduler would let that scheduler self-assert `roles:["admin"]` on every
    # endpoint in the app, silently voiding role_report_access everywhere.
    #
    # ⚠ FAILS CLOSED, unlike PROXY_SHARED_SECRET: while this is empty the
    # machine-bearer path is disabled entirely and the endpoint is reachable
    # only through the normal report-access gate. An unset secret must never
    # mean "everyone passes".
    REPORTS_CRON_SECRET: str = ""

    # Microsoft Graph (admin-ms-api app) — used to send the RFP Performance
    # daily digest from ithome@unilinktransportation.com via /sendMail.
    # Requires Mail.Send Application permission with admin consent.
    MS_TENANT_ID: str = ""
    MS_CLIENT_ID: str = ""
    MS_CLIENT_SECRET: str = ""
    MS_SEND_FROM: str = "ithome@unilinktransportation.com"

    # Customer load-status e-mails (PCA, services/customer_status_email).
    # ENABLED is a kill switch (default on). A slot goes to the REAL customer
    # lists when it is at/after LIVE_FROM (naive CST, "YYYY-MM-DDTHH:MM"; Ops
    # go-live 2026-12-01 08:00, request 2026-11-30) or when LIVE forces it.
    # Set LIVE_FROM="" (+ DEPLOY) to fall back to TEST routing (Jaime).
    # The @packagingcorp.com exemption is per-address, in config.CUSTOMER_ADDRESSES.
    CUSTOMER_STATUS_EMAIL_ENABLED: bool = True
    CUSTOMER_STATUS_EMAIL_LIVE: bool = False
    CUSTOMER_STATUS_EMAIL_LIVE_FROM: str = "2026-12-01T08:00"
    # Who is alerted when a slot is not sent (failed / stuck / never ran).
    CUSTOMER_STATUS_EMAIL_ALERT_TO: str = (
        "dfrodriguez@unilinktransportation.com,t1ops@unilinktransportation.com"
    )
    # TTControl (/BOT/macropoint-tt) feed of carrier live-share links (Samsara,
    # Motive, Spireon…) + MacroPoint positions. OPTIONAL: unset secret = the
    # e-mails simply carry no share link. Its OWN secret, == TTControl's
    # CUSTOMER_TRACKING_SECRET — never the proxy or cron secret.
    TTCONTROL_URL: str = "https://ttcontrol.unilinkportal.com"
    TTCONTROL_TRACKING_SECRET: str = ""

    # Public origin of the Next.js frontend. Used ONLY to build the "click here
    # to sign in directly" link in the login-code email, which replaces the old
    # NextAuth magic link. Defaulted to production on purpose so the login mail
    # keeps that affordance without needing a new Render env var (and therefore
    # without a deploy to pick one up — Render bakes env at deploy time).
    # Override per environment if a preview deployment ever needs its own link.
    APP_BASE_URL: str = "https://space.unilinkportal.com"

    # --- AI chat (POST /api/custom/ai-chat/ask, docs/SPEC-AI-CHAT.md) ---
    # LOCAL model only (owner policy 2026-12-03: no external LLM for /BOT apps, fleet R71).
    # Bearer token of the gpu box's /analyst route (Qwen3.8 on card 1) — its OWN token, not
    # the shared LOCAL_LLM_TOKEN. OPTIONAL: while empty the route answers 503
    # {"detail":"ai chat not configured"}; nothing else in the app reads it.
    LOCAL_LLM_ANALYST_TOKEN: str = ""
    # Base URL override. Empty = https://llm.unilinkportal.com/analyst (ai_chat_agent.DEFAULT_BASE_URL).
    LOCAL_LLM_ANALYST_URL: str = ""
    # Served model name override. Empty = "analyst" (vLLM --served-model-name).
    SPACE_AI_MODEL: str = ""
    # Every money / % / count in the final answer is compared with the tool results
    # (services/ai_chat_grounding.py). log = log the unsupported ones (default) ·
    # enforce = one retry, then a visible caveat · off. Any other value means log.
    AI_CHAT_NUMBER_CHECK: str = "log"
    # HS256 secret shared ONLY with the teams-chat-ai bot (≥ 32 bytes). Verifies
    # `X-Bot-Assertion` on the ask route. ⚠ FAILS CLOSED: unset/short ⇒ every
    # assertion is a 401. Deliberately NOT PROXY_SHARED_SECRET — that one lets
    # the holder self-assert any identity on every endpoint.
    TEAMS_BOT_ASSERTION_SECRET: str = ""

    # --- Attrition → Pipedrive (services/attrition_pipedrive, request 2026-10-20) ---
    # Daily 04:00 CST: a customer 29 days without a load gets a REACTIVATION deal
    # owned by its team's KAM; at 90 days the deal moves to Sales and a notice is
    # mailed. Unset token/domain = the job is not scheduled. ENABLED is the kill
    # switch; LIVE=false runs the whole plan read-only (no writes, no mail).
    PIPEDRIVE_DOMAIN: str = ""
    PIPEDRIVE_API_TOKEN: str = ""
    ATTRITION_PIPEDRIVE_ENABLED: bool = True
    ATTRITION_PIPEDRIVE_LIVE: bool = False
    ATTRITION_PIPEDRIVE_ALERT_TO: str = "dfrodriguez@unilinktransportation.com"

    model_config = {"env_file": ".env", "extra": "ignore"}

    @field_validator("CUSTOMER_STATUS_EMAIL_LIVE_FROM")
    @classmethod
    def _live_from_parses(cls, value: str) -> str:
        """A typo must fail the deploy, never silently keep a customer on TEST."""
        value = (value or "").strip()
        if value:
            datetime.fromisoformat(value)
        return value


settings = Settings()
