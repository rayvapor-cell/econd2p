"""End-to-end orchestrator: SPEC -> battery -> score -> review -> write."""
from __future__ import annotations

import dataclasses
import json
import os

from .contracts import artifact_paths, validate_check_payload, validate_results_csv, validate_verdict_payload, write_json
from .design import get_design
from .escalate import Decision, write_decision
from .results import Verdict
from .review import review as run_review
from .runner import repair_with_codex, run_stata_bounded
from .score import score
from .spec import load_spec
from .standards import evaluate_standard
from .stata_gen import write_dofile
from .writer import write_manuscript, compile_pdf
from .provenance import ProvenanceError


def find_stata() -> str | None:
    env = os.environ.get("ECOND2P_STATA")
    if env and os.path.isfile(env):
        return env
    for base in (r"C:\Program Files", r"C:\Program Files (x86)"):
        for version in ("Stata19", "Stata18", "Stata17", "Stata16", "Stata15"):
            for executable in ("StataMP-64.exe", "StataSE-64.exe", "StataBE-64.exe", "Stata-64.exe"):
                path = os.path.join(base, version, executable)
                if os.path.isfile(path):
                    return path
    return None


def _verdict_to_dict(verdict: Verdict) -> dict:
    return {
        "label": verdict.label,
        "directive": verdict.directive,
        "headline_coef": verdict.headline_coef,
        "core_failures": verdict.core_failures,
        "survivors": verdict.survivors,
        "undetermined_reasons": verdict.undetermined_reasons,
        "summary": verdict.summary,
        "checks": [dataclasses.asdict(check) for check in verdict.checks],
    }


def _checks_payload(verdict: Verdict, design) -> list[dict]:
    payload: list[dict] = []
    for check in verdict.checks:
        row = dataclasses.asdict(check)
        metadata = design.check_metadata(check.check)
        row["kind"] = metadata.kind if metadata else "statistical_gate"
        row["decisive"] = bool(metadata and metadata.decisive)
        row["inverted"] = bool(metadata and metadata.inverted)
        payload.append(row)
    return payload


def _missing_stata_decision(spec, do_path: str) -> dict[str, str]:
    return write_decision(spec.workdir, Decision(
        step="stata_environment",
        question="Stata was not found. How should estimation proceed?",
        context={"project": spec.project, "design": spec.estimator},
        observed={"ECOND2P_STATA": os.environ.get("ECOND2P_STATA"), "dofile": do_path},
        options=[
            {"id": "set_path", "label": "Set Stata path", "description": "Set ECOND2P_STATA to the installed executable and rerun."},
            {"id": "manual", "label": "Run manually", "description": "Run the generated do-file in Stata and rerun with --no-stata."},
            {"id": "stop", "label": "Stop", "description": "Leave the analysis unresolved."},
        ],
        recommended_default="set_path",
        artifacts=[do_path],
    ))


