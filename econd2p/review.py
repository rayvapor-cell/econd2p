"""Bounded cross-model adversarial review with explicit votes."""
from __future__ import annotations

import os
import re
import shutil
import subprocess

import requests

from .design import get_design
from .results import Verdict
from .spec import Spec

PROXY_BASE = os.environ.get("ECOND2P_PROXY_BASE", "").rstrip("/")  # OpenAI-compatible proxy base URL, e.g. https://your-proxy.example
GEMINI_URL = f"{PROXY_BASE}/gemini/v1/chat/completions"
CLAUDE_URL = f"{PROXY_BASE}/claude/v1/chat/completions"
GPT_MODEL = os.environ.get("ECOND2P_GPT", "gpt-5.5")
GEMINI_MODEL = os.environ.get("ECOND2P_GEMINI", "gemini-3.5-flash")
CLAUDE_MODEL = os.environ.get("ECOND2P_CLAUDE", "claude-opus-4-8")


def build_review_prompt(spec: Spec, verdict: Verdict, seam: str = "results",
                        manuscript: str | None = None) -> str:
    design = get_design(spec.estimator)
    lines = [
        "You are an adversarial econometrics referee. CONTEST the conclusion rather than rubber-stamp it.",
        "Be concrete and brief.",
        "",
        f"DESIGN: {design.display_name}. {design.strategy_description(spec)}",
        f"CLAIM: {spec.claim.label} = {spec.claim.magnitude} ({spec.claim.sign} {spec.claim.kind}).",
        "",
        "ROBUSTNESS AUDIT:",
    ]
    for check in verdict.checks:
        ptext = f", p={check.p:.3f}" if check.p is not None else ""
        coef = f"{check.coef:.3f}" if check.coef is not None else "--"
        lines.append(f"  [{check.status}] {check.check}: coef={coef}{ptext} -- {check.message}")
    lines += [
        "",
        f"TOOL VERDICT: {verdict.label} (directive: {verdict.directive}).",
        f"survives: {', '.join(verdict.survivors) or 'none'}",
        f"core failures: {', '.join(verdict.core_failures) or 'none'}",
        f"undetermined: {', '.join(verdict.undetermined_reasons) or 'none'}",
        "",
        "Answer:",
        "1. Is the verdict correct, too harsh, or too lenient?",
        "2. What specific missing test could change it?",
        "3. Which assumption-review item is most vulnerable?",
        "End with a standalone line beginning exactly AGREE or DISAGREE, followed by the single most important next test.",
    ]
    if manuscript:
        lines += ["", "=== DRAFT MANUSCRIPT ===", manuscript]
    return "\n".join(lines)


def parse_vote(report: str) -> str | None:
    """Read the final standalone verdict line.

    A line must BEGIN with the vote token (after stripping bullets/markers), as
    the prompt instructs. Embedded mentions such as "I DISAGREE that we should
    AGREE" or "do not agree" are ignored rather than misparsed into a flipped
    vote; when no clean verdict line is found we return None so the caller asks
    again or relays, instead of guessing.
    """
    found: list[str] = []
    for line in (report or "").splitlines():
        stripped = line.strip().lstrip("*#->•. \t")
        match = re.match(r"(DISAGREE|AGREE)\b", stripped, flags=re.IGNORECASE)
        if match:
            found.append(match.group(1).upper())
    return found[-1] if found else None


def call_gpt(prompt: str, timeout: int = 420) -> str:
    codex = shutil.which("codex") or "codex"
    process = subprocess.run(
        [codex, "exec", "--skip-git-repo-check", "-m", GPT_MODEL],
        input=prompt, capture_output=True, text=True, timeout=timeout,
        shell=(codex == "codex"),
    )
    if process.returncode != 0:
        raise RuntimeError(f"codex exit {process.returncode}: {process.stderr[:400]}")
    output = process.stdout
    if "\ncodex\n" in output:
        output = output.split("\ncodex\n", 1)[1]
    return output.split("\ntokens used", 1)[0].strip()


def _openai_chat(url: str, model: str, prompt: str, timeout: int = 300) -> str:
    key = os.environ.get("OPENAI_API_KEY", "")
    if not key:
        raise RuntimeError("OPENAI_API_KEY not set")
    response = requests.post(
        url,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json={"model": model, "temperature": 0.3, "messages": [{"role": "user", "content": prompt}]},
        timeout=timeout,
    )
    response.raise_for_status()
    return response.json()["choices"][0]["message"]["content"].strip()


def call_gemini(prompt: str, timeout: int = 300) -> str:
    return _openai_chat(GEMINI_URL, GEMINI_MODEL, prompt, timeout)


def call_claude(prompt: str, timeout: int = 300) -> str:
    return _openai_chat(CLAUDE_URL, CLAUDE_MODEL, prompt, timeout)


_BACKENDS = {"gpt": call_gpt, "gemini": call_gemini, "claude": call_claude}


def review(spec: Spec, verdict: Verdict, seam: str = "results",
           manuscript: str | None = None, backends=None) -> dict[str, dict]:
    prompt = build_review_prompt(spec, verdict, seam, manuscript)
    backend_map = backends or _BACKENDS
    results: dict[str, dict] = {}
    relay_needed: list[str] = []

    for name in spec.reviewers:
        function = backend_map.get(name)
        if function is None:
            results[name] = {"ok": False, "error": "review backend not configured", "attempts": 0, "vote": None}
            relay_needed.append(name)
            continue

        last_error = ""
        reports: list[str] = []
        vote = None
        for attempt in range(1, spec.review_max_rounds + 1):
            try:
                round_prompt = prompt if attempt == 1 else prompt + "\n\nYour prior response lacked a parseable final vote. End with AGREE or DISAGREE."
                report = function(round_prompt)
                reports.append(report)
                vote = parse_vote(report)
                if vote:
                    break
            except Exception as exc:  # noqa: BLE001
                last_error = str(exc)[:300]

        if reports:
            results[name] = {"ok": True, "report": reports[-1], "attempts": len(reports), "vote": vote}
            if vote is None:
                relay_needed.append(name)
        else:
            results[name] = {"ok": False, "error": last_error or "review failed", "attempts": spec.review_max_rounds, "vote": None}
            relay_needed.append(name)

    if relay_needed:
        relay = os.path.join(spec.workdir, f"econd2p_review_{seam}.txt")
        with open(relay, "w", encoding="utf-8") as handle:
            handle.write(prompt)
        results["_relay"] = {"file": relay, "for": relay_needed}

    votes = [row.get("vote") for name, row in results.items() if not name.startswith("_") and row.get("vote")]
    agree = sum(vote == "AGREE" for vote in votes)
    disagree = sum(vote == "DISAGREE" for vote in votes)
    results["_summary"] = {
        "agree": agree,
        "disagree": disagree,
        "unparsed_or_unreachable": len(spec.reviewers) - len(votes),
        "threshold": spec.review_disagree_threshold,
        "needs_escalation": disagree >= spec.review_disagree_threshold,
    }
    return results
