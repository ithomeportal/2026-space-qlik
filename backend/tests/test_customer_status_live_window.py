"""Appointment changes reach the customer e-mail without waiting for the slow mirror (2026-12-10).

DONNA 08:00 → Ops moved 0356089 to 17:00 at 08:13; ``customer_windows`` still served 07:00 an
hour later while McLeod's live feed already had it, and the card kept quoting the withdrawn
"Appointment confirmed … 0700". docs/SPEC-CUSTOMER-STATUS-EMAIL.md §5f.
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.services.customer_status_email import cards, config, data
from app.services.customer_status_email.live_window import with_live_window

NOW = datetime(2026, 12, 10, 9, 30, tzinfo=ZoneInfo("America/Chicago"))
SEVEN, FIVE_PM = datetime(2026, 12, 10, 7), datetime(2026, 12, 10, 17)
CONFIRMED = "Appointment confirmed at PCA DONNA, DONNA, TX for 12/10/26 0700 to 12/10/26 0700."
UNCONFIRMED = "Appointment unconfirmed at [PCADDOTX, DONNA, TX] for [12/10/26 0700] to [12/10/26 0700]"
LOADED = "Loaded at the shipper Central Texas Corrugated at 12/09/26 2050."


def _order(**kw) -> dict:
    return {**dict(
        id="0356089 ", company_id="TMS ", status="P", origin_city="WACO", origin_state="TX",
        dest_city="DONNA", dest_state="TX", po="C-1209-18", bol="206-88706", trailer="531261",
        consignee="PCA DONNA", delivery_location="DONNA, TX",
        pu_sched_early=datetime(2026, 12, 9, 21), pu_sched_late=datetime(2026, 12, 9, 21),
        pu_in=datetime(2026, 12, 9, 20, 50), pu_out=datetime(2026, 12, 10, 3, 45),
        del_sched_early=SEVEN, del_sched_late=SEVEN, del_in=None, del_out=None,
        del_eta=datetime(2026, 12, 10, 16, 42), windows_at=datetime(2026, 12, 10, 7, 34),
    ), **kw}


def _leg(**kw) -> dict:
    return {**dict(movement_id="579856", leg_dest_city="DONNA", leg_dest_state="TX",
                   leg_sched_early=FIVE_PM, leg_sched_late=FIVE_PM,
                   live_at=datetime(2026, 12, 10, 8, 16, 22)), **kw}


def _window(order: dict) -> tuple:
    return order["del_sched_early"], order["del_sched_late"]


def _in_progress(order: dict, details: dict) -> cards.Card:
    by_key, _ = cards.assign([order], details, NOW)
    return by_key["pca-donna"].in_progress[0]


def _c(comment: str, hour: int, minute: int, kind: str = "APPTCNFM") -> dict:
    return {"comment": comment, "posted_type": kind, "posted_at": datetime(2026, 12, 10, hour, minute)}


def test_a_newer_live_window_replaces_the_mirror_and_the_hours():
    order = _order()
    card = _in_progress(order, {"augie": {"0356089": [_leg()]}})
    assert (card.del_sched_early, card.del_sched_late) == (FIVE_PM, FIVE_PM)
    assert card.hours_vs_appt == -0.3 and card.sort_key == FIVE_PM
    assert _window(order) == (SEVEN, SEVEN)  # the fetched row is not mutated


@pytest.mark.parametrize("leg", [
    _leg(live_at=datetime(2026, 12, 10, 7, 0)),       # the mirror is newer
    _leg(live_at=datetime(2026, 12, 10, 7, 34)),      # same age
    _leg(live_at=None),
    _leg(leg_sched_late=None),                        # live rows without a late edge exist
    _leg(leg_sched_late=datetime(1900, 1, 1)),
    _leg(leg_sched_early=datetime(2026, 12, 10, 18)),  # ends before it opens
    _leg(leg_dest_city="PHARR"),                      # the last leg is not at the consignee
    _leg(leg_dest_state="OK"),
])
def test_the_mirror_stays_when_the_live_window_is_not_better(leg):
    assert _window(with_live_window(_order(), [leg])) == (SEVEN, SEVEN)


def test_no_live_leg_or_no_mirror_stamp_keeps_the_mirror():
    assert _window(with_live_window(_order(), [])) == (SEVEN, SEVEN)
    assert _window(with_live_window(_order(windows_at=None), [_leg()])) == (SEVEN, SEVEN)


def test_only_the_last_leg_counts_even_when_an_earlier_one_ends_in_the_same_city():
    """0354026: WACO → JUAREZ yard, then JUAREZ → JUAREZ plant."""
    yard = _leg(movement_id="99999", leg_sched_early=SEVEN, leg_sched_late=datetime(2026, 12, 10, 9))
    final = _leg(movement_id="100000")  # numeric order, not text order
    for legs in ([yard, final], [final, yard]):
        assert _window(with_live_window(_order(), legs)) == (FIVE_PM, FIVE_PM)
    stale_final = _leg(movement_id="100000", live_at=datetime(2026, 12, 9))
    assert _window(with_live_window(_order(), [yard, stale_final])) == (SEVEN, SEVEN)


def test_a_yard_leg_is_not_the_delivery_when_the_final_leg_is_missing_from_the_feed():
    """Shape of 0350786: the feed stops at a yard in the consignee's own city."""
    order, yard = _order(), _leg(movement_id="573729")
    moves = [{"movement_id": "573729"}, {"movement_id": "573730"}]
    assert _window(with_live_window(order, [yard], moves)) == (SEVEN, SEVEN)
    assert _window(with_live_window(order, [yard], moves[:1])) == (FIVE_PM, FIVE_PM)
    card = _in_progress(order, {"augie": {"0356089": [yard]}, "movements": {"0356089": moves}})
    assert card.del_sched_late == SEVEN


