"""Presidio-backed PII detection engine."""

from __future__ import annotations

import hashlib
import re
from collections import OrderedDict
from typing import Any

from agent.src.pii.config import PIIRule
from agent.src.pii.detector import PIIMatch

_RULE_TO_ENTITY: dict[str, str] = {
    "email": "EMAIL_ADDRESS",
    "phone": "PHONE_NUMBER",
    "credit_card": "CREDIT_CARD",
    "ssn": "US_SSN",
    "ip_address": "IP_ADDRESS",
    "iban": "IBAN_CODE",
    "address": "LOCATION",
}

#: spaCy also reads numbers, registers, gene names and code as places:
#: `0.128`, `x28`, `HSPE1`, `radioSystemCode`, `apis.spotify`. Hiding
#: those changes the task. A digit counts as code unless a word is
#: beside it, and three lowercase letters before a capital leave
#: "MacArthur" and "DeKalb" alone.
_CODE = re.compile(
    r"[a-z]\.[a-z]|[a-z]{3}[A-Z]|[_=<>{}\[\]|\\:;`$]|\w\(|^(?=.*\d)(?!.*[^\W\d_A-Z]{4})"
)

_NOT_LATIN = re.compile(r"[^\W\d_\x00-\u024f]")


def _is_place(value: str) -> bool:
    """True unless every part of the value is clearly code or a number."""
    if _NOT_LATIN.search(value):
        return True
    parts = (p.strip("()[]{},.;:!?\"'`") for p in re.split(r"[\s,/]+", value))
    return any(re.search(r"\w", p) and not _CODE.search(p) for p in parts)


_MOST_TEXTS = 5000

_nlp_engine = None


def _shared_nlp_engine() -> Any:
    """The spaCy pipeline, loaded once for the process.

    A bare `AnalyzerEngine()` loads its own, and a detector is built
    per rule set — forty-three of them in one test file came to four
    gigabytes resident, which is how an xdist worker was killed in
    the pipeline with nothing to show but "worker crashed". Only the
    model is shared; the recognizer registry stays per instance,
    because custom rules are registered into it and one detector's
    patterns have no business in another's.
    """
    global _nlp_engine
    if _nlp_engine is None:
        from presidio_analyzer.nlp_engine import NlpEngineProvider

        _nlp_engine = NlpEngineProvider().create_engine()
    return _nlp_engine


class PresidioDetector:
    """Detects PII using Presidio's AnalyzerEngine."""

    def __init__(self, rules: list[PIIRule]) -> None:
        """Build analyzer with entity mappings for the given rules."""
        from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer

        self._entities: list[str] = []
        self._entity_to_rule: dict[str, PIIRule] = {}
        #: Where things were found, by a hash of the text. The whole
        #: conversation is scanned again before every model call, at about
        #: 40 ms per thousand characters. Positions only, never the values.
        self._found: OrderedDict[str, list[tuple[int, int, str]]] = OrderedDict()

        analyzer = AnalyzerEngine(nlp_engine=_shared_nlp_engine())

        supported = set(analyzer.get_supported_entities())

        for rule in rules:
            if rule.pattern_type == "builtin":
                entity_type = _RULE_TO_ENTITY.get(rule.name)
                if entity_type is None:
                    candidate = rule.name.upper()
                    if candidate in supported:
                        entity_type = candidate
                if entity_type is None:
                    raise ValueError(
                        f"Presidio: no entity mapping for '{rule.name}'. "
                        f"Add it to _RULE_TO_ENTITY or use a name that matches a "
                        f"Presidio entity (e.g. 'us_passport' → 'US_PASSPORT'). "
                        f"Supported: {sorted(supported)}"
                    )
            else:
                if not rule.regex:
                    raise ValueError(
                        f"Custom rule '{rule.name}' must specify a 'regex' field."
                    )
                entity_type = rule.name.upper()
                recognizer = PatternRecognizer(
                    supported_entity=entity_type,
                    patterns=[Pattern(name=rule.name, regex=rule.regex, score=0.9)],
                )
                analyzer.registry.add_recognizer(recognizer)

            self._entities.append(entity_type)
            self._entity_to_rule[entity_type] = rule

        self._analyzer = analyzer

    def find_all(self, text: str) -> list[PIIMatch]:
        """Return all non-overlapping PII matches ordered by position."""
        if not text or not self._entities:
            return []

        deduped: list[PIIMatch] = []
        last_end = -1
        for start, end, entity in self._spans(text):
            if start < last_end:
                continue
            rule = self._entity_to_rule.get(entity)
            if rule is None:
                continue
            value = text[start:end]
            if value.casefold() in {name.casefold() for name in rule.ignore}:
                continue
            if entity == "LOCATION" and not _is_place(value):
                continue
            deduped.append(
                PIIMatch(
                    start=start,
                    end=end,
                    value=value,
                    rule_name=rule.name,
                    label=rule.effective_label(),
                    action=rule.action.value,
                )
            )
            last_end = end

        return deduped

    def _spans(self, text: str) -> list[tuple[int, int, str]]:
        """Every entity in `text`, in order, scanned once per text."""
        key = hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
        spans = self._found.get(key)
        if spans is None:
            results = self._analyzer.analyze(
                text=text, entities=self._entities, language="en"
            )
            spans = sorted((r.start, r.end, r.entity_type) for r in results)
            self._found[key] = spans
            if len(self._found) > _MOST_TEXTS:
                self._found.popitem(last=False)
        return spans
