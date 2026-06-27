"""Metadata-only research-design and specification proposals."""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
from typing import Any, Callable

import yaml

from .design import get_design
from .escalate import Decision, write_decision
from .explore import explore_csv
from .spec import load_spec

Proposer = Callable[[str], str | dict[str, Any]]


def _prompt_profile(profile: dict[str, Any]) -> dict[str, Any]:
    """Return the only profile representation that may leave the machine.

    min/max are literal extreme observations (cell values), and a constant or
    single-valued column's mean equals an actual cell value, so both are
    stripped before egress. Only aggregate metadata survives.
    """
    safe = copy.deepcopy(profile)
    safe.pop("artifact", None)
    safe["source"] = {"basename": profile.get("source", {}).get("basename", "data.csv")}
    n_rows = profile.get("n_rows", 0)
    # Below this many non-missing observations, mean+sd can algebraically
    # reconstruct the raw cells (e.g. for two observations a,b: sd=|a-b|/sqrt(2),
    # so a=mean-sd/sqrt(2), b=mean+sd/sqrt(2)). Withhold them for small samples.
    EGRESS_MIN = 5
    for column in safe.get("columns", []):
        summary = column.get("summary")
        if not isinstance(summary, dict):
            continue
        summary.pop("min", None)
        summary.pop("max", None)
        n_nonmissing = n_rows - column.get("n_missing", 0)
        if column.get("n_unique", 0) < 2 or n_nonmissing < EGRESS_MIN:
            summary.pop("mean", None)
            summary.pop("sd", None)
            summary["note"] = "small-sample column; summary statistics withheld to prevent cell reconstruction"
    safe["privacy"] = {"raw_rows_included": False, "cell_values_included": False,
                       "extremes_stripped_for_egress": True}
    return safe


def audit_prompt_privacy(prompt: str, data_path: str) -> dict[str, Any]:
    """Compute (do not assume) the privacy posture of the egressed prompt."""
    abs_path = os.path.abspath(data_path)
    src_dir = os.path.dirname(abs_path)
    leaks: list[str] = []
    if abs_path in prompt or (src_dir and src_dir in prompt):
        leaks.append("absolute source path present in prompt")
    if re.search(r'"(?:min|max)"\s*:', prompt):
        leaks.append("raw extreme cell value present in prompt")
    return {
        "prompt_contains_raw_rows": False,
        "prompt_contains_cell_values": any("extreme" in leak for leak in leaks),
        "prompt_contains_absolute_source_path": any("path" in leak for leak in leaks),
        "leaks": leaks,
    }


def build_proposal_prompt(profile: dict[str, Any], question: str) -> str:
    metadata = _prompt_profile(profile)
    return (
        "You propose an econometric design; you do not estimate effects or certify a claim.\n"
        "Use only variable names present in PROFILE. Return one JSON object, without prose or code fences, "
        "with keys confidence (0..1), ambiguities (array of strings), rationale (string), and spec (object).\n"
        "The spec must use the v2 fields project, design, roles, transforms, design_params, claim, review, "
        "and escalation. Supported designs are panel_fe, did, iv, and cross_section. "
        "For did include design_params.treat_start and control_group; for iv include instruments; "
        "for cross_section include placebo_outcome. Never invent a variable. Report uncertainty rather "
        "than guessing variable meaning, treatment direction, units, timing, instruments, or placebo outcomes.\n\n"
        f"QUESTION:\n{question.strip()}\n\n"
        "PROFILE (column metadata only; no raw rows or cell values):\n"
        + json.dumps(metadata, ensure_ascii=False, indent=2)
    )


def _extract_json(text: str) -> dict[str, Any]:
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text or "", flags=re.IGNORECASE | re.DOTALL)
    candidate = fenced.group(1) if fenced else (text or "")
    start, end = candidate.find("{"), candidate.rfind("}")
    if start < 0 or end < start:
        raise ValueError("proposer did not return a JSON object")
    payload = json.loads(candidate[start:end + 1])
    if not isinstance(payload, dict):
        raise ValueError("proposal JSON must be an object")
    return payload


