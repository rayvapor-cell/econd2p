"""Verdict-gated, design-aware LaTeX writer."""
from __future__ import annotations

import csv
import os
import re
import shutil
import subprocess

from .design import get_design
from .provenance import verify_writer_provenance
from .results import Verdict
from .spec import Spec

_STATUS_TEX = {"PASS": r"\checkmark", "WARN": r"$\sim$", "FAIL": r"$\times$", "NA": "--"}

# Single-pass LaTeX escaping. A dict-driven re.sub avoids the chained-replace
# footgun where an earlier replacement's backslashes/braces get re-processed by
# a later rule. "->" is mapped to a real arrow so check messages read correctly.
_TEX_SPECIAL = {
    "\\": r"\textbackslash{}",
    "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#",
    "_": r"\_", "{": r"\{", "}": r"\}",
    "~": r"\textasciitilde{}", "^": r"\textasciicircum{}",
    "->": r"$\rightarrow$",
}
_TEX_RE = re.compile("|".join(re.escape(token) for token in sorted(_TEX_SPECIAL, key=len, reverse=True)))


def _human(value: str) -> str:
    return value.replace("_", " ")


def _tex(value: str) -> str:
    return _TEX_RE.sub(lambda match: _TEX_SPECIAL[match.group(0)], value or "")


def _human_list(items) -> str:
    return ", ".join(_human(x) for x in items)


def _with_article(value: str) -> str:
    article = "an" if value[:1].lower() in "aeiou" else "a"
    return f"{article} {value}"


def _get(verdict: Verdict, name: str):
    for check in verdict.checks:
        if check.check == name:
            return check
    return None


def _sample_size(results_csv: str | None, design) -> int | None:
    """The headline estimation N, read from the design's baseline result row."""
    if not results_csv or not os.path.isfile(results_csv):
        return None
    try:
        baseline_rows = set(design.battery()[0].result_rows)
    except (IndexError, AttributeError):
        baseline_rows = set()
    try:
        with open(results_csv, newline="", encoding="utf-8-sig") as handle:
            rows = list(csv.DictReader(handle))
    except OSError:
        return None
    for row in rows:
        if row.get("check") in baseline_rows:
            try:
                return int(float(row["n"]))
            except (TypeError, ValueError, KeyError):
                return None
    return None


def _robustness_table(verdict: Verdict) -> str:
    rows = []
    for check in verdict.checks:
        coef = f"{check.coef:.3f}" if check.coef is not None else "--"
        pval = f"{check.p:.3f}" if check.p is not None else "--"
        rows.append(
            f"{_human(check.check)} & {coef} & {pval} & "
            f"{_STATUS_TEX.get(check.status, '')} & {_tex(check.message)} \\\\"
        )
    return (
        "\\begin{table}[t]\n\\centering\n\\small\n"
        "\\caption{Robustness audit for the headline estimate. "
        "PASS/$\\sim$/$\\times$/-- = survives / weakens / fails / requires review.}\n"
        "\\label{tab:robust}\n"
        # tabularx + an X column wraps the long "Reading" text WITHOUT a literal
        # column-width constant (the old p{0.42\linewidth} put a bare 0.42 into
        # the table, which the numeric-provenance scan mistook for fabricated
        # data). With X, the table markup carries no numbers, so the whole table
        # -- including every check message -- stays inside the provenance scan.
        "\\begin{tabularx}{\\linewidth}{lrrcX}\n\\toprule\n"
        "Check & Coef. & $p$ & & Reading \\\\\n\\midrule\n"
        + "\n".join(rows)
        + "\n\\bottomrule\n\\end{tabularx}\n\\end{table}\n"
    )


def _keywords(spec: Spec, design) -> str:
    raw = [design.display_name, _human(spec.treatment), _human(spec.outcome),
           spec.claim.kind, "robustness analysis"]
    seen: list[str] = []
    for item in raw:
        item = (item or "").strip()
        if item and item not in seen:
            seen.append(item)
    return "; ".join(_tex(item) for item in seen)


def _bibliography(design) -> str:
    references = design.references()
    if not references:
        return ""
    items = "\n".join(f"\\bibitem{{{key}}} {_tex(text)}" for key, text in references)
    return ("\\begin{thebibliography}{99}\n" + items + "\n\\end{thebibliography}\n")


def _cite(design) -> str:
    references = design.references()
    if not references:
        return ""
    keys = ", ".join(key for key, _ in references)
    return f" The design-specific procedures follow \\cite{{{keys}}}."


