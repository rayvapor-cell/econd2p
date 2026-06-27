"""Compatibility adapter for legacy and v2-style spec dictionaries."""
from __future__ import annotations

import os
from typing import Any

SPEC_FIELDS = {
    "project", "workdir", "data", "unit", "time", "outcome", "treatment",
    "controls", "outcome_is_log", "treatment_is_log", "estimator", "design_params",
    "cluster", "claim", "robustness", "inference", "journal", "title_hint", "author",
    "reviewers", "review_seams", "review_max_rounds", "review_disagree_threshold",
    "max_debug_iters", "auto_repair", "on_undetermined",
    "standard",
}


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _data_path(value: Any) -> str | None:
    if isinstance(value, dict):
        return value.get("path") or value.get("file") or value.get("name")
    if isinstance(value, str):
        return value
    return None


def normalize_spec_dict(raw: dict[str, Any], config_path: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("spec YAML must parse to a mapping")

    config_dir = os.path.dirname(os.path.abspath(config_path))
    roles = raw.get("roles") or {}
    review = raw.get("review") or {}
    escalation = raw.get("escalation") or {}

    if not roles and not isinstance(raw.get("data"), dict) and "design" not in raw:
        out = dict(raw)
        out.setdefault("workdir", config_dir)
        out.setdefault("design_params", out.get("params", {}))
        return {k: v for k, v in out.items() if k in SPEC_FIELDS}

    out: dict[str, Any] = {
        "project": raw.get("project", "econd2p_project"),
        "workdir": raw.get("workdir", config_dir),
        "data": _data_path(raw.get("data")),
        "unit": roles.get("unit", raw.get("unit")),
        "time": roles.get("time", raw.get("time")),
        "outcome": roles.get("outcome", raw.get("outcome")),
        "treatment": roles.get("treatment", raw.get("treatment")),
        "controls": _as_list(roles.get("controls", raw.get("controls", []))),
        "cluster": roles.get("cluster", raw.get("cluster", roles.get("unit", raw.get("unit", "")))),
        "outcome_is_log": raw.get("outcome_is_log", raw.get("transforms", {}).get("outcome_is_log", True)),
        "treatment_is_log": raw.get("treatment_is_log", raw.get("transforms", {}).get("treatment_is_log", True)),
        "estimator": raw.get("estimator", raw.get("design", "panel_fe")),
        "design_params": raw.get("design_params", raw.get("params", {})),
        "claim": raw.get("claim", {}),
        "robustness": raw.get("robustness", {}),
        "inference": raw.get("inference", ["cluster", "wild_bootstrap"]),
        "journal": raw.get("journal", ""),
        "title_hint": raw.get("title_hint", raw.get("title", "")),
        "author": raw.get("author", ""),
        "reviewers": review.get("reviewers", raw.get("reviewers", ["gpt", "gemini", "claude"])),
        "review_seams": review.get("seams", raw.get("review_seams", ["spec", "results"])),
        "review_max_rounds": int(review.get("max_rounds", raw.get("review_max_rounds", 1))),
        "review_disagree_threshold": int(review.get("disagree_threshold", raw.get("review_disagree_threshold", 1))),
        "max_debug_iters": int(escalation.get("max_debug_iters", raw.get("max_debug_iters", 5))),
        "auto_repair": bool(escalation.get("auto_repair", raw.get("auto_repair", False))),
        "on_undetermined": escalation.get("on_undetermined", raw.get("on_undetermined", "escalate")),
        "standard": ((raw.get("standard") or {}).get("path")
                     if isinstance(raw.get("standard"), dict) else raw.get("standard", "")),
    }
    if not out["data"]:
        out.pop("data")
    return {k: v for k, v in out.items() if k in SPEC_FIELDS}