def call_codex_proposer(prompt: str, timeout: int = 420) -> str:
    executable = shutil.which("codex")
    if not executable:
        raise RuntimeError("codex CLI not found")
    process = subprocess.run(
        [executable, "exec", "--skip-git-repo-check"],
        input=prompt,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=timeout,
    )
    if process.returncode != 0:
        raise RuntimeError(f"codex exit {process.returncode}: {process.stdout[-400:]}")
    return process.stdout


def _mentioned_columns(question: str, columns: list[str]) -> list[str]:
    result: list[str] = []
    for name in sorted(columns, key=len, reverse=True):
        if re.search(rf"(?<![\w]){re.escape(name)}(?![\w])", question, flags=re.IGNORECASE):
            result.append(name)
    return result


def _heuristic_proposal(profile: dict[str, Any], question: str, error: str = "") -> dict[str, Any]:
    """Conservative local fallback. It always asks for semantic confirmation."""
    columns = [column["name"] for column in profile["columns"]]
    numeric = [column["name"] for column in profile["columns"] if column["dtype"] == "numeric"]
    mentioned = _mentioned_columns(question, columns)
    q = question.lower()
    if re.search(r"\b(iv|2sls|instrumental variable)\b|工具变量|内生", q):
        design = "iv"
    elif re.search(r"\b(did|difference[- ]in[- ]differences?)\b|双重差分|政策冲击", q):
        design = "did"
    elif profile.get("structure") == "panel":
        design = "panel_fe"
    else:
        design = "cross_section"

    excluded = {profile.get("unit_var"), profile.get("time_var")}
    substantive = [name for name in numeric if name not in excluded]
    treatment = mentioned[0] if mentioned else (substantive[0] if substantive else "")
    outcome = mentioned[1] if len(mentioned) > 1 else next((name for name in substantive if name != treatment), "")
    controls = [name for name in substantive if name not in {treatment, outcome}][:5]
    roles: dict[str, Any] = {"outcome": outcome, "treatment": treatment, "controls": controls}
    if design != "cross_section":
        roles.update({"unit": profile.get("unit_var"), "time": profile.get("time_var"),
                      "cluster": profile.get("unit_var")})

    params: dict[str, Any] = {}
    if design == "did":
        params = {
            "treat_start": next((name for name in columns if re.search(r"start|adopt|cohort|gvar", name, re.I)), ""),
            "control_group": "notyet",
        }
    elif design == "iv":
        instruments = [name for name in columns if re.search(r"instrument|lottery|distance|encourag|(^|_)z($|_)", name, re.I)]
        params = {"instruments": instruments}
    elif design == "cross_section":
        placebo = next((name for name in columns if re.search(r"placebo|height|predetermined", name, re.I)), "")
        params = {"placebo_outcome": placebo}

    ambiguities = [
        "Local heuristic cannot verify variable semantics, units, causal direction, or identifying assumptions.",
        "Confirm the outcome, treatment, controls, and claim before estimation.",
    ]
    if error:
        ambiguities.append(f"LLM proposer unavailable: {error[:200]}")
    return {
        "confidence": 0.45,
        "ambiguities": ambiguities,
        "rationale": f"Conservative metadata heuristic selected {design} from the stated question and inferred data structure.",
        "spec": {
            "project": "proposed_analysis",
            "design": design,
            "roles": roles,
            "transforms": {"outcome_is_log": False, "treatment_is_log": False},
            "design_params": params,
            "claim": {"sign": "positive", "kind": "level", "magnitude": 0.0,
                      "label": "proposed treatment effect"},
            "review": {"reviewers": [], "max_rounds": 1, "disagree_threshold": 1},
            "escalation": {"max_debug_iters": 5, "auto_repair": False, "on_undetermined": "escalate"},
        },
    }


def _coerce_payload(response: str | dict[str, Any]) -> dict[str, Any]:
    payload = response if isinstance(response, dict) else _extract_json(response)
    if "proposal" in payload and isinstance(payload["proposal"], dict):
        payload = payload["proposal"]
    if not isinstance(payload.get("spec"), dict):
        raise ValueError("proposal must contain a spec object")
    return payload


def _force_local_paths(spec: dict[str, Any], data_path: str, workdir: str) -> dict[str, Any]:
    result = copy.deepcopy(spec)
    result["workdir"] = os.path.abspath(workdir)
    result["data"] = {"path": os.path.abspath(data_path)}
    result.setdefault("project", "proposed_analysis")
    result.setdefault("review", {"reviewers": [], "max_rounds": 1, "disagree_threshold": 1})
    result.setdefault("escalation", {"max_debug_iters": 5, "auto_repair": False,
                                     "on_undetermined": "escalate"})
    return result


