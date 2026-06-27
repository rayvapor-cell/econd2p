"""Research-design registry.

The generator asks the selected Design for Stata code, the scorer asks it how
to interpret tidy rows, and the writer asks it how to describe the method.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Check:
    name: str
    dimension: str
    result_rows: tuple[str, ...]
    kind: str = "statistical_gate"      # statistical_gate | assumption_review
    decisive: bool = False
    inverted: bool = False


class Design:
    name: str
    display_name: str = "econometric design"

    def required_spec_fields(self) -> list[str]:
        return ["unit", "time", "outcome", "treatment", "controls", "cluster"]

    def validate_spec(self, spec: Any) -> list[str]:
        problems: list[str] = []
        for field in self.required_spec_fields():
            if not hasattr(spec, field) or getattr(spec, field) in (None, ""):
                problems.append(f"{self.name} requires spec field {field!r}")
        return problems

    def battery(self) -> list[Check]:
        raise NotImplementedError

    def decisive_checks(self) -> set[str]:
        return {check.dimension for check in self.battery() if check.decisive}

    def check_metadata(self, check_name: str) -> Check | None:
        for check in self.battery():
            if check.name == check_name or check_name in check.result_rows:
                return check
        return None

    def strategy_description(self, spec: Any) -> str:
        return (
            f"The headline parameter links {spec.treatment} to {spec.outcome}, "
            f"conditioning on {', '.join(spec.controls) if spec.controls else 'no additional controls'}."
        )

    def battery_description(self, spec: Any) -> str:
        names = [check.name.replace("_", " ") for check in self.battery()]
        return "The audit includes " + ", ".join(names) + "."

    def estimating_equation(self, spec: Any) -> str:
        """LaTeX math (no surrounding environment) for the headline specification."""
        return r"Y_{i} = \beta\, D_{i} + \gamma' X_{i} + \varepsilon_{i}"

    def references(self) -> tuple[tuple[str, str], ...]:
        """(citekey, full reference) for the canonical methods this design runs."""
        return ()

    def estimation_stata(self, spec: Any) -> str:
        raise NotImplementedError

    def score(self, spec: Any, rows: dict[str, dict]):
        raise NotImplementedError


_REGISTRY: dict[str, Design] = {}
_BUILTINS_LOADED = False


def register_design(design: Design) -> Design:
    _REGISTRY[design.name] = design
    return design


def _load_builtins() -> None:
    global _BUILTINS_LOADED
    if _BUILTINS_LOADED:
        return
    from .designs import panel_fe  # noqa: F401
    from .designs import did  # noqa: F401
    try:
        from .designs import iv  # noqa: F401
    except ImportError:
        pass
    try:
        from .designs import cross_section  # noqa: F401
    except ImportError:
        pass
    _BUILTINS_LOADED = True


def get_design(name: str) -> Design:
    _load_builtins()
    try:
        return _REGISTRY[name]
    except KeyError as exc:
        known = ", ".join(sorted(_REGISTRY)) or "none"
        raise ValueError(f"unknown design/estimator {name!r}; registered designs: {known}") from exc
