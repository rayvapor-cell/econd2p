"""Configurable process and evidence standards for pipeline acceptance."""
from __future__ import annotations

import csv
import os
from typing import Any

import yaml

from .contracts import SCHEMA_VERSION

OPERATORS = {"eq", "ne", "ge", "le", "in", "not_in", "truthy", "falsy"}


def default_standard_path() -> str:
    return os.path.join(os.path.dirname(__file__), "standards", "econ_default.yaml")


def load_standard(path: str | None = None) -> tuple[dict[str, Any], str]:
    source = os.path.abspath(path or default_standard_path())
    with open(source, "r", encoding="utf-8") as handle:
        standard = yaml.safe_load(handle)
    if not isinstance(standard, dict) or not isinstance(standard.get("rules"), list):
        raise ValueError("standard YAML must contain a rules list")
    identifiers: set[str] = set()
    for index, rule in enumerate(standard["rules"]):
        if not isinstance(rule, dict):
            raise ValueError(f"standard rule {index} must be a mapping")
        identifier = rule.get("id")
        if not identifier or identifier in identifiers:
            raise ValueError(f"standard rule {index} has a missing or duplicate id")
        identifiers.add(identifier)
        if rule.get("operator") not in OPERATORS:
            raise ValueError(f"standard rule {identifier!r} has unsupported operator {rule.get('operator')!r}")
        if rule.get("severity", "gate") not in ("gate", "review"):
            raise ValueError(f"standard rule {identifier!r} severity must be gate or review")
    return standard, source


def _result_metrics(path: str) -> dict[str, Any]:
    with open(path, newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    observations: list[float] = []
    for row in rows:
        value = row.get("n")
        if value not in (None, ""):
            try:
                observations.append(float(value))
            except ValueError:
                pass
    return {
        "result_row_count": len(rows),
        "minimum_observations": min(observations) if observations else None,
    }


def collect_metrics(results_csv: str, verdict: dict[str, Any], checks: list[dict[str, Any]],
                    contract_issues: list[dict[str, Any]], reviews: dict[str, Any],
                    writer_provenance_ok: bool) -> dict[str, Any]:
    metrics = _result_metrics(results_csv)
    metrics.update({
        "contract_error_count": sum(issue.get("level") == "ERROR" for issue in contract_issues),
        "verdict_label": verdict.get("label"),
        "verdict_resolved": verdict.get("label") != "UNDETERMINED",
        "decisive_unavailable_count": sum(
            bool(check.get("decisive")) and check.get("status") == "NA" for check in checks
        ),
        "decisive_failure_count": sum(
            bool(check.get("decisive")) and check.get("status") == "FAIL" for check in checks
        ),
        "assumption_review_count": sum(check.get("kind") == "assumption_review" for check in checks),
        "writer_provenance_ok": bool(writer_provenance_ok),
        "review_disagreement_count": int((reviews.get("_summary") or {}).get("disagree", 0)),
    })
    return metrics


def _compare(observed: Any, operator: str, expected: Any) -> bool:
    if operator == "eq":
        return observed == expected
    if operator == "ne":
        return observed != expected
    if operator == "ge":
        return observed is not None and observed >= expected
    if operator == "le":
        return observed is not None and observed <= expected
    if operator == "in":
        return observed in expected
    if operator == "not_in":
        return observed not in expected
    if operator == "truthy":
        return bool(observed)
    if operator == "falsy":
        return not observed
    raise ValueError(f"unsupported operator {operator!r}")


def evaluate_standard(results_csv: str, verdict: dict[str, Any], checks: list[dict[str, Any]],
                      contract_issues: list[dict[str, Any]], reviews: dict[str, Any],
                      writer_provenance_ok: bool = True, path: str | None = None) -> dict[str, Any]:
    standard, source = load_standard(path)
    metrics = collect_metrics(results_csv, verdict, checks, contract_issues, reviews, writer_provenance_ok)
    evaluated: list[dict[str, Any]] = []
    for rule in standard["rules"]:
        metric = rule.get("metric")
        if metric not in metrics:
            raise ValueError(f"standard rule {rule['id']!r} references unknown metric {metric!r}")
        observed = metrics[metric]
        expected = rule.get("value")
        passed = _compare(observed, rule["operator"], expected)
        severity = rule.get("severity", "gate")
        status = "PASS" if passed else ("REVIEW" if severity == "review" else "FAIL")
        evaluated.append({
            "id": rule["id"],
            "metric": metric,
            "operator": rule["operator"],
            "expected": expected,
            "observed": observed,
            "severity": severity,
            "status": status,
            "message": rule.get("message", ""),
        })
    failures = [rule["id"] for rule in evaluated if rule["status"] == "FAIL"]
    review_items = [rule["id"] for rule in evaluated if rule["status"] == "REVIEW"]
    return {
        "schema_version": SCHEMA_VERSION,
        "name": standard.get("name", os.path.basename(source)),
        "source": source,
        "gate_passed": not failures,
        "failures": failures,
        "review_items": review_items,
        "metrics": metrics,
        "rules": evaluated,
    }
