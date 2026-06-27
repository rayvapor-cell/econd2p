"""Cross-sectional OLS design profile."""
from __future__ import annotations

import os

from ..design import Check, Design, register_design
from ..results import CheckResult, Verdict

SIG = 0.05
MARGINAL = 0.10
MAG_RETAIN = 0.50

_TEMPLATE = r"""*==================================================================
* econd2p_gen.do  --  AUTO-GENERATED cross-sectional OLS battery
* project: @PROJECT@
*==================================================================
clear all
set more off
cd "@WORKDIR@"
* Batch mode (stata -b / stata /e) auto-creates econd2p_gen.log next to the
* do-file; do NOT open a same-named log here or it collides (r(608)).

capture which psacalc
if _rc capture ssc install psacalc, replace

import delimited "@DATA@", clear case(preserve)

tempname pf
postfile `pf' str24 check double coef double se double cl_p double wcr_p ///
    double lo double hi double aux double n using "econd2p_results.dta", replace

*------------------------------------------------------------------
* Robust OLS baseline
*------------------------------------------------------------------
capture regress @OUTCOME@ @TREAT@ @CONTROLS@, @VCE@
if !_rc {
    local b = _b[@TREAT@]
    local s = _se[@TREAT@]
    qui test @TREAT@
    local p = r(p)
    local r2 = e(r2)
    post `pf' ("ols_base") (`b') (`s') (`p') (.) (.) (.) (`r2') (e(N))

    local adjp = min(1, `p' * @MULTIPLE_M@)
    post `pf' ("multiple_testing") (`b') (`s') (`adjp') (.) (.) (.) (@MULTIPLE_M@) (e(N))

    * Oster delta and Cook's distance both require a plain (non-robust) regress:
    * psacalc errors after vce(robust) and needs Rmax<=1, and predict, cooksd is
    * not allowed after a robust VCE. Use Oster's Rmax = min(Pi * R2, 1).
    capture regress @OUTCOME@ @TREAT@ @CONTROLS@
    if !_rc {
        local rmax = min(@RMAX@ * e(r2), 1)
        capture psacalc delta @TREAT@, rmax(`rmax')
        if !_rc {
            local delta = .
            capture local delta = r(delta)
            post `pf' ("oster_delta") (.) (.) (.) (.) (.) (.) (`delta') (e(N))
        }

        capture predict double _cook, cooksd
        if !_rc {
            capture egen double _cook_cut = pctile(_cook), p(@KEEP_PERCENTILE@)
            capture summarize _cook_cut, meanonly
            local cutoff = r(mean)
            capture regress @OUTCOME@ @TREAT@ @CONTROLS@ if _cook <= `cutoff', @VCE@
            if !_rc {
                qui test @TREAT@
                post `pf' ("influence_trim") (_b[@TREAT@]) (_se[@TREAT@]) (r(p)) (.) (.) (.) (.) (e(N))
            }
        }
    }
}

*------------------------------------------------------------------
* Functional-form alternative: PPML on a nonnegative outcome
*------------------------------------------------------------------
capture poisson @OUTCOME@ @TREAT@ @CONTROLS@, @VCE@
if !_rc {
    qui test @TREAT@
    post `pf' ("functional_form") (_b[@TREAT@]) (_se[@TREAT@]) (r(p)) (.) (.) (.) (.) (e(N))
}

*------------------------------------------------------------------
* Placebo outcome
*------------------------------------------------------------------
capture regress @PLACEBO_OUTCOME@ @TREAT@ @CONTROLS@, @VCE@
if !_rc {
    qui test @TREAT@
    post `pf' ("placebo_outcome") (_b[@TREAT@]) (_se[@TREAT@]) (r(p)) (.) (.) (.) (.) (e(N))
}

postclose `pf'
use "econd2p_results.dta", clear
export delimited using "econd2p_results.csv", replace
list, clean noobs
"""


def _f(row: dict, key: str):
    value = row.get(key, "")
    if value is None or value == "":
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _fmt(value: float | None) -> str:
    return "NA" if value is None else f"{value:.3f}"


