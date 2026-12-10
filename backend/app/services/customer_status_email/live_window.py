"""Pickup and delivery appointments from McLeod's live feed, when newer than the mirror.

``mcleod_gld_customer_windows`` can run more than an hour behind McLeod; the live feed
(``app_augment_n8n_data_ra_rt``) is written as McLeod changes. Measured 2026-12-10 over
60 days: ~6,300 loads, every newer-and-different live window was a real later change.
The feed is per LEG: the pickup comes only from the order's first leg, starting in its origin
city, and the delivery only from its last leg, ending in its destination city.
docs/SPEC-CUSTOMER-STATUS-EMAIL.md §5f.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional, Sequence

from app.services.customer_status_email.config import normalise

_SENTINEL = datetime(2000, 1, 1)  # McLeod writes 1900-01-01 for "none"


def _leg_number(leg: dict) -> int:
    try:
        return int(str(leg.get("movement_id")).strip())
    except ValueError:
        return 0


def _real(value: Optional[datetime]) -> Optional[datetime]:
    return value if value and value > _SENTINEL else None


def _same_place(leg: dict, order: dict, leg_key: str, order_key: str) -> bool:
    return all(normalise(leg.get(f"{leg_key}_{part}")) == normalise(order.get(f"{order_key}_{part}"))
               for part in ("city", "state"))


def _newer_window(leg: dict, mirror_at: datetime, early_key: str, late_key: str) -> Optional[tuple]:
    """The leg's (early, late) when its row is newer than the mirror's and usable."""
    live_at = leg.get("live_at")
    early, late = _real(leg.get(early_key)), _real(leg.get(late_key))
    if live_at is None or live_at <= mirror_at or late is None or (early and early > late):
        return None
    return early, late


def with_live_window(order: dict, legs: list[dict], moves: Sequence[dict] = ()) -> dict:
    """``order``, or a copy carrying the live pickup / delivery window where that one is newer.

    ``moves`` are the order's McLeod movements: one beyond the feed's first or last leg means
    that leg may only touch a yard in the same city, so that end keeps the mirror.
    """
    mirror_at = order.get("windows_at")
    if not legs or mirror_at is None:
        return order
    first, last = min(legs, key=_leg_number), max(legs, key=_leg_number)
    numbers = [_leg_number(m) for m in moves]
    changes: dict = {}
    if (_same_place(first, order, "leg_origin", "origin")
            and not any(n < _leg_number(first) for n in numbers)):
        window = _newer_window(first, mirror_at, "leg_pu_early", "leg_pu_late")
        if window:
            changes.update(pu_sched_early=window[0], pu_sched_late=window[1])
    if (_same_place(last, order, "leg_dest", "dest")
            and not any(n > _leg_number(last) for n in numbers)):
        window = _newer_window(last, mirror_at, "leg_sched_early", "leg_sched_late")
        if window:
            changes.update(del_sched_early=window[0], del_sched_late=window[1])
    return {**order, **changes} if changes else order
