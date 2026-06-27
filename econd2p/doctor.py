"""Environment checks for econd2p."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from typing import Any

from .pipeline import find_stata

LATEX_ENGINES = ["latexmk", "tectonic", "pdflatex", "xelatex"]

REQUIRED_ADOS = [
    "ftools", "reghdfe", "ppmlhdfe", "boottest",
    "csdid", "drdid", "bacondecomp",
    "ivreg2", "ivreghdfe", "ranktest", "weakivtest", "rivtest",
    "psacalc", "rdrobust",
]


def _run_stata_do(exe: str, code: str, timeout: int = 120) -> tuple[int, str]:
    with tempfile.TemporaryDirectory(prefix="econd2p_doctor_") as td:
        do_path = os.path.join(td, "doctor.do")
        log_path = os.path.join(td, "doctor.log")
        with open(do_path, "w", encoding="utf-8") as fh:
            fh.write(code)
        proc = subprocess.run(
            [exe, "-b", "do", do_path],
            cwd=td,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
        )
        log = proc.stdout or ""
        if os.path.isfile(log_path):
            with open(log_path, "r", encoding="utf-8", errors="replace") as fh:
                log += "\n" + fh.read()
        return proc.returncode, log


def check_environment(run_stata: bool = True, required_ados: list[str] | None = None) -> dict[str, Any]:
    required = required_ados or REQUIRED_ADOS
    exe = find_stata()
    latex_engines = [name for name in LATEX_ENGINES if shutil.which(name)]
    report: dict[str, Any] = {
        "status": "ok",
        "stata": {"found": bool(exe), "path": exe},
        "latex": {"found": bool(latex_engines), "engines": latex_engines},
        "ados": [],
        "messages": [],
    }
    if not latex_engines:
        report["messages"].append(
            "No LaTeX engine found; econd2p still writes .tex but cannot COMPILE a PDF "
            "(install latexmk, tectonic, or pdflatex)."
        )
    if not exe:
        report["status"] = "warn"
        report["messages"].append("Stata executable not found; set ECOND2P_STATA or install Stata.")
        return report
    if not run_stata:
        report["messages"].append("Stata executable found; ado checks skipped by --no-stata.")
        return report

    ado_list = " ".join(required)
    code = f"""set more off
capture log close
log using "doctor.log", replace text
display as text "ECOND2P_STATA_OK"
foreach pkg in {ado_list} {{
    capture which `pkg'
    if _rc {{
        display as text "ECOND2P_ADO `pkg' MISSING"
    }}
    else {{
        display as text "ECOND2P_ADO `pkg' OK"
    }}
}}
log close
exit
"""
    try:
        rc, log = _run_stata_do(exe, code)
    except Exception as exc:  # pragma: no cover - depends on local Stata install
        report["status"] = "error"
        report["messages"].append(f"Stata doctor run failed: {exc}")
        return report

    if rc != 0:
        report["status"] = "error"
        report["messages"].append(f"Stata exited with code {rc} during doctor check.")

    for pkg in required:
        if f"ECOND2P_ADO {pkg} OK" in log:
            status = "ok"
        elif f"ECOND2P_ADO {pkg} MISSING" in log:
            status = "missing"
            if report["status"] == "ok":
                report["status"] = "warn"
        else:
            status = "unknown"
            if report["status"] == "ok":
                report["status"] = "warn"
        report["ados"].append({"name": pkg, "status": status})
    return report


def format_report(report: dict[str, Any]) -> str:
    lines = ["econd2p doctor", f"status: {report['status']}"]
    stata = report.get("stata", {})
    lines.append(f"stata: {'found' if stata.get('found') else 'missing'}")
    if stata.get("path"):
        lines.append(f"path: {stata['path']}")
    latex = report.get("latex", {})
    if latex:
        engines = ", ".join(latex.get("engines", [])) or "none"
        lines.append(f"latex: {'found' if latex.get('found') else 'missing'} ({engines})")
    for row in report.get("ados", []):
        lines.append(f"ado {row['name']}: {row['status']}")
    for msg in report.get("messages", []):
        lines.append(f"note: {msg}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    argv = argv or []
    as_json = "--json" in argv
    no_stata = "--no-stata" in argv
    report = check_environment(run_stata=not no_stata)
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_report(report))
    return 0 if report["status"] == "ok" else 1