def _data_section(spec: Spec, design, results_csv: str | None) -> str:
    n_obs = _sample_size(results_csv, design)
    sentences: list[str] = []
    if n_obs is not None:
        sentences.append(f"The estimation sample comprises {n_obs} observations.")
    if spec.unit and spec.time:
        sentences.append(
            f"Observations index {_tex(spec.unit)} units over {_tex(spec.time)}."
        )
    controls = _human_list(spec.controls) if spec.controls else "no additional covariates"
    outcome_form = "log" if spec.outcome_is_log else "level"
    treatment_form = "log" if spec.treatment_is_log else "level"
    sentences.append(
        f"The outcome is {_tex(_human(spec.outcome))} (in {outcome_form}s), the focal "
        f"regressor is {_tex(_human(spec.treatment))} (in {treatment_form}s), and the "
        f"analysis conditions on {_tex(controls)}."
    )
    return " ".join(sentences)


def _abstract(spec: Spec, verdict: Verdict, design) -> str:
    base = _get(verdict, "baseline")
    estimate = base.coef if base and base.coef is not None else verdict.headline_coef
    label = spec.claim.label
    method = design.display_name

    if verdict.directive == "null":
        failures = [_human(c.check) for c in verdict.checks if c.status == "FAIL"]
        return (
            f"A baseline {method} suggests a {spec.claim.sign} {spec.claim.kind} of about "
            f"{estimate:.2f} for the {label}. The estimate fails "
            f"{', '.join(failures[:4]) or 'the decisive robustness checks'}. We therefore "
            f"find no robust evidence for the claimed effect within this design."
        )
    if verdict.directive == "conditional":
        return (
            f"A baseline {method} yields a {spec.claim.sign} {spec.claim.kind} of about "
            f"{estimate:.2f} for the {label}. The estimate survives "
            f"{_human_list(verdict.survivors) or 'some checks'} but remains sensitive to "
            f"{_human_list(verdict.core_failures) or 'other specifications'}. We report it "
            f"as design- and specification-conditional."
        )
    if verdict.directive == "escalate":
        reasons = _human_list(verdict.undetermined_reasons) or "unresolved design checks"
        return (
            f"A baseline {method} yields an estimate of about {estimate:.2f} for the "
            f"{label}, but the automated audit cannot resolve {reasons}. The pipeline "
            f"therefore licenses no substantive claim and routes the result for review."
        )
    return (
        f"Using {_with_article(method)}, we estimate a {spec.claim.sign} {spec.claim.kind} of about "
        f"{estimate:.2f} for the {label}. The estimate survives all configured statistical "
        f"gates and is robust within the stated design and sample."
    )


def _results_prose(verdict: Verdict, design) -> str:
    parts: list[str] = []
    baseline = _get(verdict, "baseline")
    if baseline and baseline.coef is not None:
        ptext = f"$p={baseline.p:.3f}$" if baseline.p is not None else "$p$ unavailable"
        parts.append(
            f"The baseline {design.display_name} estimate is {baseline.coef:.3f} "
            f"({ptext}). Table~\\ref{{tab:robust}} reports the design-specific audit."
        )
    verbs = {"PASS": "survives", "WARN": "weakens under", "FAIL": "fails", "NA": "requires review on"}
    for check in verdict.checks:
        if check.check == "baseline":
            continue
        parts.append(
            f"The estimate {verbs.get(check.status, 'is assessed by')} the "
            f"{_human(check.check)} check: {_tex(check.message)}."
        )
    return " ".join(parts)


def _discussion(verdict: Verdict, design) -> str:
    if verdict.directive == "null":
        return (
            f"The decisive failures overturn the baseline reading from the "
            f"{design.display_name}. The appropriate conclusion is a null: the configured "
            f"audit does not support the claimed effect."
        )
    if verdict.directive == "conditional":
        return (
            "The relationship is sensitive to at least one relevant specification or "
            "diagnostic. It should be reported as conditional rather than interpreted as "
            "a stable structural parameter."
        )
    if verdict.directive == "escalate":
        return (
            "At least one required design check is unavailable or unresolved. Human review "
            "must complete or explicitly waive those items before the writer may assert an effect."
        )
    return (
        f"The estimate withstands the configured audit for the {design.display_name}. "
        "This supports a robust design-conditional finding, while substantive identification "
        "assumptions still require explicit argument and cannot be proven by the battery alone."
    )


