"""Shared result dataclasses for scoring, review, writing, and contracts."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class CheckResult:
    check: str
    status: str             # PASS | FAIL | WARN | NA
    message: str
    coef: float | None = None
    p: float | None = None
    extra: dict = field(default_factory=dict)


@dataclass
class Verdict:
    label: str              # ROBUST | FRAGILE | FAILED | UNDETERMINED
    directive: str          # assert | conditional | null | escalate
    headline_coef: float
    checks: list[CheckResult]
    core_failures: list[str]
    survivors: list[str]
    summary: str
    undetermined_reasons: list[str] = field(default_factory=list)
