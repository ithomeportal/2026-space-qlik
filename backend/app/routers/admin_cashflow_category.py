"""Admin Aging — per-order "Category" on the two unbilled tables.

"space -- Admin Aging Update.pdf" (2026-12-04) R1: a Category dropdown right
after "$ Revenue" on "Delivered but not billed" and "Ready to bill but not
billed". The billing team sets WHY an order is stuck.

The tables read the datalake (gold, read-only role), so the choice lives in the
Analytics Hub DB — ``aging_order_category`` — keyed on (company_id, order_id),
both TRIMmed (gold ids are blank-padded). ONE row per order: an order sitting in
both tables shows the same Category in both. Clearing deletes the row.

Merging is a cross-database join done in Python, and it FAILS SOFT: a hub
outage leaves the tables working with blank Categories plus
``categories_available = False`` so the UI can disable editing — never a 500 on
a board that does not need the hub to answer.

Write gate: anyone who can open Admin Aging (owner decision 2026-12-04), via
``require_report_write`` with no read-only roles; READ_ONLY_EMAILS are refused
earlier by the global non-safe-method guard.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from app.routers.deps import get_pool, require_report_write

logger = logging.getLogger(__name__)

REPORT_KEY = "admin-cashflow"

# (code, label, hint). The code is what is stored; labels are the PDF's text.
# Order = the PDF's order = the dropdown's order.
CATEGORY_OPTIONS: tuple[tuple[str, str, str], ...] = (
    ("POD_NOT_SUBMITTED", "POD NOT SUBMITTED", ""),
    ("CARRIER_UNRESPONSIVE", "CARRIER UNRESPONSIVE", ""),
    ("CUSTOMER_REVIEW_PENDING", "CUSTOMER REVIEW PENDING", ""),
    ("SPOT_RATE_NOT_SUBMITTED", "SPOT RATE NOT SUBMITTED", ""),
    ("MILES_TBD", "MILES TBD", ""),
    ("MISSING_ON_BTF_REPORT", "MISSING ON BTF REPORT", ""),
    (
        "OPS_ACTION_NEEDED",
        "OPS ACTION NEEDED",
        "Applicable when Operations needs to complete or close an item in another portal",
    ),
    ("NOT_ON_INVOICED_REPORT_GM", "NOT ON INVOICED REPORT (GM)", ""),
    ("CUSTOMER_CODE_CONFIRMATION_NEEDED", "CUSTOMER CODE CONFIRMATION NEEDED", ""),
    ("ADDITIONAL_CHARGES_APPROVAL_NEEDED", "ADDITIONAL CHARGES APPROVAL NEEDED", ""),
)
CATEGORY_CODES: frozenset[str] = frozenset(c for c, _, _ in CATEGORY_OPTIONS)
CATEGORY_LABELS: dict[str, str] = {c: label for c, label, _ in CATEGORY_OPTIONS}

# Wire form shipped in every list response's meta, so the dropdown can never
# drift from what the PUT accepts.
CATEGORY_OPTIONS_WIRE: list[dict] = [
    {"code": c, "label": label, "hint": hint or None} for c, label, hint in CATEGORY_OPTIONS
]

DDL = """
CREATE TABLE IF NOT EXISTS aging_order_category (
  company_id  TEXT        NOT NULL,
  order_id    TEXT        NOT NULL,
  category    TEXT        NOT NULL,
  updated_by  TEXT        NOT NULL,
  updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (company_id, order_id)
)
"""

_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{1,20}$")

_SELECT_SQL = """
SELECT company_id, order_id, category, updated_by, updated_at
FROM aging_order_category
WHERE (company_id, order_id) IN (
  SELECT k.company_id, k.order_id
  FROM unnest($1::text[], $2::text[]) AS k(company_id, order_id)
)
"""

_UPSERT_SQL = """
INSERT INTO aging_order_category (company_id, order_id, category, updated_by, updated_at)
VALUES ($1, $2, $3, $4, now())
ON CONFLICT (company_id, order_id) DO UPDATE SET
  category   = EXCLUDED.category,
  updated_by = EXCLUDED.updated_by,
  updated_at = EXCLUDED.updated_at