def write_manuscript(spec: Spec, verdict: Verdict, out_path: str | None = None,
                     results_csv: str | None = None) -> str:
    if out_path is None:
        out_path = os.path.join(spec.workdir, "econd2p_paper.tex")
    if results_csv is None:
        results_csv = os.path.join(spec.workdir, "econd2p_results.csv")

    design = get_design(spec.estimator)
    if verdict.directive == "null":
        title = f"{spec.title_hint}: a robustness reappraisal" if spec.title_hint else "A robustness reappraisal"
    elif verdict.directive == "escalate":
        title = f"{spec.title_hint}: unresolved robustness audit" if spec.title_hint else "Unresolved robustness audit"
    else:
        title = spec.title_hint or "Empirical results"

    strategy = _tex(design.strategy_description(spec))
    battery = _tex(design.battery_description(spec))
    equation = design.estimating_equation(spec)
    data_text = _data_section(spec, design, results_csv)
    abstract_text = _abstract(spec, verdict, design)
    results_text = _results_prose(verdict, design)
    table_text = _robustness_table(verdict)
    discussion_text = _discussion(verdict, design)
    keywords = _keywords(spec, design)
    bibliography = _bibliography(design)
    cite = _cite(design)
    author = _tex(spec.author) if spec.author else "[econd2p auto-draft]"

    # Provenance must cover every author-facing prose block that can carry an
    # empirical number: the user-supplied title/claim label, the abstract, the
    # data sentence (sample size N), results prose, the robustness table,
    # discussion, and summary. The table MUST be scanned: it is the canonical
    # place every check's coef, p, and message is shown -- including the baseline
    # check, whose message appears nowhere else (results_text skips baseline) --
    # so a fabricated number in any check message has to be caught here. The
    # table is safe to scan because _robustness_table now uses a tabularx X
    # column instead of a p{<width>} column, so its markup carries no literal
    # layout constant that could be mistaken for data. The estimating equation,
    # keywords, and bibliography carry only symbols, variable names, or citation
    # years and are excluded from the numeric scan.
    empirical_text = "\n".join((title, spec.claim.label, abstract_text, data_text,
                                results_text, table_text, discussion_text, verdict.summary))
    verify_writer_provenance(verdict, empirical_text, results_csv)
    doc = rf"""\documentclass[12pt]{{article}}
\usepackage[T1]{{fontenc}}
\usepackage[margin=2.5cm]{{geometry}}
\usepackage{{booktabs}}
\usepackage{{tabularx}}
\usepackage{{amsmath}}
\usepackage{{amssymb}}
\usepackage{{setspace}}
\onehalfspacing
\title{{{_tex(title)}}}
\author{{{author}}}
\date{{\today}}
\begin{{document}}
\maketitle

\begin{{abstract}}
\noindent {abstract_text}
\end{{abstract}}

\noindent\textbf{{Keywords:}} {keywords}.

\section{{Introduction}}
We ask whether {_tex(spec.claim.label)} is robust within {_tex(_with_article(design.display_name))}.
The writer is gated by the statistical verdict: it may assert, qualify, reject, or
escalate the headline only as licensed by the design-specific audit.

\section{{Data}}
{data_text}

\section{{Empirical strategy}}
{strategy} {battery}{cite}
\begin{{equation}}
{equation}
\end{{equation}}

\section{{Results}}
{results_text}

{table_text}

\section{{Discussion}}
{discussion_text}

\section{{Conclusion}}
Verdict: \textbf{{{verdict.label}}}. {_tex(verdict.summary)}

{bibliography}\end{{document}}
"""
    with open(out_path, "w", encoding="utf-8") as handle:
        handle.write(doc)
    return out_path


# Engines tried in order: (name, argv builder, number of passes for cross-refs).
_LATEX_ENGINES = (
    ("latexmk", lambda tex: ["latexmk", "-pdf", "-interaction=nonstopmode", "-halt-on-error", tex], 1),
    ("tectonic", lambda tex: ["tectonic", tex], 1),
    ("pdflatex", lambda tex: ["pdflatex", "-interaction=nonstopmode", "-halt-on-error", tex], 2),
    ("xelatex", lambda tex: ["xelatex", "-interaction=nonstopmode", "-halt-on-error", tex], 2),
)


def compile_pdf(tex_path: str, timeout: int = 180) -> dict:
    """Best-effort LaTeX -> PDF compilation.

    The PDF is a bonus artifact: this never raises and never blocks the pipeline.
    When no LaTeX engine is installed it returns ``compiled: False`` with a reason
    rather than failing, so the .tex remains the guaranteed deliverable.
    """
    workdir = os.path.dirname(os.path.abspath(tex_path)) or "."
    tex_name = os.path.basename(tex_path)
    pdf_path = os.path.splitext(tex_path)[0] + ".pdf"
    reason = "no LaTeX engine found (install latexmk, tectonic, or pdflatex for a PDF)"

    if any(shutil.which(name) for name, _, _ in _LATEX_ENGINES) and os.path.isfile(pdf_path):
        try:
            os.remove(pdf_path)  # avoid reporting a stale PDF as freshly compiled
        except OSError:
            pass

    for name, build, passes in _LATEX_ENGINES:
        if not shutil.which(name):
            continue
        proc = None
        try:
            for _ in range(passes):
                proc = subprocess.run(
                    build(tex_name), cwd=workdir,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, timeout=timeout,
                )
        except Exception as exc:  # noqa: BLE001 - best-effort; record and move on
            reason = f"{name} failed: {exc}"
            continue
        if os.path.isfile(pdf_path):
            return {"compiled": True, "engine": name, "pdf": pdf_path, "reason": ""}
        reason = f"{name} exited {proc.returncode if proc else '?'} without producing a PDF"
    return {"compiled": False, "engine": None, "pdf": None, "reason": reason}