ONE_AM, ONE_PM = datetime(2026, 12, 10, 1), datetime(2026, 12, 10, 13)
PUSHED = dict(leg_origin_city="WACO", leg_origin_state="TX", leg_pu_early=ONE_PM, leg_pu_late=ONE_PM)


def _pickup(order: dict) -> tuple:
    return order["pu_sched_early"], order["pu_sched_late"]


def test_a_pushed_pickup_moves_with_its_delivery():
    """0356086: pickup 01:00 → 13:00 and delivery 11:00 → 23:00 in one McLeod change."""
    order = _order(status="A", pu_sched_early=ONE_AM, pu_sched_late=ONE_AM, pu_in=None, pu_out=None)
    by_key, _ = cards.assign([order], {"augie": {"0356089": [_leg(**PUSHED)]}}, NOW)
    card = by_key["pca-donna"].scheduled[0]
    assert (card.pu_sched_early, card.pu_sched_late) == (ONE_PM, ONE_PM)
    assert card.del_sched_late == FIVE_PM and card.sort_key == ONE_PM
    # Pushed to tomorrow: "nothing from future" must see the new date.
    tomorrow = datetime(2026, 12, 11, 8)
    later = _leg(**{**PUSHED, "leg_pu_early": tomorrow, "leg_pu_late": tomorrow})
    by_key, _ = cards.assign([order], {"augie": {"0356089": [later]}}, NOW)
    assert by_key["pca-donna"].scheduled == ()


def test_the_pickup_comes_from_the_first_leg_only():
    order = _order()
    first = _leg(movement_id="99999", leg_dest_city="PHARR", **PUSHED)
    second = _leg(movement_id="100000", leg_origin_city="PHARR", leg_origin_state="TX",
                  leg_pu_early=SEVEN, leg_pu_late=SEVEN)
    got = with_live_window(order, [second, first])
    assert _pickup(got) == (ONE_PM, ONE_PM) and _window(got) == (FIVE_PM, FIVE_PM)
    old = _pickup(order)
    assert _pickup(with_live_window(order, [second])) == old
    assert _pickup(with_live_window(order, [_leg(**PUSHED)], [{"movement_id": "1"}])) == old
    assert _pickup(with_live_window(order, [_leg(**{**PUSHED, "leg_pu_late": None})])) == old
    stale = {**first, "live_at": datetime(2026, 12, 10, 7)}
    got = with_live_window(order, [stale, second])  # each end is judged by its own leg
    assert _pickup(got) == old and _window(got) == (FIVE_PM, FIVE_PM)