def run(config_path: str, run_stata: bool = True, do_review: bool = True,
        force_stata: bool = False, compile_tex: bool = False) -> dict:
    spec = load_spec(config_path)
    problems = spec.validate()
    paths = artifact_paths(spec.workdir)
    design = get_design(spec.estimator)
    do_path = write_dofile(spec, paths["dofile"])
    csv_path = paths["results"]
    decisions: list[dict[str, str]] = []

    ran = False
    runner_payload = None
    if run_stata and (force_stata or not os.path.isfile(csv_path)):
        executable = find_stata()
        if not executable:
            decision = _missing_stata_decision(spec, do_path)
            return {
                "status": "needs_decision",
                "message": "Stata not found; a decision packet was written.",
                "project": spec.project,
                "dofile": do_path,
                "problems": problems,
                "decisions": [decision],
            }
        runner_result = run_stata_bounded(
            executable, do_path, spec.workdir, csv_path,
            max_attempts=spec.max_debug_iters,
            repair=repair_with_codex if spec.auto_repair else None,
        )
        runner_payload = dataclasses.asdict(runner_result)
        if runner_result.status != "ok":
            return {
                "status": "needs_decision",
                "message": "Stata retries were exhausted; a decision packet was written.",
                "project": spec.project,
                "dofile": do_path,
                "problems": problems,
                "runner": runner_payload,
                "decisions": [runner_result.decision] if runner_result.decision else [],
            }
        ran = True

    if not os.path.isfile(csv_path):
        decision = write_decision(spec.workdir, Decision(
            step="missing_results",
            question="The expected results CSV is missing. How should the pipeline proceed?",
            context={"project": spec.project, "results_csv": csv_path},
            observed={"exists": False},
            options=[
                {"id": "rerun", "label": "Rerun estimation", "description": "Run the generated do-file and verify export succeeds."},
                {"id": "stop", "label": "Stop", "description": "Leave the result unresolved."},
            ],
            recommended_default="rerun",
            artifacts=[do_path],
        ))
        return {"status": "needs_decision", "message": "results CSV missing", "dofile": do_path, "decisions": [decision]}

    contract_issues = [issue.to_dict() for issue in validate_results_csv(csv_path)]
    verdict = score(spec, csv_path)
    checks_payload = _checks_payload(verdict, design)
    verdict_payload = _verdict_to_dict(verdict)
    contract_issues.extend(issue.to_dict() for issue in validate_check_payload(checks_payload))
    contract_issues.extend(issue.to_dict() for issue in validate_verdict_payload(verdict_payload))

    write_json(paths["checks"], {"checks": checks_payload})
    write_json(paths["verdict"], verdict_payload)

    # Cross-model review contests the verdict BEFORE any sentence is written.
    reviews = run_review(spec, verdict, seam="results") if do_review else {}

    try:
        manuscript = write_manuscript(spec, verdict, paths["manuscript"], csv_path)
    except ProvenanceError as exc:
        standard_payload = evaluate_standard(
            csv_path, verdict_payload, checks_payload, contract_issues, reviews,
            writer_provenance_ok=False, path=spec.standard or None,
        )
        write_json(paths["standards"], standard_payload)
        decision = write_decision(spec.workdir, Decision(
            step="writer_provenance",
            question="The draft contains an empirical number that cannot be traced to the results CSV. How should it be resolved?",
            context={"project": spec.project, "design": spec.estimator},
            observed={"error": str(exc)},
            options=[
                {"id": "remove", "label": "Remove unsupported number", "description": "Delete the unsupported claim and regenerate the draft."},
                {"id": "add_result", "label": "Add verified result", "description": "Add the underlying estimate to the statistical results artifact, rescore, and regenerate."},
                {"id": "stop", "label": "Stop", "description": "Do not write the unsupported claim."},
            ],
            recommended_default="remove",
            artifacts=[csv_path, paths["checks"], paths["verdict"]],
        ))
        report = {
            "status": "needs_decision", "message": str(exc), "project": spec.project,
            "dofile": do_path, "results_csv": csv_path, "checks_json": paths["checks"],
            "verdict_json": paths["verdict"], "verdict": verdict_payload, "manuscript": None,
            "standards_json": paths["standards"], "standards": standard_payload,
            "reviews": reviews,
            "decisions": [decision], "problems": problems, "contract_issues": contract_issues,
        }
        with open(paths["report"], "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
        return report

    # Best-effort COMPILE: turn the verdict-gated .tex into a PDF when a LaTeX
    # engine is available. Never blocks; the .tex stays the guaranteed artifact.
    compile_result = compile_pdf(manuscript) if compile_tex else None

    try:
        standard_payload = evaluate_standard(
            csv_path, verdict_payload, checks_payload, contract_issues, reviews,
            writer_provenance_ok=True, path=spec.standard or None,
        )
    except (OSError, ValueError, TypeError) as exc:
        decision = write_decision(spec.workdir, Decision(
            step="standard_config",
            question="The configured acceptance standard cannot be loaded or evaluated. How should it be corrected?",
            context={"project": spec.project, "standard": spec.standard or "econ_default"},
            observed={"error": str(exc)},
            options=[
                {"id": "repair", "label": "Repair standard", "description": "Correct the standard path, metrics, or operators and rerun."},
                {"id": "default", "label": "Use default", "description": "Remove the custom path and use econ_default."},
                {"id": "stop", "label": "Stop", "description": "Leave acceptance unresolved."},
            ],
            recommended_default="repair",
            artifacts=[spec.standard] if spec.standard else [],
        ))
        report = {
            "status": "needs_decision", "message": str(exc), "project": spec.project,
            "dofile": do_path, "results_csv": csv_path, "verdict": verdict_payload,
            "manuscript": manuscript, "standards_json": paths["standards"],
            "standards": None, "reviews": reviews, "decisions": [decision],
            "problems": problems, "contract_issues": contract_issues,
            "compile": compile_result, "pdf": (compile_result or {}).get("pdf"),
        }
        with open(paths["report"], "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
        return report
    write_json(paths["standards"], standard_payload)
    if verdict.directive == "escalate" and spec.on_undetermined == "escalate":
        decisions.append(write_decision(spec.workdir, Decision(
            step="verdict",
            question="One or more decisive checks are unavailable. Should the missing checks be rerun, waived, or the claim stopped?",
            context={"project": spec.project, "design": spec.estimator, "verdict": verdict.label},
            observed={"undetermined_reasons": verdict.undetermined_reasons, "summary": verdict.summary},
            options=[
                {"id": "rerun", "label": "Rerun missing checks", "description": "Repair the design battery and regenerate results."},
                {"id": "waive", "label": "Waive with justification", "description": "Record an explicit methodological justification for not running the check."},
                {"id": "stop", "label": "Stop the claim", "description": "Do not write a substantive result."},
            ],
            recommended_default="rerun",
            artifacts=[paths["checks"], paths["verdict"]],
        )))

    review_summary = reviews.get("_summary", {}) if reviews else {}
    if review_summary.get("needs_escalation"):
        decisions.append(write_decision(spec.workdir, Decision(
            step="review",
            question="Cross-model reviewers disagree with the automated verdict. Which disposition should govern the paper?",
            context={"project": spec.project, "verdict": verdict.label},
            observed=review_summary,
            options=[
                {"id": "add_test", "label": "Add the requested test", "description": "Extend the battery and rerun before writing."},
                {"id": "retain", "label": "Retain verdict", "description": "Document why the reviewer objection does not alter the verdict."},
                {"id": "downgrade", "label": "Downgrade claim", "description": "Adopt a more conservative directive."},
            ],
            recommended_default="add_test",
            artifacts=[paths["verdict"], paths["manuscript"]],
        )))

    if not standard_payload["gate_passed"]:
        decisions.append(write_decision(spec.workdir, Decision(
            step="standard",
            question="One or more configured acceptance gates failed. Should the analysis be repaired, explicitly waived, or stopped?",
            context={"project": spec.project, "standard": standard_payload["name"]},
            observed={"failures": standard_payload["failures"], "rules": standard_payload["rules"]},
            options=[
                {"id": "repair", "label": "Repair evidence", "description": "Address the failed standard rules and rerun."},
                {"id": "waive", "label": "Waive with reason", "description": "Record an explicit customer-approved waiver."},
                {"id": "stop", "label": "Stop", "description": "Do not advance the manuscript."},
            ],
            recommended_default="repair",
            artifacts=[paths["standards"], paths["report"]],
        )))

    report = {
        "status": "needs_decision" if decisions else "ok",
        "project": spec.project,
        "ran_stata": ran,
        "runner": runner_payload,
        "dofile": do_path,
        "results_csv": csv_path,
        "checks_json": paths["checks"],
        "verdict_json": paths["verdict"],
        "verdict": verdict_payload,
        "manuscript": manuscript,
        "compile": compile_result,
        "pdf": (compile_result or {}).get("pdf"),
        "standards_json": paths["standards"],
        "standards": standard_payload,
        "reviews": reviews,
        "decisions": decisions,
        "problems": problems,
        "contract_issues": contract_issues,
    }
    with open(paths["report"], "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    return report


