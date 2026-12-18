from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

# Deterministic regex fallback when optional Presidio + spaCy models are not installed.
_PII_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    ("US_SSN", re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "<US_SSN>"),
    ("CREDIT_CARD", re.compile(r"\b(?:\d[ -]*?){13,16}\b"), "<CREDIT_CARD>"),
    ("EMAIL_ADDRESS", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "<EMAIL_ADDRESS>"),
    ("PHONE_NUMBER", re.compile(r"\b(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}\b"), "<PHONE_NUMBER>"),
]


class PIIGuard:
    """Presidio-backed PII masking with deterministic regex fallback."""

    def __init__(self, *, enable_presidio: bool = True) -> None:
        self._analyzer = None
        self._anonymizer = None
        if enable_presidio:
            try:
                from presidio_analyzer import AnalyzerEngine  # type: ignore[import-not-found]
                from presidio_anonymizer import AnonymizerEngine  # type: ignore[import-not-found]

                self._analyzer = AnalyzerEngine()
                self._anonymizer = AnonymizerEngine()
            except Exception as exc:
                logger.info("Presidio not active (%s); using deterministic regex PII guard.", exc)

    def mask(self, text: str) -> tuple[str, list[str]]:
        if not text:
            return text, []

        if self._analyzer is not None and self._anonymizer is not None:
            try:
                results = self._analyzer.analyze(
                    text=text,
                    entities=["CREDIT_CARD", "EMAIL_ADDRESS", "PHONE_NUMBER", "US_SSN"],
                    language="en",
                )
                if results:
                    anonymized = self._anonymizer.anonymize(text=text, analyzer_results=results)
                    entities = sorted({r.entity_type for r in results})
                    return anonymized.text, entities
                return text, []
            except Exception as exc:
                logger.warning("Presidio execution failed (%s); falling back to regex.", exc)

        masked = text
        found: list[str] = []
        for label, pattern, replacement in _PII_PATTERNS:
            if pattern.search(masked):
                masked = pattern.sub(replacement, masked)
                found.append(label)
        return masked, found


_default_guard: PIIGuard | None = None


def mask_pii(text: str, *, enable_presidio: bool = True) -> tuple[str, list[str]]:
    global _default_guard
    if _default_guard is None:
        _default_guard = PIIGuard(enable_presidio=enable_presidio)
    return _default_guard.mask(text)
