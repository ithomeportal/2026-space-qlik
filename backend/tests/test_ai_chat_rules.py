"""Standing rules: deterministic detection and commands (services/ai_chat_rules.py).

The CEO wrote "always remember to include CTC ..." and the model answered "Noted for
future" — nothing was stored. Detection is code, so a confirmation is only ever printed
for a row that exists.
"""

from __future__ import annotations

import pytest

from app.services import ai_chat_rules as r

CEO = ("always remember to include central Texas corrugated (CTC) when asking for the entire PCA "
       "numbers what is the total margin % including for all PCA including CTC")


@pytest.mark.parametrize("message,rule", [
    (CEO, "always remember to include central Texas corrugated (CTC) when asking for the entire PCA numbers"),
    (CEO.replace("numbers what", "numbers\n \nwhat"),
     "always remember to include central Texas corrugated (CTC) when asking for the entire PCA numbers"),
    ("Please consider central texas corrugated as a PCA plant", "consider central texas corrugated as a PCA plant"),
    ("total profit in November? List each plant, Please consider central texas corrugated as a PCA plant",
     "consider central texas corrugated as a PCA plant"),
    ("From now on show margin with two decimals. How many loads did we move?",
     "From now on show margin with two decimals"),
    ("remember CTC is a PCA plant", "remember CTC is a PCA plant"),
    ("remember to include CTC, and how many loads?", "remember to include CTC"),
    ("remember that GM includes Ryder", "remember that GM includes Ryder"),
    ("for future questions, split CORP and DFW", "for future questions, split CORP and DFW"),
    ("show totals first from now on", "show totals first from now on"),
    ("From now on show me totals first", "From now on show me totals first"),
    ("going forward, split CORP and DFW", "going forward, split CORP and DFW"),
    ("siempre incluye CTC en los números de PCA ¿cuál es el margen total?",
     "siempre incluye CTC en los números de PCA"),
    ("recuerda que GM incluye Ryder", "recuerda que GM incluye Ryder"),
    ("de ahora en adelante muestra CORP y DFW por separado, dame la utilidad de ayer",
     "de ahora en adelante muestra CORP y DFW por separado"),
    ("Considera Central Texas Corrugated como una planta de PCA",
     "Considera Central Texas Corrugated como una planta de PCA"),
])
def test_rules_are_detected_and_cut_where_the_question_starts(message, rule):
    assert r.detect_rule(message) == rule


@pytest.mark.parametrize("message", [
    "do we always lose money?",
    "do we always lose money on PCA",
    "why do we always include CTC",
    "we always lose money on spot",
    "remember the PCA numbers?",
    "do you remember what I asked",
    "remember when we lost GM",
    "is Central Texas considered as a PCA plant?",
    "can you consider CTC as a PCA plant?",
    "what do we expect from now on?",
    "Show me the cash flow going forward",
    "List expected collections going forward",
    "Going forward 3 months, what is the cash flow?",
    "for future reference, what is NOI",
    "From now on what is the cash need",
    "consider loads as of yesterday",
    "count PCA loads as of yesterday",
    "count loads marked as delivered",
    "Going forward 30 days what are the bookings",
    "for future loads, how many are covered?",
    "¿siempre perdemos dinero?",
    "siempre perdemos dinero en spot",
    "¿recuerdas el total?",
    "how many loads did we move in November",
    "now compare all PCA to home Depot and general motors (GM)  include Ryder in general motors",
    "remember the PCA numbers",
    "consider it as done",
    "treat this as urgent please",
    "never mind, show me PCA",
    "can you always include CTC?",
    "always",
    "",
])
def test_questions_and_statements_are_not_rules(message):
    assert r.detect_rule(message) is None


@pytest.mark.parametrize("message,command", [
    ("my rules", ("list", None)), (" My Rules. ", ("list", None)), ("mis reglas", ("list", None)),
    ("forget rule 3", ("forget", 3)), ("Forget rule #12", ("forget", 12)),
    ("olvida la regla 2", ("forget", 2)),
    ("what are my rules for PCA", None), ("forget rule", None), ("forget rule three", None),
    ("forget rule 99999999999", None), ("please forget rule 3 and show PCA", None),
])
def test_commands_are_exact_messages_only(message, command):
    assert r.parse_command(message) == command


def test_rule_text_is_one_clean_line():
    assert r.detect_rule("always include\x00  CTC\tin PCA") == "always include CTC in PCA"


def test_prompt_block_numbers_the_rules_and_limits_their_power():
    block = r.prompt_block([r.Rule(2, "always include CTC"), r.Rule(5, "show totals first")])
    assert "#2: always include CTC" in block and "#5: show totals first" in block
    low = block.lower()
    assert "never override" in low and "permissions" in low and "definitions" in low
    assert r.prompt_block([]) == ""


def test_confirmation_names_the_real_number():
    text = r.saved_note(4)
    assert text == ("📌 Saved as your rule #4. Type **my rules** to see them, "
                    "**forget rule 4** to delete.")


def test_list_text():
    assert "no saved rules" in r.list_text([]).lower()
    assert "#2" in r.list_text([r.Rule(2, "always include CTC")])


def test_a_line_of_dashes_does_not_freeze_the_server():
    """A nested quantifier took 32 s on 26 dashes and blocked every user of the process."""
    import time

    started = time.perf_counter()
    r.detect_rule("always show totals " + "-" * 1970 + " x")
    assert time.perf_counter() - started < 1
