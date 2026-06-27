"""Instrumental-variables design profile."""
from __future__ import annotations

import os

from ..design import Check, Design, register_design
from ..results import CheckResult, Verdict

SIG = 0.05
MARGINAL = 0.10
MAG_RETAIN = 0.50

_TEMPLATE = r"""*==================================================================
* econd2p_gen.do  --  AUTO-GENERATED IV robustness battery
* project: @PROJECT@
*==================================================================
clear all
set more off
cd "@WORKDIR@"
* Batch mode (stata -b / stata /e) auto-creates econd2p_gen.log next to the
* do-file; do NOT open a same-named log here or it collides (r(608)).

foreach p in ftools reghdfe ivreg2 ivreghdfe ranktest weakivtest rivtest {
    capture which `p'
    if _rc capture ssc install `p', replace
}

import delimited "@DATA@", clear case(preserve)
xtset @UNIT@ @TIME@

tempname pf
postfile `pf' str24 check double coef double se double cl_p double wcr_p ///
    double lo double hi double aux double n using "econd2p_results.dta", replace

*------------------------------------------------------------------
* 2SLS baseline and effective first-stage F
*------------------------------------------------------------------
capture ivreghdfe @OUTCOME@ @CONTROLS@ (@TREAT@ = @INSTRUMENTS@), ///
    absorb(@ABSORB@) cluster(@CLUSTER@) first
if !_rc {
    local c = _b[@TREAT@]
    local s = _se[@TREAT@]
    qui test @TREAT@
    local p = r(p)
    local wf = .
    capture local wf = e(widstat)
    post `pf' ("iv_2sls") (`c') (`s') (`p') (.) (.) (.) (.) (e(N))
    post `pf' ("first_stage") (.) (.) (.) (.) (.) (.) (`wf') (e(N))

    local jp = .
    capture local jp = e(jp)
    post `pf' ("hansen_j") (.) (.) (`jp') (.) (.) (.) (.) (e(N))

    capture rivtest @TREAT@, null(0)
    if !_rc {
        local arp = .
        capture local arp = r(ar_p)
        post `pf' ("anderson_rubin") (`c') (`s') (`arp') (.) (.) (.) (.) (e(N))
    }
}

*------------------------------------------------------------------
* LIML alternative estimator
*------------------------------------------------------------------
capture ivreghdfe @OUTCOME@ @CONTROLS@ (@TREAT@ = @INSTRUMENTS@), ///
    absorb(@ABSORB@) cluster(@CLUSTER@) liml
if !_rc {
    qui test @TREAT@
    post `pf' ("liml") (_b[@TREAT@]) (_se[@TREAT@]) (r(p)) (.) (.) (.) (.) (e(N))
}

*------------------------------------------------------------------
* Reduced form and OLS comparison
*------------------------------------------------------------------
capture reghdfe @OUTCOME@ @PRIMARY_INSTRUMENT@ @CONTROLS@, ///
    absorb(@ABSORB@) vce(cluster @CLUSTER@)
if !_rc {
    qui test @PRIMARY_INSTRUMENT@
    post `pf' ("reduced_form") (_b[@PRIMARY_INSTRUMENT@]) (_se[@PRIMARY_INSTRUMENT@]) (r(p)) (.) (.) (.) (.) (e(N))
}

capture reghdfe @OUTCOME@ @TREAT@ @CONTROLS@, absorb(@ABSORB@) vce(cluster @CLUSTER@)
if !_rc {
    qui test @TREAT@
    post `pf' ("ols") (_b[@TREAT@]) (_se[@TREAT@]) (r(p)) (.) (.) (.) (.) (e(N))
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


class IVDesign(Design):
    name = "iv"
    display_name = "instrumental-variables design"

    def required_spec_fields(self) -> list[str]:
        return ["unit", "time", "outcome", "treatment", "controls", "cluster"]

    def validate_spec(self, spec) -> list[str]:
        problems = super().validate_spec(spec)
        params = spec.design_params or {}
        instruments = params.get("instruments") or []
        if isinstance(instruments, str):
            instruments = [instruments]
        if not instruments:
            problems.append("iv requires design_params.instruments")
        if params.get("expected_first_stage_sign", "positive") not in ("positive", "negative"):
            problems.append("iv design_params.expected_first_stage_sign must be positive or negative")
        return problems

    def strategy_description(self, spec) -> str:
        params = spec.design_params or {}
        instruments = params.get("instruments") or []
        if isinstance(instruments, str):
            instruments = [instruments]
        return (
            f"We instrument {spec.treatment} with {', '.join(instruments)}, estimate the "
            f"effect on {spec.outcome}, absorb the configured fixed effects, and cluster "
            f"inference on {spec.cluster}."
        )

    def battery_description(self, spec) -> str:
        return (
            "The audit evaluates the effective first-stage F statistic, an Anderson-Rubin "
            "weak-IV-robust test, LIML, the reduced form, the OLS-IV gap, and Hansen's J. "
            "Instrument exclusion remains an explicit assumption-review item."
        )

    def estimating_equation(self, spec) -> str:
        return (r"Y_{i} = \beta\, \hat{D}_{i} + \gamma' X_{i} + \varepsilon_{i}, \qquad "
                r"D_{i} = \pi\, Z_{i} + \eta' X_{i} + u_{i}")

    def references(self) -> tuple[tuple[str, str], ...]:
        return (
            ("anderson1949", "Anderson, T. W. and Rubin, H. (1949). Estimation of the Parameters of a Single Equation in a Complete System of Stochastic Equations. Annals of Mathematical Statistics, 20(1), 46-63."),
            ("stock2005", "Stock, J. H. and Yogo, M. (2005). Testing for Weak Instruments in Linear IV Regression. In Identification and Inference for Econometric Models, 80-108. Cambridge University Press."),
            ("hansen1982", "Hansen, L. P. (1982). Large Sample Properties of Generalized Method of Moments Estimators. Econometrica, 50(4), 1029-1054."),
        )

    def battery(self) -> list[Check]:
        return [
            Check("baseline", "baseline", ("iv_2sls",)),
            Check("first_stage", "weak_instrument", ("first_stage",), decisive=True),
            Check("anderson_rubin", "weak_iv_robust", ("anderson_rubin",)),
            Check("liml", "alternative_estimator", ("liml",)),
            Check("reduced_form", "reduced_form", ("reduced_form",)),
            Check("ols_gap", "ols_iv_gap", ("ols",)),
            Check("hansen_j", "overidentification", ("hansen_j",), inverted=True),
            Check("exclusion_restriction", "exclusion_restriction", (), kind="assumption_review"),
            Check("monotonicity", "monotonicity", (), kind="assumption_review"),
        ]

    def estimation_stata(self, spec) -> str:
        params = spec.design_params or {}
        instruments = params.get("instruments") or []
        if isinstance(instruments, str):
            instruments = [instruments]
        absorb = params.get("absorb") or [spec.unit, spec.time]
        if isinstance(absorb, str):
            absorb = [absorb]
        repl = {
            "@PROJECT@": spec.project,
            "@WORKDIR@": os.path.abspath(spec.workdir).replace("\\", "/"),
            "@DATA@": spec.data,
            "@UNIT@": spec.unit,
            "@TIME@": spec.time,
            "@OUTCOME@": spec.outcome,
            "@TREAT@": spec.treatment,
            "@CONTROLS@": " ".join(spec.controls),
            "@INSTRUMENTS@": " ".join(instruments),
            "@PRIMARY_INSTRUMENT@": params.get("primary_instrument", instruments[0] if instruments else "instrument"),
            "@ABSORB@": " ".join(absorb),
            "@CLUSTER@": spec.cluster,
        }
        output = _TEMPLATE
        for key, value in repl.items():
            output = output.replace(key, value)
        return output

    def score(self, spec, rows: dict[str, dict]) -> Verdict:
        params = spec.design_params or {}
        want_negative = spec.claim.sign == "negative"
        first_stage_positive = params.get("expected_first_stage_sign", "positive") == "positive"
        weak_f_min = float(params.get("weak_f_min", 10.0))

        def same_claim_sign(value: float | None) -> bool:
            if value is None:
                return False
            return value < 0 if want_negative else value > 0

        checks: list[CheckResult] = []
        failures: list[str] = []
        survivors: list[str] = []
        undetermined: list[str] = []

        baseline = rows.get("iv_2sls", {})
        raw_b0 = _f(baseline, "coef")
        b0 = raw_b0 if raw_b0 is not None else 0.0
        bp = _f(baseline, "cl_p")
        if raw_b0 is None:
            checks.append(CheckResult("baseline", "NA", "2SLS baseline estimate not produced"))
            undetermined.append("baseline")
        else:
            checks.append(CheckResult(
                "baseline",
                "PASS" if same_claim_sign(b0) and bp is not None and bp < SIG else "WARN",
                f"2SLS {spec.claim.kind} = {b0:.3f} (p={_fmt(bp)})",
                b0, bp,
            ))

        first = rows.get("first_stage")
        fstat = _f(first or {}, "aux")
        if fstat is None:
            checks.append(CheckResult("first_stage", "NA", "effective first-stage F statistic not produced"))
            undetermined.append("weak_instrument")
        elif fstat < weak_f_min:
            checks.append(CheckResult("first_stage", "FAIL", f"effective first-stage F={fstat:.2f}, below threshold {weak_f_min:.2f}", extra={"effective_f": fstat}))
            failures.append("weak_instrument")
        elif fstat < 1.5 * weak_f_min:
            checks.append(CheckResult("first_stage", "WARN", f"effective first-stage F={fstat:.2f}, only modestly above threshold", extra={"effective_f": fstat}))
            survivors.append("weak_instrument")
        else:
            checks.append(CheckResult("first_stage", "PASS", f"effective first-stage F={fstat:.2f}", extra={"effective_f": fstat}))
            survivors.append("weak_instrument")

        ar = rows.get("anderson_rubin")
        if ar:
            coefficient = _f(ar, "coef")
            pvalue = _f(ar, "cl_p")
            if pvalue is None:
                # A test that did not run is NA, never a silent statistical veto.
                checks.append(CheckResult("anderson_rubin", "NA", "Anderson-Rubin p-value not produced by rivtest"))
            elif not same_claim_sign(coefficient) or pvalue >= MARGINAL:
                checks.append(CheckResult("anderson_rubin", "FAIL", f"weak-IV-robust test does not support the claimed effect ({_fmt(coefficient)}, p={_fmt(pvalue)})", coefficient, pvalue))
                failures.append("weak_iv_robust")
            else:
                checks.append(CheckResult("anderson_rubin", "PASS", f"weak-IV-robust test supports the claimed effect ({_fmt(coefficient)}, p={_fmt(pvalue)})", coefficient, pvalue))
                survivors.append("weak_iv_robust")
        else:
            checks.append(CheckResult("anderson_rubin", "NA", "Anderson-Rubin result not produced"))


        liml = rows.get("liml")
        if liml:
            coefficient = _f(liml, "coef")
            pvalue = _f(liml, "cl_p")
            if not same_claim_sign(coefficient) or pvalue is None or pvalue >= MARGINAL:
                checks.append(CheckResult("liml", "FAIL", f"LIML does not support the claimed effect ({_fmt(coefficient)}, p={_fmt(pvalue)})", coefficient, pvalue))
                failures.append("alternative_estimator")
            elif raw_b0 and abs(coefficient) < MAG_RETAIN * abs(b0):
                checks.append(CheckResult("liml", "WARN", f"LIML retains the sign but shrinks materially ({coefficient:.3f})", coefficient, pvalue))
                survivors.append("alternative_estimator")
            else:
                checks.append(CheckResult("liml", "PASS", f"LIML agrees with 2SLS ({coefficient:.3f}, p={pvalue:.3f})", coefficient, pvalue))
                survivors.append("alternative_estimator")
        else:
            checks.append(CheckResult("liml", "NA", "LIML result not produced"))


        reduced = rows.get("reduced_form")
        if reduced:
            coefficient = _f(reduced, "coef")
            pvalue = _f(reduced, "cl_p")
            expected_negative = want_negative if first_stage_positive else not want_negative
            sign_ok = coefficient is not None and ((coefficient < 0) if expected_negative else (coefficient > 0))
            if not sign_ok:
                checks.append(CheckResult("reduced_form", "FAIL", f"reduced-form sign conflicts with the claim and expected first stage ({_fmt(coefficient)})", coefficient, pvalue))
                failures.append("reduced_form")
            elif pvalue is None or pvalue >= MARGINAL:
                checks.append(CheckResult("reduced_form", "WARN", f"reduced form has the expected sign but is imprecise ({_fmt(coefficient)}, p={_fmt(pvalue)})", coefficient, pvalue))
            else:
                checks.append(CheckResult("reduced_form", "PASS", f"reduced form has the expected sign ({coefficient:.3f}, p={pvalue:.3f})", coefficient, pvalue))
                survivors.append("reduced_form")

        ols = rows.get("ols")
        if ols:
            coefficient = _f(ols, "coef")
            pvalue = _f(ols, "cl_p")
            if coefficient is not None and not same_claim_sign(coefficient):
                status = "WARN"
                message = f"OLS and IV have opposite signs (OLS={coefficient:.3f}, IV={b0:.3f})"
            else:
                status = "PASS"
                message = f"OLS-IV comparison recorded (OLS={_fmt(coefficient)}, IV={b0:.3f})"
            checks.append(CheckResult("ols_gap", status, message, coefficient, pvalue, {"iv": b0}))

        hansen = rows.get("hansen_j")
        instruments = params.get("instruments") or []
        if isinstance(instruments, str):
            instruments = [instruments]
        if len(instruments) <= 1:
            checks.append(CheckResult("hansen_j", "NA", "model is just identified; overidentification test is not available"))
        elif hansen:
            pvalue = _f(hansen, "cl_p")
            if pvalue is not None and pvalue < SIG:
                checks.append(CheckResult("hansen_j", "WARN", f"Hansen J rejects the overidentifying restrictions (p={pvalue:.3f})", p=pvalue))
            else:
                checks.append(CheckResult("hansen_j", "PASS", f"Hansen J does not reject (p={_fmt(pvalue)}); this does not prove exclusion", p=pvalue))
        else:
            checks.append(CheckResult("hansen_j", "NA", "overidentification test not produced"))

        checks.extend([
            CheckResult(
                "exclusion_restriction", "NA",
                "instrument relevance is testable, but exclusion must be justified substantively and reviewed by a human",
            ),
            CheckResult(
                "monotonicity", "NA",
                "the no-defiers/monotonicity condition is a substantive assumption requiring human review",
            ),
        ])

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


register_design(IVDesign())


