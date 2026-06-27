"""Panel fixed-effects design profile.

This is the migrated v1 battery. The scoring logic is intentionally equivalent
to the old score.py so P1 can be validated against the opera golden fixture.
"""
from __future__ import annotations

import os

from ..design import Check, Design, register_design
from ..results import CheckResult, Verdict

SIG = 0.05
MARGINAL = 0.10
MAG_RETAIN = 0.50
RATIO_BAND = (0.2, 5.0)
NEAR_ZERO = 0.10

_TEMPLATE = r"""*==================================================================
* econd2p_gen.do  --  AUTO-GENERATED robustness battery
* project: @PROJECT@
*==================================================================
clear all
set more off
cd "@WORKDIR@"
* Batch mode (stata -b / stata /e) auto-creates econd2p_gen.log next to the
* do-file; do NOT open a same-named log here or it collides (r(608)).

foreach p in ftools reghdfe ppmlhdfe boottest {
    capture which `p'
    if _rc capture ssc install `p', replace
}

import delimited "@DATA@", clear case(preserve)
xtset @UNIT@ @TIME@

* centered time and its square for unit-specific trend slopes
qui sum @TIME@
local ymin = r(min)
local ymax = r(max)
local ymid = round((r(min)+r(max))/2)
gen double t  = @TIME@ - `ymid'
gen double t2 = t*t

* level outcome for the count/PPML model
gen double _ppmldv = @OUTCOME_LEVEL@

local seed 12345
local R 9999

* absorb specifications (reused across estimators)
local base_absorb "@UNIT@ @TIME@"
local lin_absorb  "@UNIT@ @TIME@ i.@UNIT@#c.t"
local quad_absorb "@UNIT@ @TIME@ i.@UNIT@#c.t i.@UNIT@#c.t2"

tempname pf
postfile `pf' str16 check double coef double se double cl_p double wcr_p ///
    double lo double hi double aux double n using "econd2p_results.dta", replace

scalar bcoef = .

*------------------------------------------------------------------
* panel-FE baseline + unit trends (with wild bootstrap)
*------------------------------------------------------------------
foreach m in base lin quad {
    capture reghdfe @OUTCOME@ @TREAT@ @CONTROLS@, absorb(``m'_absorb') vce(cluster @CLUSTER@)
    if !_rc {
        local c  = _b[@TREAT@]
        local s  = _se[@TREAT@]
        qui test @TREAT@
        local clp = r(p)
        if "`m'" == "base" scalar bcoef = `c'
        local wp = .
        local lo = .
        local hi = .
        capture boottest @TREAT@, reps(`R') nograph seed(`seed')
        if !_rc {
            local wp = r(p)
            matrix ci = r(CI)
            local lo = ci[1,1]
            local hi = ci[1,2]
        }
        post `pf' ("reghdfe_`m'") (`c') (`s') (`clp') (`wp') (`lo') (`hi') (.) (e(N))
    }
}

*------------------------------------------------------------------
* PPML functional-form check (level outcome, log treatment -> elasticity)
*------------------------------------------------------------------
foreach m in base lin {
    capture ppmlhdfe _ppmldv @TREAT@ @CONTROLS@, absorb(``m'_absorb') vce(cluster @CLUSTER@)
    if !_rc {
        qui test @TREAT@
        post `pf' ("ppml_`m'") (_b[@TREAT@]) (_se[@TREAT@]) (r(p)) (.) (.) (.) (.) (e(N))
    }
}

*------------------------------------------------------------------
* placebo: future treatment predicting today's outcome
*------------------------------------------------------------------
capture reghdfe @OUTCOME@ F.@TREAT@ @CONTROLS@, absorb(`base_absorb') vce(cluster @CLUSTER@)
if !_rc {
    qui test F.@TREAT@
    post `pf' ("placebo_lead") (_b[F.@TREAT@]) (_se[F.@TREAT@]) (r(p)) (.) (.) (.) (.) (e(N))
}

*------------------------------------------------------------------
* leave-one-cluster-out: range of the coefficient and share significant
*------------------------------------------------------------------
levelsof @CLUSTER@, local(cls)
local nsig = 0
local ntot = 0
local mn = .
local mx = .
foreach g of local cls {
    capture reghdfe @OUTCOME@ @TREAT@ @CONTROLS@ if @CLUSTER@!=`g', ///
        absorb(`base_absorb') vce(cluster @CLUSTER@)
    if !_rc {
        local b = _b[@TREAT@]
        qui test @TREAT@
        local pp = r(p)
        local ntot = `ntot' + 1
        if `pp' < 0.05 local nsig = `nsig' + 1
        if `mn' >= . local mn = `b'
        else if `b' < `mn' local mn = `b'
        if `mx' >= . local mx = `b'
        else if `b' > `mx' local mx = `b'
    }
}
local share = .
if `ntot' > 0 local share = `nsig'/`ntot'
post `pf' ("leave_one_out") (bcoef) (.) (.) (.) (`mn') (`mx') (`share') (`ntot')

*------------------------------------------------------------------
* magnitude reconciliation: long difference, first vs last period
*------------------------------------------------------------------
qui sum @TREAT@ if @TIME@==`ymin'
local t0 = r(mean)
qui sum @TREAT@ if @TIME@==`ymax'
local t1 = r(mean)
qui sum @OUTCOME@ if @TIME@==`ymin'
local y0 = r(mean)
qui sum @OUTCOME@ if @TIME@==`ymax'
local y1 = r(mean)
local dT = `t1' - `t0'
local dY = `y1' - `y0'
local implied = bcoef * `dT'
local ratio = .
if `dY' != 0 local ratio = `implied'/`dY'
post `pf' ("magnitude") (`implied') (.) (.) (.) (`dY') (`dT') (`ratio') (.)

postclose `pf'

use "econd2p_results.dta", clear
export delimited using "econd2p_results.csv", replace
list, clean noobs
"""