def test_a_missing_early_edge_takes_the_late_one_only():
    got = with_live_window(_order(), [_leg(leg_sched_early=None)])
    assert _window(got) == (None, FIVE_PM)


def test_a_withdrawn_appointment_falls_back_to_the_previous_comment():
    rows = [_c(LOADED, 3, 49, "LOADSHIP"), _c(CONFIRMED, 3, 50), _c(UNCONFIRMED, 8, 13, "APPTUNCM")]
    # Even while both window sources still say 07:00.
    assert cards.current_comment(rows, _order())["comment"] == LOADED
    assert cards.current_comment(rows[1:], _order()) is None  # never the "unconfirmed" text


def test_an_appointment_that_no_longer_matches_the_window_is_not_quoted():
    rows = [_c(LOADED, 3, 49, "LOADSHIP"), _c(CONFIRMED, 3, 50)]
    moved = _order(del_sched_early=FIVE_PM, del_sched_late=FIVE_PM)
    assert cards.current_comment(rows, moved)["comment"] == LOADED
    assert cards.current_comment(rows, _order())["comment"] == CONFIRMED


def test_a_reconfirmed_appointment_and_other_stops_stay():
    again = CONFIRMED.replace("0700", "1700")
    rows = [_c(CONFIRMED, 3, 50), _c(UNCONFIRMED, 8, 13, "APPTUNCM"), _c(again, 9, 0)]
    moved = _order(del_sched_early=FIVE_PM, del_sched_late=FIVE_PM)
    assert cards.current_comment(rows, moved)["comment"] == again
    # A pickup or yard appointment is not compared with the delivery window…
    yard = "Appointment confirmed at EC Logistics, PHARR, TX for 12/12/26 0900 to 12/12/26 2000."
    assert cards.current_comment([_c(yard, 5, 0)], _order())["comment"] == yard
    # …nor withdrawn by another stop, but its own withdrawal counts (4-digit years too).
    assert cards.current_comment([_c(yard, 5, 0), _c(UNCONFIRMED, 8, 13, "APPTUNCM")], _order())
    same_hours = "Appointment unconfirmed at [ACGGLATX, LAREDO, TX] for [12/12/26 0900] to [12/12/26 2000]"
    assert cards.current_comment([_c(yard, 5, 0), _c(same_hours, 8, 13, "APPTUNCM")], _order())
    own = "Appointment unconfirmed at [ECLOPHTX, PHARR, TX] for [12/12/2026 0900] to [12/12/2026 2000]"
    assert cards.current_comment([_c(yard, 5, 0), _c(own, 8, 13, "APPTUNCM")], _order()) is None


def test_four_digit_years_are_read_like_two_digit_ones():
    text = "Empty at consignee EC Logistics, PHARR, TX at 12/09/2026 1700."
    assert cards.customer_comment(text, "WOORI") == (
        "At EC Logistics, PHARR, TX for customs clearance since 12/09/2026 @ 05:00 PM.")
    assert cards.parse_mcleod_time("12/09/2026", "17", "00") == datetime(2026, 12, 9, 17)
    assert cards.parse_mcleod_time("12/09/26", "17", "00") == datetime(2026, 12, 9, 17)


def test_the_statements_read_what_the_rules_need():
    assert "w.updated_dt" in data.ORDERS_SQL and "AS windows_at" in data.ORDERS_SQL
    assert "r.origin_sche_arrive_early" in data.AUGIE_SQL and "r.origin_sche_arrive_late" in data.AUGIE_SQL
    assert "r.destin_sche_arrieve_early" in data.AUGIE_SQL and "AS live_at" in data.AUGIE_SQL
    assert data.WITHDRAWN_TYPE == "APPTUNCM" and data.WITHDRAWN_TYPE not in data.SAFE_COMMENT_TYPES
    assert config.BILL_TO == "CENTRATX"
