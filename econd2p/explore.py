"""Metadata-only CSV exploration for the econd2p front half."""
from __future__ import annotations

import csv
import json
import math
import os
import statistics
from typing import Any

from .contracts import SCHEMA_VERSION

MISSING = {"", ".", "na", "nan", "null", "none", "n/a"}


def _is_missing(value: str | None) -> bool:
    return value is None or value.strip().lower() in MISSING


def _numeric(values: list[str]) -> tuple[bool, list[float]]:
    numbers: list[float] = []
    for value in values:
        if _is_missing(value):
            continue
        try:
            number = float(value)
        except ValueError:
            return False, []
        if math.isfinite(number):
            numbers.append(number)
    return bool(numbers), numbers


def _column_profile(name: str, values: list[str]) -> dict[str, Any]:
    nonmissing = [value for value in values if not _is_missing(value)]
    is_numeric, numbers = _numeric(values)
    profile: dict[str, Any] = {
        "name": name,
        "dtype": "numeric" if is_numeric else "string",
        "n_missing": len(values) - len(nonmissing),
        "n_unique": len(set(nonmissing)),
    }
    if numbers:
        profile["summary"] = {
            "mean": statistics.fmean(numbers),
            "sd": statistics.stdev(numbers) if len(numbers) > 1 else 0.0,
            "min": min(numbers),
            "max": max(numbers),
        }
    else:
        profile["summary"] = {"min_length": min((len(v) for v in nonmissing), default=0),
                              "max_length": max((len(v) for v in nonmissing), default=0)}
    return profile


def _candidate_roles(columns: list[dict[str, Any]]) -> dict[str, list[str]]:
    names = [column["name"] for column in columns]
    lower = {name: name.lower() for name in names}
    time = [name for name in names if lower[name] in {"year", "time", "date", "wave"} or "year" in lower[name]]
    unit = [name for name in names if lower[name] in {"id", "unit", "province", "state", "county", "firm", "school"}
            or lower[name].endswith("_id")]
    numeric = [column["name"] for column in columns if column["dtype"] == "numeric"]
    substantive = [name for name in numeric if name not in set(time + unit)]
    return {
        "unit": unit,
        "time": time,
        "outcome": substantive,
        "treatment": substantive,
        "controls": substantive,
    }


def _identity_traps(fieldnames: list[str], rows: list[dict[str, str]], numeric_names: list[str]) -> list[dict[str, Any]]:
    traps: list[dict[str, Any]] = []
    names = numeric_names[:25]
    vectors: dict[str, list[float | None]] = {}
    for name in names:
        vector: list[float | None] = []
        for row in rows:
            value = row.get(name, "")
            try:
                vector.append(None if _is_missing(value) else float(value))
            except ValueError:
                vector.append(None)
        vectors[name] = vector

    for i, left in enumerate(names):
        for right in names[i + 1:]:
            pairs = [(a, b) for a, b in zip(vectors[left], vectors[right]) if a is not None and b is not None]
            if len(pairs) >= 3 and all(abs(a - b) <= 1e-10 * (1 + max(abs(a), abs(b))) for a, b in pairs):
                traps.append({"type": "duplicate_numeric", "expression": f"{left} == {right}", "max_abs_error": 0.0})

    for target in names:
        others = [name for name in names if name != target]
        for index, left in enumerate(others):
            for right in others[index + 1:]:
                valid = [(y, a, b) for y, a, b in zip(vectors[target], vectors[left], vectors[right])
                         if y is not None and a is not None and b is not None]
                if len(valid) < 5:
                    continue
                for operator, compute in (("+", lambda a, b: a + b), ("-", lambda a, b: a - b)):
                    errors = [abs(y - compute(a, b)) for y, a, b in valid]
                    scale = max(1.0, max(abs(y) for y, _, _ in valid))
                    max_error = max(errors)
                    if max_error <= 1e-8 * scale:
                        expression = f"{target} == {left} {operator} {right}"
                        if not any(trap["expression"] == expression for trap in traps):
                            traps.append({"type": "linear_identity", "expression": expression, "max_abs_error": max_error})
    return traps[:100]


def explore_csv(path: str, out_path: str | None = None) -> dict[str, Any]:
    with open(path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError("CSV has no header")
        rows = list(reader)
        fieldnames = list(reader.fieldnames)

    values = {name: [row.get(name, "") for row in rows] for name in fieldnames}
    columns = [_column_profile(name, values[name]) for name in fieldnames]
    candidates = _candidate_roles(columns)
    unit = candidates["unit"][0] if candidates["unit"] else None
    time = candidates["time"][0] if candidates["time"] else None

    structure = "cross_section"
    if unit and time:
        unit_values = [row.get(unit, "") for row in rows if not _is_missing(row.get(unit, ""))]
        unique_pairs = {(row.get(unit, ""), row.get(time, "")) for row in rows}
        if len(set(unit_values)) < len(unit_values) and len(unique_pairs) == len(rows):
            structure = "panel"

    numeric_names = [column["name"] for column in columns if column["dtype"] == "numeric"]
    # Prioritize substantive (candidate-role) columns so the identity-trap scan's
    # column cap never silently skips a focal outcome/treatment on wide datasets.
    substantive = set(candidates.get("outcome", []))
    numeric_names = ([name for name in numeric_names if name in substantive]
                     + [name for name in numeric_names if name not in substantive])
    profile = {
        "schema_version": SCHEMA_VERSION,
        "source": {"path": os.path.abspath(path), "basename": os.path.basename(path)},
        "n_rows": len(rows),
        "n_columns": len(fieldnames),
        "structure": structure,
        "unit_var": unit,
        "time_var": time,
        "columns": columns,
        "identity_traps": _identity_traps(fieldnames, rows, numeric_names),
        "candidate_roles": candidates,
        "privacy": {"raw_rows_included": False, "summary_includes_extreme_values": True,
                    "note": "min/max are local-only; econd2p.propose strips extremes before any external call"},
    }
    destination = out_path or os.path.join(os.path.dirname(os.path.abspath(path)), "econd2p_profile.json")
    with open(destination, "w", encoding="utf-8") as handle:
        json.dump(profile, handle, ensure_ascii=False, indent=2)
    profile["artifact"] = destination
    return profile


def main(argv: list[str] | None = None) -> int:
    argv = argv or []
    if not argv:
        print("usage: python -m econd2p explore <data.csv> [--out <profile.json>]")
        return 2
    path = argv[0]
    out_path = None
    if "--out" in argv:
        index = argv.index("--out")
        if index + 1 >= len(argv):
            raise ValueError("--out requires a path")
        out_path = argv[index + 1]
    profile = explore_csv(path, out_path)
    print(profile["artifact"])
    print(f"structure={profile['structure']} rows={profile['n_rows']} columns={profile['n_columns']} identities={len(profile['identity_traps'])}")
    return 0