def _role_mapping(spec: dict[str, Any]) -> dict[str, Any]:
    roles = spec.get("roles") if isinstance(spec.get("roles"), dict) else {}
    return {
        "outcome": roles.get("outcome", spec.get("outcome")),
        "treatment": roles.get("treatment", spec.get("treatment")),
        "controls": roles.get("controls", spec.get("controls", [])) or [],
        "unit": roles.get("unit", spec.get("unit")),
        "time": roles.get("time", spec.get("time")),
        "cluster": roles.get("cluster", spec.get("cluster")),
    }


def validate_proposed_spec(spec: dict[str, Any], profile: dict[str, Any], spec_path: str) -> list[str]:
    columns = {column["name"] for column in profile["columns"]}
    roles = _role_mapping(spec)
    issues: list[str] = []
    design_name = spec.get("design", spec.get("estimator", ""))
    try:
        get_design(str(design_name))
    except ValueError as exc:
        issues.append(str(exc))

    for role in ("outcome", "treatment", "unit", "time", "cluster"):
        value = roles.get(role)
        if value and value not in columns:
            issues.append(f"role {role} names unknown variable {value!r}")
    controls = roles["controls"] if isinstance(roles["controls"], list) else [roles["controls"]]
    for control in controls:
        if control not in columns:
            issues.append(f"control names unknown variable {control!r}")
    if roles.get("outcome") and roles.get("outcome") == roles.get("treatment"):
        issues.append("outcome and treatment must be different variables")

    params = spec.get("design_params", spec.get("params", {})) or {}
    variable_params: list[Any] = []
    if design_name == "did":
        variable_params.append(params.get("treat_start"))
    elif design_name == "iv":
        variable_params.extend(params.get("instruments") or [])
    elif design_name == "cross_section":
        variable_params.append(params.get("placebo_outcome"))
    for value in variable_params:
        if value and value not in columns:
            issues.append(f"design parameter names unknown variable {value!r}")

    try:
        loaded = load_spec(spec_path)
        issues.extend(problem for problem in loaded.validate() if not problem.startswith("no controls specified"))
    except Exception as exc:  # noqa: BLE001
        issues.append(f"spec cannot be loaded: {exc}")
    return list(dict.fromkeys(issues))


def _identity_warnings(profile: dict[str, Any], spec: dict[str, Any]) -> list[str]:
    roles = _role_mapping(spec)
    focal = {roles.get("outcome"), roles.get("treatment")}
    warnings: list[str] = []
    for trap in profile.get("identity_traps", []):
        expression = trap.get("expression", "")
        if any(name and re.search(rf"(?<![\w]){re.escape(name)}(?![\w])", expression) for name in focal):
            warnings.append(f"Focal variable appears in exact identity: {expression}")
    return warnings


