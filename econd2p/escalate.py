"""Structured escalation packets for decisions that require a human."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from typing import Any

from .contracts import SCHEMA_VERSION


@dataclass
class Decision:
    step: str
    question: str
    context: dict[str, Any] = field(default_factory=dict)
    observed: dict[str, Any] = field(default_factory=dict)
    options: list[dict[str, Any]] = field(default_factory=list)
    recommended_default: str = ""
    artifacts: list[str] = field(default_factory=list)


def _safe_step(step: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in step)


def write_decision(workdir: str, decision: Decision) -> dict[str, str]:
    os.makedirs(workdir, exist_ok=True)
    stem = f"econd2p_decision_{_safe_step(decision.step)}"
    json_path = os.path.join(workdir, stem + ".json")
    text_path = os.path.join(workdir, stem + ".txt")

    payload = asdict(decision)
    payload["schema_version"] = SCHEMA_VERSION
    with open(json_path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)

    lines = [
        f"STEP: {decision.step}",
        f"QUESTION: {decision.question}",
        "",
        "CONTEXT:",
        json.dumps(decision.context, ensure_ascii=False, indent=2),
        "",
        "OBSERVED:",
        json.dumps(decision.observed, ensure_ascii=False, indent=2),
        "",
        "OPTIONS:",
    ]
    for index, option in enumerate(decision.options, start=1):
        lines.append(f"{index}. {option.get('label', option.get('id', 'option'))}: {option.get('description', '')}")
    lines += ["", f"RECOMMENDED DEFAULT: {decision.recommended_default}", "", "ARTIFACTS:"]
    lines.extend(decision.artifacts or ["none"])
    with open(text_path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")

    return {"json": json_path, "text": text_path}
