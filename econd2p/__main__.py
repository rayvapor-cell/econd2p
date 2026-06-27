"""Command-line interface for econd2p."""
from __future__ import annotations

import sys

from .pipeline import run


def _usage() -> str:
    return (
        "usage:\n"
        "  python -m econd2p <config.yaml> [--no-stata] [--no-review] [--force-stata] [--no-compile]\n"
        "  python -m econd2p doctor [--json] [--no-stata]\n"
        "  python -m econd2p explore <data.csv> [--out <profile.json>]\n"
        "  python -m econd2p propose <data.csv> <question> [--workdir DIR] [--no-llm] [--run]"
    )


def _print_decisions(report: dict) -> None:
    for decision in report.get("decisions", []):
        if not decision:
            continue
        print(f"DECISION JSON: {decision.get('json', '--')}")
        print(f"DECISION TEXT: {decision.get('text', '--')}")


def main(argv: list[str]) -> int:
    if argv and argv[0] == "doctor":
        from .doctor import main as doctor_main
        return doctor_main(argv[1:])
    if argv and argv[0] == "explore":
        from .explore import main as explore_main
        return explore_main(argv[1:])
    if argv and argv[0] == "propose":
        from .propose import main as propose_main
        return propose_main(argv[1:])

    arguments = [arg for arg in argv if not arg.startswith("--")]
    flags = {arg for arg in argv if arg.startswith("--")}
    if not arguments:
        print(_usage())
        return 2

    report = run(
        arguments[0],
        run_stata="--no-stata" not in flags,
        do_review="--no-review" not in flags,
        force_stata="--force-stata" in flags,
        compile_tex="--no-compile" not in flags,
    )
    status = report.get("status")
    if status not in ("ok", "needs_decision"):
        print(f"[{status}] {report.get('message', '')}")
        _print_decisions(report)
        return 1
    if "verdict" not in report:
        print(f"[{status}] {report.get('message', '')}")
        _print_decisions(report)
        return 1

    verdict = report["verdict"]
    standards = report.get("standards") or {}
    print("=" * 72)
    print(f"PROJECT : {report['project']}")
    print(f"VERDICT : {verdict['label']}   (writer directive: {verdict['directive']})")
    print(f"SUMMARY : {verdict['summary']}")
    if standards:
        gate = "PASS" if standards.get("gate_passed") else "FAIL"
        print(f"STANDARD: {gate}   ({standards.get('name', 'unknown')})")
        if standards.get("failures"):
            print(f"FAILED  : {', '.join(standards['failures'])}")
        if standards.get("review_items"):
            print(f"REVIEW  : {', '.join(standards['review_items'])}")
    if report.get("contract_issues"):
        print(f"CONTRACT: {len(report['contract_issues'])} issue(s); see econd2p_report.json")
    print("-" * 72)
    for check in verdict["checks"]:
        pvalue = f"p={check['p']:.3f}" if check.get("p") is not None else "p=--"
        print(f"  [{check['status']:4}] {check['check']:24} {pvalue:10} {check['message']}")
    print("-" * 72)
    print(f"MANUSCRIPT : {report.get('manuscript') or '-- (not written)'}")
    compile_info = report.get("compile")
    if compile_info:
        if compile_info.get("compiled"):
            print(f"PDF        : {compile_info['pdf']} ({compile_info['engine']})")
        else:
            print(f"PDF        : not produced ({compile_info.get('reason', 'n/a')})")
    print(f"CHECKS     : {report.get('checks_json')}")
    print(f"VERDICT    : {report.get('verdict_json')}")
    print(f"STANDARDS  : {report.get('standards_json')}")

    for name, review in report.get("reviews", {}).items():
        if name == "_relay":
            print(f"REVIEW relay: {review['for']} -> {review['file']}")
        elif name == "_summary":
            print(f"REVIEW votes: agree={review['agree']} disagree={review['disagree']} unresolved={review['unparsed_or_unreachable']}")
        elif review.get("ok"):
            print(f"REVIEW {name}: {review.get('vote') or 'UNPARSED'} ({len(review.get('report', ''))} chars)")
        else:
            print(f"REVIEW {name}: FAILED ({review.get('error', '')})")

    _print_decisions(report)
    return 1 if status == "needs_decision" else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
