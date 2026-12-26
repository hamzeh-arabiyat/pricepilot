"""Check that every number in generated text appears in the data the model was given.

This catches invented or miscalculated figures. It cannot catch a real number used in the wrong
sentence, so answers still name their sources and recommendations still need human approval.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator

import numpy as np

_IGNORED = re.compile(
    r"\b[A-Z]{2,4}-\d{3,6}\b"  # SKUs
    r"|\b\d{4}-\d{2}-\d{2}\b"  # ISO dates
    r"|\b(?:January|February|March|April|May|June|July|August|September|October|November|"
    r"December)\s+\d{1,2}(?:,\s*\d{4})?"
    r"|\b\d+(?:st|nd|rd|th)\b"
    r"|\b90% (?:range|interval|confidence)|\b95% (?:range|interval|confidence)"
)
_NUMBER = re.compile(
    r"(?<![\w.%])([-+]?)\$?(\d[\d,]*(?:\.\d+)?)\s?(%|percent|k\b|K\b|M\b|million|thousand)?"
)
_MINUS = str.maketrans({"\u2212": "-", "\u2013": "-"})  # typographic minus and dash
_SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6}


def numbers_in_data(value: object) -> Iterator[float]:
    """Every number in nested tool output, including numbers inside text, and list lengths."""
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, int | float):
        yield float(value)
    elif isinstance(value, str):
        for match in _NUMBER.finditer(value.translate(_MINUS)):
            value_found = float(match.group(2).replace(",", ""))
            # Text such as "a cut of 5%" gives the size but not the sign, so both are possible.
            yield from {"-": (-value_found,), "+": (value_found,)}.get(
                match.group(1), (value_found, -value_found)
            )
    elif isinstance(value, dict):
        for item in value.values():
            yield from numbers_in_data(item)
    elif isinstance(value, list | tuple):
        yield float(len(value))
        for item in value:
            yield from numbers_in_data(item)


def unsupported_numbers(text: str, sources: Iterable[object]) -> list[str]:
    """Numbers in ``text`` that match no source value after rounding and % conversion.

    A number written with a sign must have that sign in the data. "Fell 5%" has none to check.
    """
    known = np.fromiter((n for s in sources for n in numbers_in_data(s)), dtype=float)
    missing = []
    for match in _NUMBER.finditer(_IGNORED.sub(" ", text.translate(_MINUS))):
        sign, digits, unit = match.group(1), match.group(2), (match.group(3) or "").lower()
        scale = _SCALE.get(unit, 1.0)
        value = float(digits.replace(",", "")) * scale
        decimals = len(digits.partition(".")[2])
        tolerance = 0.5 * 10.0**-decimals * scale * 1.02
        candidates = np.concatenate([known, known * 100]) if unit in ("%", "percent") else known
        candidates = {"-": -candidates, "+": candidates}.get(sign, np.abs(candidates))
        if not (np.abs(candidates - value) <= tolerance).any():
            missing.append(match.group(0).strip())
    return missing