RETURNING updated_at
"""

_DELETE_SQL = "DELETE FROM aging_order_category WHERE company_id = $1 AND order_id = $2"


def _key(company_id: str | None, order_id: str | None) -> tuple[str, str]:
    return ((company_id or "").strip(), (order_id or "").strip())


async def fetch_categories(
    request: Request, keys: Iterable[tuple[str, str]]
) -> dict[tuple[str, str], dict] | None:
    """Category rows for ``keys`` — ``None`` (not ``{}``) when the hub is unreachable.

    ``None`` vs ``{}`` is the whole point: an empty dict means "nobody has set a
    Category", ``None`` means "we could not ask" (cross-DB rule, fail soft).
    """
    uniq = sorted({_key(c, o) for c, o in keys if (o or "").strip()})
    if not uniq:
        return {}
    try:
        pool = request.app.state.pool
        if pool is None:
            return None
        rows = await pool.fetch(_SELECT_SQL, [k[0] for k in uniq], [k[1] for k in uniq])
    except Exception as exc:  # noqa: BLE001 — degrade the column, keep the board
        logger.warning("admin-cashflow category lookup failed: %s", type(exc).__name__)
        return None
    return {
        _key(r["company_id"], r["order_id"]): {
            "category": r["category"],
            "updated_by": r["updated_by"],
            "updated_at": r["updated_at"].isoformat() if r["updated_at"] else None,
        }
        for r in rows
    }


def with_categories(
    rows: list[dict], found: dict[tuple[str, str], dict] | None
) -> list[dict]:
    """New row dicts carrying ``category`` / ``category_by`` / ``category_at``."""
    found = found or {}
    out = []
    for r in rows:
        hit = found.get(_key(r.get("company_id"), r.get("id")))
        code = hit["category"] if hit else None
        out.append(
            {
                **r,
                # A code dropped from the option list still shows (as its code)
                # rather than vanishing from the board.
                "category": code,
                "category_by": hit["updated_by"] if hit else None,
                "category_at": hit["updated_at"] if hit else None,
            }
        )
    return out


def category_label(code: str | None) -> str:
    """CSV text for a stored code — the label, or the raw code if retired."""
    if not code:
        return ""
    return CATEGORY_LABELS.get(code, code)


def category_csv(
    found: dict[tuple[str, str], dict] | None,
    company_id: str | None,
    order_id: str | None,
) -> str:
    """CSV cell for one gold row; blank when unset or the hub was unreachable."""
    hit = (found or {}).get(_key(company_id, order_id))
    return category_label(hit["category"] if hit else None)


def category_meta(found: dict | None) -> dict:
    return {
        "category_options": CATEGORY_OPTIONS_WIRE,
        "categories_available": found is not None,
    }


# ---------------------------------------------------------------------------
# Write endpoint
# ---------------------------------------------------------------------------

router = APIRouter(tags=["admin-cashflow"], prefix="/custom/admin-cashflow")


class CategoryUpdate(BaseModel):
    """Module-level on purpose: a model built inside a factory 500s /openapi.json."""

    company_id: str = Field(min_length=1, max_length=20)
    order_id: str = Field(min_length=1, max_length=20)
    # None / "" clears the Category.
    category: str | None = Field(default=None, max_length=60)

    @field_validator("company_id", "order_id")
    @classmethod
    def _clean_key(cls, v: str) -> str:
        v = v.strip()
        if not _KEY_RE.match(v):
            raise ValueError("must be 1-20 letters, digits, '-' or '_'")
        return v

    @field_validator("category")
    @classmethod
    def _known_category(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        v = v.strip()
        if v not in CATEGORY_CODES:
            raise ValueError("unknown category")
        return v


@router.put("/category")
async def set_category(
    body: CategoryUpdate,
    request: Request,
    user: dict = Depends(require_report_write(REPORT_KEY, frozenset())),
):
    pool = get_pool(request)
    who = (user.get("email") or user.get("sub") or "unknown").strip().lower()
    try:
        if body.category is None:
            await pool.execute(_DELETE_SQL, body.company_id, body.order_id)
            return {
                "success": True,
                "data": {
                    "company_id": body.company_id,
                    "order_id": body.order_id,
                    "category": None,
                    "category_by": None,
                    "category_at": None,
                },
            }
        row = await pool.fetchrow(
            _UPSERT_SQL, body.company_id, body.order_id, body.category, who
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("admin-cashflow category write failed: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Could not save the category — try again")
    return {
        "success": True,
        "data": {
            "company_id": body.company_id,
            "order_id": body.order_id,
            "category": body.category,
            "category_by": who,
            "category_at": row["updated_at"].isoformat() if row and row["updated_at"] else None,
        },
    }
