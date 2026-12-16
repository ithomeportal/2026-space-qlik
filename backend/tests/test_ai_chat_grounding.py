"""Number checks on the assistant's final answer (services/ai_chat_grounding.py).

2026-12-03: the CEO got an invented table of PCA plants and "CTC 1 load, $1,000" from a
turn that read no report. These pin the pure part: which tokens are business figures,
which are not (dates, years, list numbers, report ids), and when a figure is supported.
"""

from __future__ import annotations

import pytest

from app.services import ai_chat_grounding as g


def _kinds(text):
    return [(f.kind, str(f.value)) for f in g.extract_figures(text)]


@pytest.mark.parametrize("text,expected", [
    ("Profit was $73,483.", [("money", "73483")]),
    ("a loss of -$6,061.25", [("money", "6061.25")]),
    ("about $1.53M in, $250K out", [("money", "1530000.00"), ("money", "250000")]),
    ("$2.39 million", [("money", "2390000.00")]),
    ("Margin: **15.28%**", [("pct", "15.28")]),
    ("332 loads for 18 plants", [("count", "332"), ("count", "18")]),
    ("Loads: **151**", [("count", "151")]),
    ("PCA WACO | 149 | $19,998 | 13.13%", [("count", "149"), ("money", "19998"), ("pct", "13.13")]),
    ("| Loads | 636 | 593 |", [("count", "636"), ("count", "593")]),
    ("1,339 moved", [("count", "1339")]),
    ("fueron 332 cargas y 20 embarques", [("count", "332"), ("count", "20")]),
])
def test_business_figures_are_extracted(text, expected):
    assert _kinds(text) == expected


@pytest.mark.parametrize("text", [
    "November 2026 (Nov 1–30, all divisions)",
    "Nov 1-30, 2026 and 11/30/2026 and 2026-11-01 → 2026-11-30",
    "Data as of close of 2026-12-05 at 08:30",
    "1. First item\n2) Second item",
    "TEAM3 and TM1 and T2 in §96, report budget-followup-2026",
    "the last 12 business days, closed at yesterday",
    "DFW is the TEAM-DFW load margin at 100%",
    "load id 1234567",
    "**Hello** there",
    "",
])
def test_non_figures_are_ignored(text):
    assert _kinds(text) == []


# ---------------------------------------------------------------- the gate


def test_new_figures_without_a_read_are_ungrounded():
    answer = "PCA WACO: 151 loads, $21,630, 14.85%"
    assert g.has_new_figures(answer, ["List each plant with load count"])


def test_verbatim_repeats_from_history_or_the_user_are_allowed():
    history = ["PCA: 332 loads, $73,483, margin 15.28%", "tell Juan we owe 1200 and 2 trucks are late"]
    assert not g.has_new_figures("PCA moved **332 loads** for $73,483 (15.28%).", history)
    assert not g.has_new_figures("Juan, we owe $1,200 and 2 trucks are late.", history)


def test_a_rounded_or_derived_figure_is_not_a_verbatim_repeat():
    history = ["PCA revenue $480,743 profit $73,469; CTC revenue $450,715 profit $100,962"]
    assert g.has_new_figures("Combined margin is 18.73%", history)
    assert g.has_new_figures("PCA profit was $73,470", history)


def test_a_small_bare_number_does_not_license_a_count():
    assert g.has_new_figures("There are 2 loads.", ["shipments over 2 days from delivery"])


def test_definitions_need_no_tool():
    text = ("AVG per day is the average profit per business day over the last 12 Mon-Sat business "
            "days. DFW counts at 100%. Operational gross profit = revenue - carrier pay.")
    assert not g.has_new_figures(text, ["what is AVG per day?"])


# ---------------------------------------------------------------- the number check


RESULT = {"report": "ceo-executive", "result": {"data": {
    "total": {"loads": 332, "revenue": 480743.4, "profit": 73469.2, "margin_pct": 15.2824},
    "share": 0.4213, "collected": "1531743.19",
    "rows": [{"customer": "A", "loads": 1}, {"customer": "B", "loads": 0}, {"customer": "C", "loads": 3}]}}}


@pytest.mark.parametrize("answer", [
    "332 loads, $480,743 revenue, $73,469 profit, 15.28% margin",
    "15.3% margin", "about 15%", "~$1.53M collected", "$1,531,743.19", "$480.7K revenue",
    "42.1% share",            # a fraction in the payload, a percent in the answer
    "3 customers",            # the length of a list
    "0 loads",                # nothing found
    "Nov 1-30, 2026; 1. first",
])
def test_supported_figures(answer):
    assert g.unsupported_figures(answer, [RESULT], []) == []


def test_unsupported_figures_are_listed_once_as_written():
    out = g.unsupported_figures("CTC: 17 loads, $1,000 and again $1,000; 22.4%", [RESULT], [])
    assert out == ["17", "$1,000", "22.4%"]


def test_history_and_the_user_message_support_a_figure():
    assert g.unsupported_figures("CTC made $100,962", [RESULT], ["CTC $100,962 last time"]) == []


def test_numbers_inside_result_text_count():
    assert g.unsupported_figures("the goal is $5,000", [{"note": "goal $5,000 per week"}], []) == []


# ---------------------------------------------------------------- which report was used


def test_reports_are_attributed_by_the_figures_they_support():
    records = [
        (frozenset({"ceo-cockpit"}), {"tiles": [{"value": 999111}]}),
        (frozenset({"ceo-executive"}), RESULT),
    ]
    assert g.attribute("332 loads and $73,469", records) == ["ceo-executive"]


def test_a_second_report_is_listed_when_it_supports_something_else():
    records = [
        (frozenset({"hd-spot"}), {"profit": 1200}),
        (frozenset({"ceo-executive"}), RESULT),
    ]
    assert g.attribute("332 loads, $73,469, 15.28%; spot $1,200", records) == ["ceo-executive", "hd-spot"]


def test_an_answer_without_matchable_figures_attributes_nothing():
    assert g.attribute("There is no data.", [(frozenset({"a"}), RESULT)]) == []


# ---------------------------------------------------------------- length cut


def test_a_cut_answer_drops_the_partial_line_and_says_so():
    out = g.mark_cut("**Plants**\nA | $1,000\nB | $2,0")
    assert "$2,0" not in out and "A | $1,000" in out and "cut" in out.lower()


def test_a_cut_single_line_drops_the_partial_word():
    out = g.mark_cut("Profit was $73,4")
    assert "$73,4" not in out and out.startswith("Profit was")


@pytest.mark.parametrize("message,expected", [
    ("say it shorter", True), ("translate that to Spanish", True), ("redacta un correo", True),
    ("summarize that", True), ("summarize September", False), ("summarize PCA", False),
    ("make it shorter for last month", False), ("and in September?", False), ("what is the total including CTC", False), ("", False),
])
def test_only_a_rewording_request_may_repeat_earlier_figures(message, expected):
    assert g.is_rewording(message) is expected