class CrossSectionDesign(Design):
    name = "cross_section"
    display_name = "cross-sectional OLS design"

    def required_spec_fields(self) -> list[str]:
        return ["outcome", "treatment", "controls"]

    def validate_spec(self, spec) -> list[str]:
        problems = super().validate_spec(spec)
        params = spec.design_params or {}
        if not params.get("placebo_outcome"):
            problems.append("cross_section requires design_params.placebo_outcome")
        if float(params.get("influence_trim_percent", 1.0)) <= 0:
            problems.append("cross_section influence_trim_percent must be positive")
        return problems

    def strategy_description(self, spec) -> str:
        inference = f"clustered on {spec.cluster}" if spec.cluster else "heteroskedasticity-robust"
        return (
            f"We estimate the cross-sectional relationship between {spec.treatment} and "
            f"{spec.outcome}, condition on {', '.join(spec.controls)}, and use {inference} inference."
        )

    def battery_description(self, spec) -> str:
        return (
            "The audit compares a PPML functional form, a placebo outcome, influential-"
            "observation trimming, Oster's delta, and a multiple-testing adjustment. "
            "Selection on unobservables remains an assumption-review item."
        )

    def estimating_equation(self, spec) -> str:
        return r"Y_{i} = \beta\, D_{i} + \gamma' X_{i} + \varepsilon_{i}"

    def references(self) -> tuple[tuple[str, str], ...]:
        return (
            ("oster2019", "Oster, E. (2019). Unobservable Selection and Coefficient Stability: Theory and Evidence. Journal of Business & Economic Statistics, 37(2), 187-204."),
            ("white1980", "White, H. (1980). A Heteroskedasticity-Consistent Covariance Matrix Estimator and a Direct Test for Heteroskedasticity. Econometrica, 48(4), 817-838."),
        )

    def battery(self) -> list[Check]:
        return [
            Check("baseline", "baseline", ("ols_base",)),
            Check("functional_form", "functional_form", ("functional_form",), decisive=True),
            Check("placebo_outcome", "placebo", ("placebo_outcome",), decisive=True, inverted=True),
            Check("influence_trim", "influence", ("influence_trim",)),
            Check("oster_delta", "selection_sensitivity", ("oster_delta",)),
            Check("multiple_testing", "multiple_testing", ("multiple_testing",)),
            Check("selection_unobservables", "selection_unobservables", (), kind="assumption_review"),
        ]

    def estimation_stata(self, spec) -> str:
        params = spec.design_params or {}
        trim = float(params.get("influence_trim_percent", 1.0))
        keep_percentile = max(50, min(99.9, 100.0 - trim))
        vce = f"vce(cluster {spec.cluster})" if spec.cluster else "vce(robust)"
        replacements = {
            "@PROJECT@": spec.project,
            "@WORKDIR@": os.path.abspath(spec.workdir).replace("\\", "/"),
            "@DATA@": spec.data,
            "@OUTCOME@": spec.outcome,
            "@TREAT@": spec.treatment,
            "@CONTROLS@": " ".join(spec.controls),
            "@PLACEBO_OUTCOME@": params.get("placebo_outcome", "placebo_outcome"),
            "@VCE@": vce,
            "@RMAX@": str(float(params.get("oster_rmax", 1.3))),
            "@MULTIPLE_M@": str(int(params.get("multiple_testing_m", 1))),
            "@KEEP_PERCENTILE@": f"{keep_percentile:g}",
        }
        output = _TEMPLATE
        for key, value in replacements.items():
            output = output.replace(key, value)
        return output

    def score(self, spec, rows: dict[str, dict]) -> Verdict:
        want_negative = spec.claim.sign == "negative"

        def same_sign(value: float | None) -> bool:
            if value is None:
                return False
            return value < 0 if want_negative else value > 0

        checks: list[CheckResult] = []
        failures: list[str] = []
        survivors: list[str] = []
        undetermined: list[str] = []

        baseline = rows.get("ols_base", {})
        raw_b0 = _f(baseline, "coef")
        b0 = raw_b0 if raw_b0 is not None else 0.0
        bp = _f(baseline, "cl_p")
        if raw_b0 is None:
            checks.append(CheckResult("baseline", "NA", "OLS baseline estimate not produced"))
            undetermined.append("baseline")
        else:
            checks.append(CheckResult(
                "baseline",
                "PASS" if same_sign(b0) and bp is not None and bp < SIG else "WARN",
                f"robust OLS {spec.claim.kind} = {b0:.3f} (p={_fmt(bp)})",
                b0, bp,
            ))

        functional = rows.get("functional_form")
        if functional:
            coefficient = _f(functional, "coef")
            pvalue = _f(functional, "cl_p")
            # PPML returns a semi-elasticity, not the OLS level coefficient, so the
            # functional-form check turns on sign and significance, not on a
            # magnitude comparison against the level estimate (different scales).
            if not same_sign(coefficient) or pvalue is None or pvalue >= MARGINAL:
                checks.append(CheckResult("functional_form", "FAIL", f"functional-form alternative does not support the claim ({_fmt(coefficient)}, p={_fmt(pvalue)})", coefficient, pvalue))
                failures.append("functional_form")
            else:
                checks.append(CheckResult("functional_form", "PASS", f"functional-form alternative agrees in sign and significance ({_fmt(coefficient)}, p={_fmt(pvalue)})", coefficient, pvalue))
                survivors.append("functional_form")
        else:
            checks.append(CheckResult("functional_form", "NA", "functional-form result not produced"))
            undetermined.append("functional_form")

        placebo = rows.get("placebo_outcome")
        if placebo:
            coefficient = _f(placebo, "coef")
            pvalue = _f(placebo, "cl_p")
            if pvalue is not None and pvalue < SIG:
                checks.append(CheckResult("placebo_outcome", "FAIL", f"treatment predicts the placebo outcome ({_fmt(coefficient)}, p={pvalue:.3f})", coefficient, pvalue))
                failures.append("placebo")
            elif pvalue is not None and pvalue < MARGINAL:
                checks.append(CheckResult("placebo_outcome", "WARN", f"placebo outcome is marginally related to treatment (p={pvalue:.3f})", coefficient, pvalue))
                survivors.append("placebo")
            else:
                checks.append(CheckResult("placebo_outcome", "PASS", f"placebo outcome is null (p={_fmt(pvalue)})", coefficient, pvalue))
                survivors.append("placebo")
        else:
            checks.append(CheckResult("placebo_outcome", "NA", "placebo-outcome result not produced"))
            undetermined.append("placebo")

        influence = rows.get("influence_trim")
        if influence:
            coefficient = _f(influence, "coef")
            pvalue = _f(influence, "cl_p")
            if not same_sign(coefficient) or pvalue is None or pvalue >= MARGINAL:
                checks.append(CheckResult("influence_trim", "FAIL", f"estimate is sensitive to influential observations ({_fmt(coefficient)}, p={_fmt(pvalue)})", coefficient, pvalue))
                failures.append("influence")
            elif raw_b0 and abs(coefficient) < MAG_RETAIN * abs(b0):
                checks.append(CheckResult("influence_trim", "WARN", f"influence trimming materially shrinks the estimate ({coefficient:.3f})", coefficient, pvalue))
            else:
                checks.append(CheckResult("influence_trim", "PASS", f"estimate survives influence trimming ({coefficient:.3f}, p={pvalue:.3f})", coefficient, pvalue))
                survivors.append("influence")
        else:
            checks.append(CheckResult("influence_trim", "NA", "influence-trim result not produced"))

        oster = rows.get("oster_delta")
        delta = _f(oster or {}, "aux")
        if delta is None:
            checks.append(CheckResult("oster_delta", "NA", "Oster delta not produced; sensitivity remains unquantified"))
        elif abs(delta) < 1.0:
            checks.append(CheckResult("oster_delta", "WARN", f"Oster delta={delta:.2f}, indicating sensitivity to proportional selection", extra={"delta": delta}))
        else:
            checks.append(CheckResult("oster_delta", "PASS", f"Oster delta={delta:.2f}; this is informative, not proof against omitted variables", extra={"delta": delta}))
            survivors.append("selection_sensitivity")

        multiple = rows.get("multiple_testing")
        if multiple:
            adjusted_p = _f(multiple, "cl_p")
            coefficient = _f(multiple, "coef")
            if adjusted_p is None or adjusted_p >= MARGINAL:
                checks.append(CheckResult("multiple_testing", "WARN", f"multiplicity-adjusted p-value is {_fmt(adjusted_p)}", coefficient, adjusted_p))
            else:
                checks.append(CheckResult("multiple_testing", "PASS", f"claim survives multiplicity adjustment (p={adjusted_p:.3f})", coefficient, adjusted_p))
                survivors.append("multiple_testing")

        checks.append(CheckResult(
            "selection_unobservables", "NA",
            "selection on unobservables cannot be ruled out by OLS sensitivity statistics and requires substantive review",
        ))

        decisive = self.decisive_checks()
        if decisive & set(failures):
            label, directive = "FAILED", "null"
        elif undetermined:
            label, directive = "UNDETERMINED", "escalate"
        elif failures or any(check.status in ("FAIL", "WARN") for check in checks):
            label, directive = "FRAGILE", "conditional"
        else:
            label, directive = "ROBUST", "assert"

        summary = (
            f"Headline {spec.claim.kind} = {b0:.3f}. Verdict: {label}. "
            f"core failures: {', '.join(failures) if failures else 'none'}; "
            f"undetermined: {', '.join(undetermined) if undetermined else 'none'}; "
            f"survives: {', '.join(sorted(set(survivors))) if survivors else 'none'}."
        )
        return Verdict(label, directive, b0, checks, failures, sorted(set(survivors)), summary, undetermined)


register_design(CrossSectionDesign())