def _f(row: dict, key: str):
    v = row.get(key, "")
    if v is None or v == "":
        return None
    try:
        return float(v)
    except ValueError:
        return None


class PanelFEDesign(Design):
    name = "panel_fe"
    display_name = "two-way fixed-effects panel"

    def strategy_description(self, spec) -> str:
        return (
            f"We estimate a two-way fixed-effects panel linking {spec.treatment} to "
            f"{spec.outcome}, absorb unit and time effects, and cluster inference on "
            f"{spec.cluster}."
        )

    def battery_description(self, spec) -> str:
        return (
            "The audit adds unit-specific linear and quadratic trends, PPML functional-"
            "form checks, a future-treatment placebo, leave-one-cluster-out estimates, "
            "and aggregate magnitude reconciliation."
        )

    def estimating_equation(self, spec) -> str:
        return r"Y_{it} = \beta\, D_{it} + \gamma' X_{it} + \alpha_i + \delta_t + \varepsilon_{it}"

    def references(self) -> tuple[tuple[str, str], ...]:
        return (
            ("correia2017", "Correia, S. (2017). reghdfe: Stata module for regression with multiple levels of fixed effects. Statistical Software Components S457874, Boston College."),
            ("santos2006", "Santos Silva, J. M. C. and Tenreyro, S. (2006). The Log of Gravity. Review of Economics and Statistics, 88(4), 641-658."),
            ("cameron2008", "Cameron, A. C., Gelbach, J. B. and Miller, D. L. (2008). Bootstrap-Based Improvements for Inference with Clustered Errors. Review of Economics and Statistics, 90(3), 414-427."),
        )

    def battery(self) -> list[Check]:
        return [
            Check("baseline", "baseline", ("reghdfe_base",)),
            Check("unit_trends_linear", "unit_trends", ("reghdfe_lin",), decisive=True),
            Check("unit_trends_quadratic", "unit_trends", ("reghdfe_quad",), decisive=True),
            Check("ppml", "functional_form", ("ppml_base",)),
            Check("ppml_trends", "functional_form", ("ppml_lin",)),
            Check("placebo_lead", "placebo", ("placebo_lead",), decisive=True, inverted=True),
            Check("leave_one_out", "leave_one_out", ("leave_one_out",)),
            Check("magnitude", "magnitude", ("magnitude",), decisive=True),
        ]

    def estimation_stata(self, spec) -> str:
        controls = " ".join(spec.controls)
        outcome_level = f"exp({spec.outcome})" if spec.outcome_is_log else spec.outcome
        repl = {
            "@PROJECT@": spec.project,
            "@WORKDIR@": os.path.abspath(spec.workdir).replace("\\", "/"),
            "@DATA@": spec.data,
            "@UNIT@": spec.unit,
            "@TIME@": spec.time,
            "@OUTCOME@": spec.outcome,
            "@OUTCOME_LEVEL@": outcome_level,
            "@TREAT@": spec.treatment,
            "@CONTROLS@": controls,
            "@CLUSTER@": spec.cluster,
        }
        out = _TEMPLATE
        for key, value in repl.items():
            out = out.replace(key, value)
        return out

    def score(self, spec, rows: dict[str, dict]) -> Verdict:
        want_neg = spec.claim.sign == "negative"

        def same_sign(c: float | None) -> bool:
            if c is None:
                return False
            return (c < 0) if want_neg else (c > 0)

        base = rows.get("reghdfe_base", {})
        raw_b0 = _f(base, "coef")
        b0 = raw_b0 if raw_b0 is not None else 0.0
        checks: list[CheckResult] = []
        core_failures: list[str] = []
        survivors: list[str] = []
        undetermined: list[str] = []

        bp = _f(base, "cl_p")
        if raw_b0 is None:
            # A missing baseline must not be published as a fabricated 0.000 headline.
            checks.append(CheckResult("baseline", "NA", "baseline estimate not produced"))
            undetermined.append("baseline")
        else:
            checks.append(CheckResult(
                "baseline",
                "PASS" if (same_sign(b0) and bp is not None and bp < SIG) else "WARN",
                f"baseline {spec.claim.kind} = {b0:.3f} (p={bp:.3f})" if bp is not None else f"baseline = {b0:.3f}",
                b0, bp,
            ))

        trend_fail = False
        trend_seen = False
        trend_missing = False
        for key, lbl in (("reghdfe_lin", "linear"), ("reghdfe_quad", "quadratic")):
            if key not in rows:
                trend_missing = True
                checks.append(CheckResult(
                    f"unit_trends_{lbl}", "NA",
                    f"unit {lbl} trend gate not produced",
                ))
                continue
            trend_seen = True
            c = _f(rows[key], "coef")
            p = _f(rows[key], "cl_p")
            if not same_sign(c):
                st, msg, trend_fail = "FAIL", f"sign flips under unit {lbl} trends ({c:.3f})", True
            elif p is None or p >= MARGINAL:
                st, msg, trend_fail = "FAIL", f"loses significance under unit {lbl} trends ({c:.3f}, p={p:.3f})", True
            elif raw_b0 and abs(c) < MAG_RETAIN * abs(b0):
                st, msg = "WARN", f"magnitude shrinks to {c:.3f} under unit {lbl} trends (p={p:.3f})"
            else:
                st, msg = "PASS", f"survives unit {lbl} trends ({c:.3f}, p={p:.3f})"
            checks.append(CheckResult(f"unit_trends_{lbl}", st, msg, c, p))
        if trend_fail:
            core_failures.append("unit_trends")
        elif trend_missing:
            undetermined.append("unit_trends")
        elif trend_seen:
            survivors.append("unit_trends")

        ff_fail = False
        if "ppml_base" in rows:
            c = _f(rows["ppml_base"], "coef")
            p = _f(rows["ppml_base"], "cl_p")
            if not same_sign(c):
                st, msg, ff_fail = "FAIL", f"PPML sign flips ({c:.3f})", True
            elif p is None or p >= MARGINAL:
                st, msg, ff_fail = "FAIL", f"PPML insignificant ({c:.3f}, p={p:.3f}) -> headline partly a log-transform artifact", True
            elif p >= SIG:
                st, msg = "WARN", f"PPML marginal ({c:.3f}, p={p:.3f})"
            else:
                st, msg = "PASS", f"survives PPML ({c:.3f}, p={p:.3f})"
            checks.append(CheckResult("ppml", st, msg, c, p))
        if "ppml_lin" in rows:
            c = _f(rows["ppml_lin"], "coef")
            p = _f(rows["ppml_lin"], "cl_p")
            if not same_sign(c):
                st, msg, ff_fail = "FAIL", f"PPML+trends sign flips ({c:.3f}, p={p:.3f})", True
            else:
                st, msg = ("PASS" if (p is not None and p < SIG) else "WARN"), f"PPML+trends {c:.3f} (p={p:.3f})"
            checks.append(CheckResult("ppml_trends", st, msg, c, p))
        if ff_fail:
            core_failures.append("functional_form")
        elif ("ppml_base" in rows) or ("ppml_lin" in rows):
            survivors.append("functional_form")
        else:
            # No PPML row ran: do not credit an unearned survival.
            checks.append(CheckResult("ppml", "NA", "functional-form (PPML) gate not produced"))
            undetermined.append("functional_form")

        if "placebo_lead" in rows:
            c = _f(rows["placebo_lead"], "coef")
            p = _f(rows["placebo_lead"], "cl_p")
            if p is None:
                checks.append(CheckResult("placebo_lead", "NA",
                    "placebo lead returned no p-value", c, p))
                undetermined.append("placebo")
            elif p < SIG:
                checks.append(CheckResult("placebo_lead", "FAIL",
                    f"placebo fires: future treatment predicts current outcome ({c:.3f}, p={p:.3f}) -> pre-trend/reverse causality",
                    c, p))
                core_failures.append("placebo")
            elif p < MARGINAL:
                checks.append(CheckResult("placebo_lead", "WARN",
                    f"placebo marginally significant ({c:.3f}, p={p:.3f})", c, p))
                survivors.append("placebo")
            else:
                checks.append(CheckResult("placebo_lead", "PASS",
                    f"placebo null: future treatment does not predict today (p={p:.3f})",
                    c, p))
                survivors.append("placebo")
        else:
            checks.append(CheckResult("placebo_lead", "NA", "placebo lead not produced"))
            undetermined.append("placebo")

        if "leave_one_out" in rows:
            lo = _f(rows["leave_one_out"], "lo")
            hi = _f(rows["leave_one_out"], "hi")
            share = _f(rows["leave_one_out"], "aux")
            if share is not None and share >= 0.9 and same_sign(lo) and same_sign(hi):
                checks.append(CheckResult("leave_one_out", "PASS",
                    f"stable to dropping any single cluster (significant in {share:.0%}, range [{lo:.2f}, {hi:.2f}])",
                    extra={"share": share, "lo": lo, "hi": hi}))
                survivors.append("leave_one_out")
            elif share is not None and share >= 0.5:
                checks.append(CheckResult("leave_one_out", "WARN",
                    f"single-cluster sensitivity (significant in {share:.0%})", extra={"share": share}))
            else:
                checks.append(CheckResult("leave_one_out", "FAIL",
                    f"driven by individual clusters (significant in only {share:.0%})" if share is not None else "single-cluster driven",
                    extra={"share": share}))
                core_failures.append("leave_one_out")

        if "magnitude" in rows:
            implied = _f(rows["magnitude"], "coef")
            actual = _f(rows["magnitude"], "lo")
            ratio = _f(rows["magnitude"], "aux")
            if implied is None or actual is None:
                checks.append(CheckResult("magnitude", "NA",
                    "magnitude reconciliation missing implied or actual change"))
                undetermined.append("magnitude")
            elif abs(actual) < NEAR_ZERO and abs(implied) >= NEAR_ZERO:
                pct = 100 * (2.718281828 ** implied - 1)
                checks.append(CheckResult("magnitude", "FAIL",
                    f"headline implies long-run change of {implied:.2f} log pts (~{pct:.0f}%) but the actual aggregate change was ~flat ({actual:+.3f})",
                    extra={"implied": implied, "actual": actual, "ratio": ratio}))
                core_failures.append("magnitude")
            elif (implied < 0) != (actual < 0):
                checks.append(CheckResult("magnitude", "FAIL",
                    f"implied change ({implied:+.2f}) has the opposite sign of the actual aggregate change ({actual:+.2f})",
                    extra={"implied": implied, "actual": actual, "ratio": ratio}))
                core_failures.append("magnitude")
            elif ratio is not None and not (RATIO_BAND[0] <= abs(ratio) <= RATIO_BAND[1]):
                checks.append(CheckResult("magnitude", "FAIL",
                    f"mispredicts the aggregate by {ratio:.0f}x (implied {implied:+.2f} vs actual {actual:+.2f})",
                    extra={"implied": implied, "actual": actual, "ratio": ratio}))
                core_failures.append("magnitude")
            else:
                checks.append(CheckResult("magnitude", "PASS",
                    f"implied change consistent with the aggregate (ratio {ratio:.2f})" if ratio is not None else "magnitude consistent",
                    extra={"implied": implied, "actual": actual, "ratio": ratio}))
                survivors.append("magnitude")
        else:
            checks.append(CheckResult("magnitude", "NA", "magnitude reconciliation not produced"))
            undetermined.append("magnitude")

        decisive = self.decisive_checks()
        if decisive & set(core_failures):
            label, directive = "FAILED", "null"
        elif undetermined:
            label, directive = "UNDETERMINED", "escalate"
        elif core_failures:
            label, directive = "FRAGILE", "conditional"
        elif any(ch.status == "FAIL" for ch in checks):
            # Defensive: a raw FAIL must never be graded ROBUST even if a future
            # check forgets to mirror itself into core_failures.
            label, directive = "FRAGILE", "conditional"
        elif any(ch.status == "WARN" for ch in checks):
            label, directive = "FRAGILE", "conditional"
        else:
            label, directive = "ROBUST", "assert"

        n_fail = sum(1 for ch in checks if ch.status == "FAIL")
        summary = (
            f"Headline {spec.claim.kind} = {b0:.3f}. Verdict: {label}. "
            f"{n_fail} of {len(checks)} checks fail; core failures: "
            f"{', '.join(core_failures) if core_failures else 'none'}; "
            f"survives: {', '.join(sorted(set(survivors))) if survivors else 'none'}."
        )
        if undetermined:
            summary += (" Undetermined (decisive gate unavailable): "
                        f"{', '.join(sorted(set(undetermined)))}.")
        return Verdict(label, directive, b0, checks, core_failures,
                       sorted(set(survivors)), summary, sorted(set(undetermined)))


register_design(PanelFEDesign())
