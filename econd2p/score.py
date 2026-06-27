"""Design-dispatched robustness scorer.

Design-specific scoring lives in econd2p.designs.*. score.py now only loads the
tidy Stata results and delegates interpretation to the selected design profile.
"""
from __future__ import annotations

import csv

from .design import get_design
from .results import CheckResult, Verdict
from .spec import Spec


def _load(results_csv: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    with open(results_csv, newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            out[row["check"]] = row
    return out


def score(spec: Spec, results_csv: str) -> Verdict:
    design = get_design(spec.estimator)
    return design.score(spec, _load(results_csv))


__all__ = ["CheckResult", "Verdict", "score"]

