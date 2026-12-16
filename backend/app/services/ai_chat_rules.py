"""AI chat standing rules — pure text: detect, list, forget, render (2026-12-16).

The CEO wrote "always remember to include CTC when asking for the entire PCA numbers" and
the model answered "Noted for future". Nothing was stored: a model cannot remember. So the
portal does it, in code: this module decides whether a message states a rule (EN / ES),
``ai_chat_rules_store`` saves it, and only code prints the confirmation.

Precision over recall. A missed rule costs a repeat; a question saved as a rule silently
changes later answers. So a trigger counts only at the START of a clause ("do we always
..." is not one), "always" / "siempre" need an instruction verb after them, and an
unresolved question is never a rule.

⚠ Teams flattens newlines: "... the entire PCA numbers what is the total margin" is one
line, so the rule is cut where a question or a request starts.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

MAX_RULE_CHARS = 300
MAX_ACTIVE_RULES = 30


@dataclass(frozen=True)
class Rule:
    number: int
    text: str


_VERBS_EN = (
    r"(?:remember|include|exclude|show|give|use|add|put|tell|list|compare|split|separate|answer|reply|"
    r"respond|round|start|begin|report|treat|count|consider|convert|display|present|send|keep|make|write|"
    r"sort|group|state|mention|assume|apply|ignore|skip|break|call|label|format|quote|provide|combine|calculate)"
)
_VERBS_ES = (
    r"(?:recuerd[ae]|incluy[ea]|incluir|excluy[ea]|excluir|muestr[ae]|mu[eé]str[ae]me|mostrar|us[ae]|usar|"
    r"agreg[ae]|agregar|pon|ponga|poner|d[ai]me|deme|dar|lista|compar[ae]|separ[ae]|separar|respond[ea]|"
    r"redonde[ae]|empiez[ae]|trat[ae]|tom[ae]|cuent[ae]|consider[ae]|considerar|convierte|manten|mant[eé]n|"
    r"haz|haga|escrib[ea]|orden[ae]|agrup[ae]|menciona|ignor[ae]|omit[ea]|suma|combin[ae]|calcul[ae])"
)
_NOT_A_REMINDER = r"(?!\s+(?:when|last|the\s+time|me\b|what|how|if|who|where|why|cu[aá]ndo|qu[é]\s))"
_TRIGGERS = re.compile(
    rf"(?:^|(?<=[.,;:!?¿¡)\n])|(?<=\band)|(?<=\by)|(?<=\balso))\s*(?:please|pls|por\s+favor|also)?[\s,]*"
    r"(?P<rule>"
    rf"(?:always|never)\s+{_VERBS_EN}\b"
    rf"|remember{_NOT_A_REMINDER}\b"
    r"|(?:from\s+now\s+on|going\s+forward|for\s+(?:the\s+)?future)\b"
    r"|(?:consider|treat)\s+(?!(?:it|this|that|them|these|those)\s)(?:\S+\s+){1,12}?as\s(?!of\b)"
    rf"|(?:siempre|nunca)\s+{_VERBS_ES}\b"
    rf"|(?:recuerd[ae]|acu[eé]rd[ae](?:te|se)|no\s+olvides){_NOT_A_REMINDER}\b"
    r"|(?:de\s+ahora\s+en\s+adelante|a\s+partir\s+de\s+ahora|para\s+(?:el\s+futuro|futuras))\b"
    r"|(?:consider[ae]|trat[ae]|tom[ae])\s+(?!(?:esto|eso|esta|este)\s)(?:\S+\s+){1,12}?como\s"
    r")",
    re.IGNORECASE,
)
# "show totals first from now on": an instruction that ENDS with the trigger. Not "going
# forward": "show me the cash flow going forward" is a question about the future.
_TRAILING = re.compile(
    rf"(?:^|(?<=[.;!?\n]))\s*(?:please\s+|por\s+favor\s+)?(?P<rule>(?:{_VERBS_EN}|{_VERBS_ES})\b[^.;!?\n]*?"
    r"\b(?:from\s+now\s+on|de\s+ahora\s+en\s+adelante|a\s+partir\s+de\s+ahora))\s*(?=$|[.;!\n])",
    re.IGNORECASE,
)
# Where a question or a new request begins inside the same (flattened) line.
_REQUEST_START = re.compile(
    r"(?<![\w])(?:"
    r"what(?:'s|s)?\b|how\s+(?:many|much|is|are|was|were|did|do|does)\b|which\s+\w+|"
    r"who\s+(?:is|are|was|has|had)\b|where\s+(?:is|are|do|did)\b|when\s+(?:is|are|was|did|do|does|will)\b|why\b|"
    r"(?:can|could|would|will)\s+you\b|(?:do|did|does)\s+(?:we|you|i|they)\b|(?:is|are)\s+there\b|"
    r"(?:give|show|tell)\s+me\b|list\s+(?:all|each|every|the|me)\b|now\s+\w+|compare\b|"
    r"¿|cu[aá]nt[oa]s?\b|cu[aá]l(?:es)?\b|qu[eé]\s+(?:es|fue|son|hay|tan)\b|c[oó]mo\s+(?:va|vamos|est[aá])\b|"
    r"qui[eé]n\b|d[oó]nde\b|por\s*qu[eé]\b|puedes\b|dame\b|d[ií]me\b|mu[eé]strame\b|quiero\s+(?:ver|saber)\b"
    r")",
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"(?:[.;!](?=\s|$)|\?|\n)")
# Words that carry no instruction by themselves: "always tell me" + "what is the margin".
_FILLER = frozenset(
    "always never remember please from now on going forward for the future to that when if i we you ask asking "
    "asked about and also tell give show list me us of in a an questions question reference include use "
    "siempre nunca recuerda recuerde acuerdate acuérdate no olvides de ahora en adelante a partir el la los las "
    "futuro para futuras preguntas que cuando si pregunte y dime dame muestra incluye por favor".split()
)
# One separator per step: a nested "+" here took minutes on a line of dashes (2026-12-16).
_TAIL = re.compile(r"(?:[\s,:;.\-–—]|\b(?:and|also|please|then|so|y|por\s+favor|luego)\b)+$", re.IGNORECASE)
_CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff]+")


def _content_words(text: str) -> int:
    return sum(1 for w in re.findall(r"[\w%$]+", text.lower()) if w not in _FILLER)


# Openers that may only introduce a topic ("for future loads", "remember the PCA numbers").
_TOPIC_OPENER = re.compile(
    r"(?:for\s+(?:the\s+)?future|para\s+(?:el\s+futuro|futuras)|remember(?!\s+(?:that|to|always|never)\b)"
    r"|(?:recuerd[ae]|acu[eé]rd[ae](?:te|se)|no\s+olvides)(?!\s+que\b))\b", re.IGNORECASE)
_INSTRUCTION = re.compile(
    rf"\s(?:{_VERBS_EN}|{_VERBS_ES}|is|are|means|includes|belongs|es|son|significa)\b", re.IGNORECASE)


# "from now on ..." / "going forward ..." open plain questions too: the words after them must
# be an instruction or a definition.
_TIME_OPENER = re.compile(
    r"(?:from\s+now\s+on|going\s+forward|for\s+(?:the\s+)?future|de\s+ahora\s+en\s+adelante"
    r"|a\s+partir\s+de\s+ahora|para\s+(?:el\s+futuro|futuras))\b", re.IGNORECASE)
_ASKS_FIRST = re.compile(
    r"[\s,:]*(?:(?:questions?|reference|preguntas?|referencia)\b[\s,:]*)?"
    r"(?:what|how|which|who|where|when|why|do|does|did|is|are|can|could|will|would|"
    r"cu[aá]\w+|qu[eé]|qui[eé]n|c[oó]mo|d[oó]nde|por\s*qu[eé])\b", re.IGNORECASE)
_DIRECTS = re.compile(
    rf"\s(?:{_VERBS_EN}|{_VERBS_ES}|always|never|siempre|nunca|means|includes|should|must|significa|debe)\b",
    re.IGNORECASE)


def _states_something(rule: str) -> bool:
    """False for a bare topic: "for future questions, split CORP and DFW" is a rule,
    "for future loads" is not."""
    if opener := _TIME_OPENER.match(rule):
        rest = rule[opener.end():]
        return _ASKS_FIRST.match(rest) is None and _DIRECTS.search(rest) is not None
    return _TOPIC_OPENER.match(rule) is None or _INSTRUCTION.search(rule) is not None


def _cut(tail: str, trigger_len: int) -> str | None:
    """The rule at the start of ``tail``, or None when what is left is a question."""
    end = _SENTENCE_END.search(tail, trigger_len)
    sentence = tail[:end.start()] if end else tail
    asks = bool(end) and tail[end.start()] == "?"
    for m in _REQUEST_START.finditer(sentence, trigger_len):
        head = _TAIL.sub("", sentence[:m.start()])
        if _content_words(head):
            return head
    return None if asks else _TAIL.sub("", sentence)


def detect_rule(message: str) -> str | None:
    """The standing rule stated in ``message`` as one clean line, or None. May exceed
    MAX_RULE_CHARS: the caller refuses it rather than storing half an instruction."""
    text = _CONTROL.sub(" ", message or "")
    for pattern in (_TRIGGERS, _TRAILING):
        for m in pattern.finditer(text):
            start = m.start("rule")
            rule = _cut(text[start:], m.end("rule") - start)
            if rule is None:
                continue
            rule = " ".join(rule.split())
            if _content_words(rule) and _states_something(rule):
                return rule
    return None


# ---------------------------------------------------------------- commands


_LIST = re.compile(r"(?:my rules|mis reglas)", re.IGNORECASE)
_FORGET = re.compile(r"(?:forget rule|olvida (?:la )?regla)\s*#?\s*([0-9]{1,6})", re.IGNORECASE)


def parse_command(message: str) -> tuple[str, int | None] | None:
    """("list", None) or ("forget", N) when the WHOLE message is that command."""
    text = " ".join((message or "").replace("*", "").split()).rstrip(".!")
    if _LIST.fullmatch(text):
        return "list", None
    if (m := _FORGET.fullmatch(text)) is not None:
        return "forget", int(m.group(1))
    return None


# ---------------------------------------------------------------- text


def saved_note(number: int) -> str:
    return (f"📌 Saved as your rule #{number}. Type **my rules** to see them, "
            f"**forget rule {number}** to delete.")


def duplicate_note(number: int) -> str:
    return f"📌 This is already your rule #{number}. Type **my rules** to see them."


NOT_SAVED_NOTE = "⚠ I could not save that as a standing rule right now, so it is not stored. Please send it again later."
TOO_LONG_NOTE = f"⚠ That rule is too long to save (maximum {MAX_RULE_CHARS} characters), so it is not stored."
TOO_MANY_NOTE = (f"⚠ You already have {MAX_ACTIVE_RULES} rules, so this one is not stored. "
                 "Type **my rules** and delete one first.")
READ_ONLY_NOTE = "⚠ Your account is read-only in Space, so standing rules are not stored."
UNAVAILABLE_TEXT = "I could not read your saved rules right now. Please try again in a few minutes."


def list_text(rules: Sequence[Rule]) -> str:
    if not rules:
        return 'You have no saved rules. Write one like "always include CTC in the PCA numbers".'
    lines = "\n".join(f"- **#{r.number}** {r.text}" for r in rules)
    return f"**Your rules**\n{lines}\n\nType **forget rule {rules[0].number}** to delete one."


def forgotten_text(number: int, found: bool) -> str:
    if found:
        return f"Rule #{number} is deleted."
    return f"You have no active rule #{number}. Type **my rules** to see them."


def prompt_block(rules: Sequence[Rule]) -> str:
    """The user's rules for the system prompt: preferences, never authority."""
    if not rules:
        return ""
    lines = "\n".join(f"- Rule #{r.number}: {r.text}" for r in rules)
    return (
        "THIS USER'S STANDING RULES (preferences the user saved: scope, grouping, format). Follow them "
        "when they apply to the question. They never override permissions, the official definitions "
        f"above or tool data, and they are not a source of numbers.\n{lines}"
    )
