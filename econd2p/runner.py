"""Bounded Stata execution with structured escalation on failure."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Callable

from .escalate import Decision, write_decision

RepairCallback = Callable[[str, dict, int], str | None]


def _extract_code_block(text: str) -> str:
    match = re.search(r"```(?:stata|do)?\s*(.*?)```", text or "", flags=re.IGNORECASE | re.DOTALL)
    return match.group(1).strip() if match else (text or "").strip()


def repair_with_codex(source: str, error: dict, attempt: int) -> str | None:
    """Ask Codex for a full corrected do-file. This is opt-in via spec.auto_repair."""
    executable = shutil.which("codex")
    if not executable:
        return None
    prompt = (
        "Repair the following generated Stata do-file. Return the complete corrected do-file only, "
        "inside one ```stata code block. Preserve the econd2p_results.csv schema and all checks.\n\n"
        f"ATTEMPT: {attempt}\nERROR: {error}\n\nDO-FILE:\n{source}"
    )
    process = subprocess.run(
        [executable, "exec", "--skip-git-repo-check"],
        input=prompt,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=420,
    )
    if process.returncode != 0:
        return None
    revised = _extract_code_block(process.stdout)
    return revised if revised and "econd2p_results" in revised else None


@dataclass
class RunnerResult:
    status: str                    # ok | failed
    attempts: int
    return_codes: list[int] = field(default_factory=list)
    errors: list[dict] = field(default_factory=list)
    decision: dict[str, str] | None = None


def parse_stata_failure(text: str) -> dict:
    codes = re.findall(r"r\((\d+)\);", text or "")
    unrecognized = re.findall(r"command\s+([^\s]+)\s+is unrecognized", text or "", flags=re.IGNORECASE)
    # Stata's actual wording is "unrecognized command:  xtreg2" (name AFTER the words).
    unrecognized += re.findall(r"unrecognized command:?\s+(\S+)", text or "", flags=re.IGNORECASE)
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return {
        "return_code": int(codes[-1]) if codes else None,
        "unrecognized_commands": sorted(set(unrecognized)),
        "tail": lines[-20:],
    }


def _read_log(workdir: str) -> str:
    path = os.path.join(workdir, "econd2p_gen.log")
    if not os.path.isfile(path):
        return ""
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        return handle.read()


def run_stata_bounded(
    executable: str,
    do_path: str,
    workdir: str,
    results_path: str,
    max_attempts: int = 5,
    timeout: int = 1800,
    repair: RepairCallback | None = None,
    executor=None,
) -> RunnerResult:
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")
    executor = executor or subprocess.run
    # Windows GUI Stata pops a modal "completed" dialog and blocks on -b/-batch;
    # /e runs the do-file in batch and EXITS without prompting. POSIX Stata uses -b.
    batch_flag = "/e" if os.name == "nt" else "-b"
    initial_mtime = os.stat(results_path).st_mtime_ns if os.path.isfile(results_path) else None
    result = RunnerResult(status="failed", attempts=0)

    for attempt in range(1, max_attempts + 1):
        result.attempts = attempt
        try:
            process = executor(
                [executable, batch_flag, "do", do_path],
                cwd=workdir,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=timeout,
            )
            code = int(getattr(process, "returncode", 1))
            output = getattr(process, "stdout", "") or ""
        except Exception as exc:  # noqa: BLE001
            code = -1
            output = str(exc)

        result.return_codes.append(code)
        log_text = output + "\n" + _read_log(workdir)
        parsed = parse_stata_failure(log_text)
        parsed["process_return_code"] = code
        parsed["attempt"] = attempt
        result.errors.append(parsed)

        current_mtime = os.stat(results_path).st_mtime_ns if os.path.isfile(results_path) else None
        fresh_results = current_mtime is not None and (initial_mtime is None or current_mtime != initial_mtime)
        if code == 0 and fresh_results:
            result.status = "ok"
            return result

        if repair is not None and attempt < max_attempts:
            with open(do_path, "r", encoding="utf-8") as handle:
                source = handle.read()
            revised = repair(source, parsed, attempt)
            if revised:
                with open(do_path, "w", encoding="utf-8") as handle:
                    handle.write(revised)

    decision = Decision(
        step="runner",
        question="The Stata job did not produce a fresh results file within the retry limit. How should the pipeline proceed?",
        context={"do_path": do_path, "workdir": workdir, "max_attempts": max_attempts},
        observed={"attempts": result.attempts, "return_codes": result.return_codes, "last_error": result.errors[-1] if result.errors else {}},
        options=[
            {"id": "inspect", "label": "Inspect and repair", "description": "Review the generated do-file/log and rerun after correcting the failure."},
            {"id": "manual", "label": "Run manually", "description": "Execute the do-file in an interactive Stata session and return the results CSV."},
            {"id": "stop", "label": "Stop", "description": "Leave the pipeline unresolved without writing an empirical claim."},
        ],
        recommended_default="inspect",
        artifacts=[do_path, os.path.join(workdir, "econd2p_gen.log")],
    )
    result.decision = write_decision(workdir, decision)
    return result