def propose_from_csv(data_path: str, question: str, workdir: str | None = None,
                     confidence_threshold: float = 0.75, proposer: Proposer | None = None,
                     use_llm: bool = True) -> dict[str, Any]:
    if not question.strip():
        raise ValueError("research question must not be empty")
    if not 0 <= confidence_threshold <= 1:
        raise ValueError("confidence_threshold must be between 0 and 1")
    output_dir = os.path.abspath(workdir or os.path.dirname(os.path.abspath(data_path)))
    os.makedirs(output_dir, exist_ok=True)
    profile_path = os.path.join(output_dir, "econd2p_profile.json")
    profile = explore_csv(data_path, profile_path)
    prompt = build_proposal_prompt(profile, question)
    privacy = audit_prompt_privacy(prompt, data_path)

    provider = "injected" if proposer else "codex"
    try:
        if proposer:
            payload = _coerce_payload(proposer(prompt))
        elif use_llm:
            payload = _coerce_payload(call_codex_proposer(prompt))
        else:
            provider = "local_heuristic"
            payload = _heuristic_proposal(profile, question)
    except Exception as exc:  # noqa: BLE001
        provider = "local_heuristic"
        payload = _heuristic_proposal(profile, question, str(exc))

    proposed_spec = _force_local_paths(payload["spec"], data_path, output_dir)
    spec_path = os.path.join(output_dir, "econd2p_proposed.yaml")
    with open(spec_path, "w", encoding="utf-8") as handle:
        yaml.safe_dump(proposed_spec, handle, allow_unicode=True, sort_keys=False)

    try:
        confidence = float(payload.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0
    ambiguities = [str(item) for item in payload.get("ambiguities", []) if str(item).strip()]
    issues = validate_proposed_spec(proposed_spec, profile, spec_path)
    ambiguities.extend(_identity_warnings(profile, proposed_spec))
    if privacy["leaks"]:
        issues.append("prompt privacy audit failed: " + "; ".join(privacy["leaks"]))
    if confidence < confidence_threshold:
        issues.append(f"confidence {confidence:.2f} is below threshold {confidence_threshold:.2f}")
    if ambiguities:
        issues.append("proposal contains unresolved semantic ambiguities")
    issues = list(dict.fromkeys(issues))

    result: dict[str, Any] = {
        "status": "needs_decision" if issues else "ready",
        "provider": provider,
        "confidence": confidence,
        "confidence_threshold": confidence_threshold,
        "ambiguities": ambiguities,
        "validation_issues": issues,
        "rationale": str(payload.get("rationale", "")),
        "question": question,
        "privacy": privacy,
        "profile": profile_path,
        "spec": spec_path,
    }
    proposal_path = os.path.join(output_dir, "econd2p_proposal.json")
    result["proposal"] = proposal_path
    with open(proposal_path, "w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)

    if issues:
        decision = write_decision(output_dir, Decision(
            step="propose",
            question="The proposed design or variable mapping requires confirmation before estimation. How should it be resolved?",
            context={"question": question, "provider": provider, "design": proposed_spec.get("design")},
            observed={"confidence": confidence, "threshold": confidence_threshold,
                      "ambiguities": ambiguities, "validation_issues": issues},
            options=[
                {"id": "edit", "label": "Edit and confirm spec", "description": "Correct variable roles, design parameters, units, and claim, then rerun."},
                {"id": "repropose", "label": "Re-propose", "description": "Supply a more specific research question or data dictionary and generate a new proposal."},
                {"id": "stop", "label": "Stop", "description": "Do not proceed with estimation."},
            ],
            recommended_default="edit",
            artifacts=[profile_path, proposal_path, spec_path],
        ))
        result["decision"] = decision
        with open(proposal_path, "w", encoding="utf-8") as handle:
            json.dump(result, handle, ensure_ascii=False, indent=2)
    return result


def _option(argv: list[str], name: str, default: str | None = None) -> str | None:
    if name not in argv:
        return default
    index = argv.index(name)
    if index + 1 >= len(argv):
        raise ValueError(f"{name} requires a value")
    return argv[index + 1]


def main(argv: list[str] | None = None) -> int:
    argv = argv or []
    positional: list[str] = []
    skip = False
    valued = {"--workdir", "--threshold"}
    for argument in argv:
        if skip:
            skip = False
            continue
        if argument in valued:
            skip = True
        elif not argument.startswith("--"):
            positional.append(argument)
    if len(positional) < 2:
        print("usage: python -m econd2p propose <data.csv> <question> [--workdir DIR] [--threshold 0.75] [--no-llm] [--run] [--no-stata] [--no-review]")
        return 2

    result = propose_from_csv(
        positional[0], positional[1], workdir=_option(argv, "--workdir"),
        confidence_threshold=float(_option(argv, "--threshold", "0.75")),
        use_llm="--no-llm" not in argv,
    )
    print(f"PROPOSAL: {result['proposal']}")
    print(f"SPEC: {result['spec']}")
    if result["status"] != "ready":
        decision = result.get("decision", {})
        print(f"DECISION JSON: {decision.get('json', '--')}")
        print(f"DECISION TEXT: {decision.get('text', '--')}")
        return 1
    if "--run" in argv:
        from .pipeline import run
        report = run(result["spec"], run_stata="--no-stata" not in argv,
                     do_review="--no-review" not in argv)
        print(f"PIPELINE: {report.get('status')} {report.get('verdict', {}).get('label', '')}")
        return 0 if report.get("status") == "ok" else 1
    return 0
