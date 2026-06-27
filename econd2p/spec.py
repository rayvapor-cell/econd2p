"""Specification schema: a declarative description of an econometric design."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

import yaml

from .design import get_design
from .legacy_adapter import normalize_spec_dict


@dataclass
class Claim:
    sign: str
    kind: str
    magnitude: float
    label: str = "treatment effect"


@dataclass
class Spec:
    project: str
    workdir: str
    data: str
    outcome: str
    treatment: str
    controls: list[str]

    unit: str = ""
    time: str = ""
    outcome_is_log: bool = True
    treatment_is_log: bool = True

    estimator: str = "panel_fe"
    design_params: dict[str, Any] = field(default_factory=dict)
    cluster: str = ""

    claim: Claim = field(default_factory=lambda: Claim("negative", "elasticity", 0.0))
    robustness: dict[str, Any] = field(default_factory=lambda: {
        "unit_trends": ["linear", "quadratic"],
        "functional_form": ["ppml"],
        "placebo_lead": True,
        "leave_one_out": True,
        "wild_bootstrap": True,
        "magnitude_reconciliation": True,
    })
    inference: list[str] = field(default_factory=lambda: ["cluster", "wild_bootstrap"])

    journal: str = ""
    title_hint: str = ""
    author: str = ""
    reviewers: list[str] = field(default_factory=lambda: ["gpt", "gemini", "claude"])
    review_seams: list[str] = field(default_factory=lambda: ["spec", "results"])
    review_max_rounds: int = 1
    review_disagree_threshold: int = 1
    max_debug_iters: int = 5
    auto_repair: bool = False
    on_undetermined: str = "escalate"
    standard: str = ""

    def __post_init__(self) -> None:
        self.unit = self.unit or ""
        self.time = self.time or ""
        if not self.cluster and self.unit:
            self.cluster = self.unit

    @property
    def data_path(self) -> str:
        return os.path.join(self.workdir, self.data)

    def validate(self) -> list[str]:
        problems: list[str] = []
        if not os.path.isfile(self.data_path):
            problems.append(f"data file not found: {self.data_path}")
        if self.claim.sign not in ("negative", "positive"):
            problems.append(f"claim.sign must be negative/positive, got {self.claim.sign!r}")
        if not isinstance(self.claim.kind, str) or not self.claim.kind.strip():
            problems.append("claim.kind must be a non-empty string (e.g. elasticity, level, effect)")
        try:
            design = get_design(self.estimator)
            problems.extend(design.validate_spec(self))
        except ValueError as exc:
            problems.append(str(exc))
        if not self.controls:
            problems.append("no controls specified (allowed, but flagged)")
        if self.review_max_rounds < 1:
            problems.append("review_max_rounds must be at least 1")
        if self.review_disagree_threshold < 1:
            problems.append("review_disagree_threshold must be at least 1")
        if self.max_debug_iters < 1:
            problems.append("max_debug_iters must be at least 1")
        if self.on_undetermined not in ("escalate", "stop"):
            problems.append("on_undetermined must be escalate or stop")
        if self.standard and not os.path.isfile(self.standard):
            problems.append(f"standard file not found: {self.standard}")
        return problems


def load_spec(path: str) -> Spec:
    with open(path, "r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)

    raw = normalize_spec_dict(raw, path)
    claim_raw = raw.pop("claim", {}) or {}
    claim = Claim(
        sign=claim_raw.get("sign", "negative"),
        kind=claim_raw.get("kind", "elasticity"),
        magnitude=float(claim_raw.get("magnitude", 0.0)),
        label=claim_raw.get("label", "treatment effect"),
    )
    raw.setdefault("workdir", os.path.dirname(os.path.abspath(path)))
    if raw.get("standard") and not os.path.isabs(raw["standard"]):
        raw["standard"] = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(path)), raw["standard"]))
    return Spec(claim=claim, **raw)



