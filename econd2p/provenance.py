"""Numeric provenance guard for verdict-gated writing."""
from __future__ import annotations

import csv
import math
import re
from dataclasses import dataclass
from typing import Any

from .results import Verdict

# Match standalone numeric tokens only. Digits embedded in variable names such
# as r79 or version-like strings such as v1.2 are not empirical numbers and
# should not be sent through the results-provenance gate.
NUMBER = re.compile(r"(?<![A-Za-z_0-9.])[-+]?\d+(?:\.\d+)?(?![A-Za-z_0-9.])")


class ProvenanceError(ValueError):
    """Raised before writing when an empirical number has no results-row source."""


@dataclass(frozen=True)
class ProvenanceReport:
    source_values: int
    structured_values: int
    text_values: int


def _results_numbers(path: str) -> list[float]:
    values: list[float] = []
    with open(path, newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            for key, value in row.items():
                if key == "check" or value in (None, ""):
                    continue
                try:
                    number = float(value)
                except ValueError:
                    continue
                if math.isfinite(number):
                    values.append(number)
    if not values:
        raise ProvenanceError("results CSV contains no numeric source values")
    return values


def _nested_numbers(value: Any) -> list[float]:
    if isinstance(value, bool) or value is None:
        return []
    if isinstance(value, (int, float)):
        return [float(value)] if math.isfinite(float(value)) else []
    if isinstance(value, dict):
        return [number for item in value.values() for number in _nested_numbers(item)]
    if isinstance(value, (list, tuple)):
        return [number for item in value for number in _nested_numbers(item)]
    return []


def _verdict_numbers(verdict: Verdict) -> list[float]:
    values = [float(verdict.headline_coef)]
    for check in verdict.checks:
        values.extend(_nested_numbers(check.coef))
        values.extend(_nested_numbers(check.p))
        values.extend(_nested_numbers(check.extra))
    return values


def _close_to_source(value: float, sources: list[float]) -> bool:
    return any(math.isclose(value, source, rel_tol=1e-9, abs_tol=1e-12) for source in sources)


def _derived_sources(sources: list[float]) -> list[float]:
    derived = list(sources)
    derived.extend(value * 100 for value in sources)
    for value in sources:
        if -20 < value < 20:
            derived.append(math.expm1(value) * 100)
    return derived


def _token_matches(token: str, candidates: list[float]) -> bool:
    observed = float(token)
    unsigned = token.lstrip("+-")
    decimals = len(unsigned.split(".", 1)[1]) if "." in unsigned else 0
    tolerance = 0.5 * (10 ** -decimals) + 1e-12
    return any(abs(observed - round(candidate, decimals)) <= tolerance for candidate in candidates)


def verify_writer_provenance(verdict: Verdict, empirical_text: str, results_csv: str) -> ProvenanceReport:
    sources = _results_numbers(results_csv)
    structured = _verdict_numbers(verdict)
    unsupported_structured = [value for value in structured if not _close_to_source(value, sources)]
    if unsupported_structured:
        rendered = ", ".join(f"{value:.12g}" for value in unsupported_structured[:8])
        raise ProvenanceError(f"verdict contains values absent from results CSV: {rendered}")

    candidates = _derived_sources(sources)
    # The summary legitimately reports structural counts ("N of M checks fail").
    # Whitelist exactly those two integers, not the whole 0..N range (which would
    # let any small fabricated integer pass).
    n_fail = sum(1 for check in verdict.checks if check.status == "FAIL")
    candidates.extend(float(value) for value in (len(verdict.checks), n_fail))
    tokens = NUMBER.findall(empirical_text)
    unsupported_tokens = [token for token in tokens if not _token_matches(token, candidates)]
    if unsupported_tokens:
        rendered = ", ".join(dict.fromkeys(unsupported_tokens))
        raise ProvenanceError(f"writer text contains numbers without results provenance: {rendered}")
    return ProvenanceReport(len(sources), len(structured), len(tokens))
