"""Artifact contracts for econd2p.

P0 freezes the files that pipeline stages exchange without changing the v1
estimation behavior. The validators are intentionally lightweight: they catch
missing or malformed artifacts, but they do not decide econometric validity.
"""
from __future__ import annotations

import csv
import json
import os
from dataclasses import dataclass, asdict
from typing import Any

SCHEMA_VERSION = "econd2p.contracts.v1"

RESULT_COLUMNS = ["check", "coef", "se", "cl_p", "wcr_p", "lo", "hi", "aux", "n"]
CHECK_STATUSES = {"PASS", "WARN", "FAIL", "NA"}
CHECK_KINDS = {"statistical_gate", "assumption_review"}
VERDICT_LABELS = {"ROBUST", "FRAGILE", "FAILED", "UNDETERMINED"}
DIRECTIVES = {"assert", "conditional", "null", "escalate"}


@dataclass
class ContractIssue:
    artifact: str
    level: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


def artifact_paths(workdir: str) -> dict[str, str]:
    return {
        "dofile": os.path.join(workdir, "econd2p_gen.do"),
        "results": os.path.join(workdir, "econd2p_results.csv"),
        "checks": os.path.join(workdir, "econd2p_checks.json"),
        "verdict": os.path.join(workdir, "econd2p_verdict.json"),
        "report": os.path.join(workdir, "econd2p_report.json"),
        "manuscript": os.path.join(workdir, "econd2p_paper.tex"),
        "standards": os.path.join(workdir, "econd2p_standards.json"),
    }


def _float_or_blank(value: str | None) -> bool:
    if value is None or value == "":
        return True
    try:
        float(value)
        return True
    except ValueError:
        return False


def validate_results_csv(path: str) -> list[ContractIssue]:
    issues: list[ContractIssue] = []
    if not os.path.isfile(path):
        return [ContractIssue(path, "ERROR", "results CSV is missing")]

    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        fields = reader.fieldnames or []
        missing = [col for col in RESULT_COLUMNS if col not in fields]
        if missing:
            issues.append(ContractIssue(path, "ERROR", f"missing columns: {', '.join(missing)}"))
            return issues
        rows = list(reader)

    if not rows:
        issues.append(ContractIssue(path, "ERROR", "results CSV has no rows"))
        return issues

    for i, row in enumerate(rows, start=2):
        if not row.get("check"):
            issues.append(ContractIssue(path, "ERROR", f"row {i} has empty check name"))
        for col in RESULT_COLUMNS[1:]:
            if not _float_or_blank(row.get(col)):
                issues.append(ContractIssue(path, "ERROR", f"row {i} column {col} is not numeric/blank"))
    return issues


def validate_check_payload(payload: list[dict[str, Any]]) -> list[ContractIssue]:
    issues: list[ContractIssue] = []
    for i, row in enumerate(payload):
        name = row.get("check")
        status = row.get("status")
        kind = row.get("kind")
        if not name:
            issues.append(ContractIssue("econd2p_checks.json", "ERROR", f"check {i} has no name"))
        if status not in CHECK_STATUSES:
            issues.append(ContractIssue("econd2p_checks.json", "ERROR", f"{name}: bad status {status!r}"))
        if kind not in CHECK_KINDS:
            issues.append(ContractIssue("econd2p_checks.json", "ERROR", f"{name}: bad kind {kind!r}"))
    return issues


def validate_verdict_payload(payload: dict[str, Any]) -> list[ContractIssue]:
    issues: list[ContractIssue] = []
    if payload.get("label") not in VERDICT_LABELS:
        issues.append(ContractIssue("econd2p_verdict.json", "ERROR", f"bad verdict label {payload.get('label')!r}"))
    if payload.get("directive") not in DIRECTIVES:
        issues.append(ContractIssue("econd2p_verdict.json", "ERROR", f"bad directive {payload.get('directive')!r}"))
    for key in ("headline_coef", "core_failures", "survivors", "summary"):
        if key not in payload:
            issues.append(ContractIssue("econd2p_verdict.json", "ERROR", f"missing field {key}"))
    headline = payload.get("headline_coef")
    if "headline_coef" in payload and (isinstance(headline, bool) or not isinstance(headline, (int, float))):
        issues.append(ContractIssue("econd2p_verdict.json", "ERROR", f"headline_coef is not numeric: {headline!r}"))
    for list_key in ("core_failures", "survivors"):
        if list_key in payload and not isinstance(payload[list_key], list):
            issues.append(ContractIssue("econd2p_verdict.json", "ERROR", f"{list_key} must be a list"))
    if "summary" in payload and not isinstance(payload["summary"], str):
        issues.append(ContractIssue("econd2p_verdict.json", "ERROR", "summary must be a string"))
    return issues


def with_schema(payload: dict[str, Any]) -> dict[str, Any]:
    out = dict(payload)
    out.setdefault("schema_version", SCHEMA_VERSION)
    return out


def write_json(path: str, payload: dict[str, Any]) -> str:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(with_schema(payload), fh, ensure_ascii=False, indent=2)
    return path

