"""Difference-in-differences design profile.

The profile separates automatic statistical gates from diagnostics. Goodman-
Bacon negative-weight exposure is a WARN/diagnostic, not a silent veto.
"""
from __future__ import annotations

import os

from ..design import Check, Design, register_design
from ..results import CheckResult, Verdict

SIG = 0.05
MARGINAL = 0.10
MAG_RETAIN = 0.50
NEAR_ZERO = 0.10
RATIO_BAND = (0.2, 5.0)

_TEMPLATE = r"""*==================================================================
* econd2p_gen.do  --  AUTO-GENERATED DiD robustness battery
* project: @PROJECT@
*==================================================================
clear all
set more off
cd "@WORKDIR@"
* Batch mode (stata -b / stata /e) auto-creates econd2p_gen.log next to the
* do-file; do NOT open a same-named log here or it collides (r(608)).

foreach p in ftools reghdfe boottest csdid drdid bacondecomp {
    capture which `p'
    if _rc capture ssc install `p', replace
}

import delimited "@DATA@", clear case(preserve)
xtset @UNIT@ @TIME@

tempname pf
postfile `pf' str24 check double coef double se double cl_p double wcr_p ///
    double lo double hi double aux double n using "econd2p_results.dta", replace

scalar bcoef = .

*------------------------------------------------------------------
* TWFE DiD baseline
*------------------------------------------------------------------
capture reghdfe @OUTCOME@ @TREAT@ @CONTROLS@, absorb(@UNIT@ @TIME@) vce(cluster @CLUSTER@)
if !_rc {
    local c = _b[@TREAT@]
    local s = _se[@TREAT@]
    qui test @TREAT@
    local p = r(p)
    scalar bcoef = `c'
    post `pf' ("did_twfe") (`c') (`s') (`p') (.) (.) (.) (.) (e(N))
}

*------------------------------------------------------------------
* Event-study pre-trend joint test: leads -@PRE_WINDOW@ through -2
*------------------------------------------------------------------
gen double _event_time = @TIME@ - @TREAT_START@
forvalues k = 2/@PRE_WINDOW@ {
    gen byte _lead`k' = (_event_time == -`k') if !missing(_event_time)
    replace _lead`k' = 0 if missing(_lead`k')
}
capture reghdfe @OUTCOME@ _lead* @TREAT@ @CONTROLS@, absorb(@UNIT@ @TIME@) vce(cluster @CLUSTER@)
if !_rc {
    capture testparm _lead*
    if !_rc {
        post `pf' ("event_pre_joint") (.) (.) (r(p)) (.) (.) (.) (.) (e(N))
    }
}

*------------------------------------------------------------------
* Staggered-adoption robust ATT, when csdid is available
*------------------------------------------------------------------
* csdid expects gvar==0 for never-treated units; missing treat_start would
* otherwise drop the never-treated control group instead of using it.
capture confirm variable _gvar
if _rc gen double _gvar = cond(missing(@TREAT_START@), 0, @TREAT_START@)
capture csdid @OUTCOME@ @CONTROLS@, ivar(@UNIT@) time(@TIME@) gvar(_gvar) method(dripw) vce(cluster @CLUSTER@) @CSDID_CONTROL@
if !_rc {
    capture estat simple
    if !_rc {
        capture matrix T = r(table)
        if !_rc {
            local c = T[1,1]
            local s = T[2,1]
            local p = T[4,1]
            post `pf' ("csdid_att") (`c') (`s') (`p') (.) (.) (.) (.) (e(N))
        }
    }
}

*------------------------------------------------------------------
* Goodman-Bacon decomposition diagnostic. Different installed versions expose
* different return objects, so the scorer treats a missing row as diagnostic NA.
*------------------------------------------------------------------
capture bacondecomp @OUTCOME@ @TREAT@ @CONTROLS@, ddetail
if !_rc {
    post `pf' ("bacon_negative_weight") (.) (.) (.) (.) (.) (.) (.) (e(N))
}

*------------------------------------------------------------------
* Time placebo: shift treatment one period earlier and estimate on pre-periods.
*------------------------------------------------------------------
gen byte _placebo_treat = (@TIME@ >= @TREAT_START@ - 1) if !missing(@TREAT_START@)
replace _placebo_treat = 0 if missing(_placebo_treat)
capture reghdfe @OUTCOME@ _placebo_treat @CONTROLS@ if @TIME@ < @TREAT_START@ | missing(@TREAT_START@), absorb(@UNIT@ @TIME@) vce(cluster @CLUSTER@)
if !_rc {
    qui test _placebo_treat
    post `pf' ("placebo_time") (_b[_placebo_treat]) (_se[_placebo_treat]) (r(p)) (.) (.) (.) (.) (e(N))
}

*------------------------------------------------------------------
* Magnitude reconciliation: treated pre/post outcome change vs implied effect.
*------------------------------------------------------------------
qui sum @OUTCOME@ if _event_time == -1
local y0 = r(mean)
qui sum @OUTCOME@ if _event_time == 1
local y1 = r(mean)
local dY = `y1' - `y0'
local implied = bcoef
local ratio = .
if `dY' != 0 local ratio = `implied'/`dY'
post `pf' ("magnitude") (`implied') (.) (.) (.) (`dY') (.) (`ratio') (.)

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


def _fmt(value: float | None) -> str:
    return "NA" if value is None else f"{value:.3f}"


class DiDDesign(Design):
    name = "did"
    display_name = "difference-in-differences design"

    def strategy_description(self, spec) -> str:
        params = spec.design_params or {}
        return (
            f"We estimate a difference-in-differences design for {spec.treatment} and "
            f"{spec.outcome}, absorb unit and time effects, cluster on {spec.cluster}, "
            f"and define treatment timing with {params.get('treat_start', 'the treatment-start variable')}."
        )

    def battery_description(self, spec) -> str:
        return (
            "The audit combines a joint event-study pre-trend test, a staggered-adoption "
            "robust ATT, a Goodman-Bacon weight diagnostic, a time placebo, and magnitude "
            "reconciliation."
        )

    def estimating_equation(self, spec) -> str:
        return r"Y_{it} = \beta\, \mathrm{Treat}_{it} + \gamma' X_{it} + \alpha_i + \delta_t + \varepsilon_{it}"

    def references(self) -> tuple[tuple[str, str], ...]:
        return (
            ("goodmanbacon2021", "Goodman-Bacon, A. (2021). Difference-in-differences with variation in treatment timing. Journal of Econometrics, 225(2), 254-277."),
            ("callaway2021", "Callaway, B. and Sant'Anna, P. H. C. (2021). Difference-in-Differences with multiple time periods. Journal of Econometrics, 225(2), 200-230."),
            ("dechaisemartin2020", "de Chaisemartin, C. and D'Haultfoeuille, X. (2020). Two-Way Fixed Effects Estimators with Heterogeneous Treatment Effects. American Economic Review, 110(9), 2964-2996."),
        )

    def battery(self) -> list[Check]:
        return [
            Check("baseline", "baseline", ("did_twfe",)),
            Check("event_pre_joint", "pretrend", ("event_pre_joint",), decisive=True, inverted=True),
            Check("csdid", "alternative_estimator", ("csdid_att",)),
            Check("bacon_negative_weight", "bacon_diagnostic", ("bacon_negative_weight",)),
            Check("placebo_time", "placebo", ("placebo_time",), inverted=True),
            Check("magnitude", "magnitude", ("magnitude",)),
            Check("parallel_trends_assumption", "parallel_trends_assumption", (), kind="assumption_review"),
            Check("no_anticipation", "no_anticipation", (), kind="assumption_review"),
            Check("sutva", "sutva", (), kind="assumption_review"),
        ]

    def validate_spec(self, spec) -> list[str]:
        problems = super().validate_spec(spec)
        params = spec.design_params or {}
        for field in ("treat_start",):
            if not params.get(field):
                problems.append(f"did requires design_params.{field}")
        if params.get("control_group") not in (None, "never", "notyet"):
            problems.append("did design_params.control_group must be 'never' or 'notyet'")
        return problems

    def estimation_stata(self, spec) -> str:
        params = spec.design_params or {}
        control = params.get("control_group", "never")
        csdid_control = "notyet" if control == "notyet" else ""
        repl = {
            "@PROJECT@": spec.project,
            "@WORKDIR@": os.path.abspath(spec.workdir).replace("\\", "/"),
            "@DATA@": spec.data,
            "@UNIT@": spec.unit,
            "@TIME@": spec.time,
            "@OUTCOME@": spec.outcome,
            "@TREAT@": spec.treatment,
            "@CONTROLS@": " ".join(spec.controls),
            "@CLUSTER@": spec.cluster,
            "@TREAT_START@": params.get("treat_start", "treat_start"),
            "@PRE_WINDOW@": str(int(params.get("pre_window", 4))),
            "@CSDID_CONTROL@": csdid_control,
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

        checks: list[CheckResult] = []
        core_failures: list[str] = []
        survivors: list[str] = []
        undetermined: list[str] = []

        base = rows.get("did_twfe", {})
        raw_b0 = _f(base, "coef")
        b0 = raw_b0 if raw_b0 is not None else 0.0
        bp = _f(base, "cl_p")
        if raw_b0 is None:
            checks.append(CheckResult("baseline", "NA", "baseline estimate not produced"))
            undetermined.append("baseline")
        else:
            checks.append(CheckResult(
                "baseline",
                "PASS" if (same_sign(b0) and bp is not None and bp < SIG) else "WARN",
                f"TWFE DiD {spec.claim.kind} = {b0:.3f} (p={_fmt(bp)})",
                b0, bp,
            ))

        if "event_pre_joint" in rows:
            p = _f(rows["event_pre_joint"], "cl_p")
            if p is None:
                checks.append(CheckResult("event_pre_joint", "NA", "pre-trend joint test returned no p-value"))
                undetermined.append("pretrend")
            elif p < SIG:
                checks.append(CheckResult("event_pre_joint", "FAIL", f"pre-treatment leads jointly significant (p={p:.3f})", p=p))
                core_failures.append("pretrend")
            elif p < MARGINAL:
                checks.append(CheckResult("event_pre_joint", "WARN", f"pre-treatment leads marginal (p={p:.3f})", p=p))
                survivors.append("pretrend")
            else:
                checks.append(CheckResult("event_pre_joint", "PASS", f"pre-treatment leads not jointly significant (p={p:.3f})", p=p))
                survivors.append("pretrend")
        else:
            checks.append(CheckResult("event_pre_joint", "NA", "pre-trend joint test not produced"))
            undetermined.append("pretrend")

        if "csdid_att" in rows:
            c = _f(rows["csdid_att"], "coef")
            p = _f(rows["csdid_att"], "cl_p")
            if not same_sign(c):
                checks.append(CheckResult("csdid", "FAIL", f"staggered-robust ATT sign differs ({_fmt(c)}, p={_fmt(p)})", c, p))
                core_failures.append("alternative_estimator")
            elif p is None or p >= MARGINAL:
                checks.append(CheckResult("csdid", "FAIL", f"staggered-robust ATT is not significant ({_fmt(c)}, p={_fmt(p)})", c, p))
                core_failures.append("alternative_estimator")
            elif raw_b0 and abs(c) < MAG_RETAIN * abs(b0):
                checks.append(CheckResult("csdid", "WARN", f"staggered-robust ATT shrinks materially ({_fmt(c)}, p={_fmt(p)})", c, p))
                survivors.append("alternative_estimator")
            else:
                checks.append(CheckResult("csdid", "PASS", f"staggered-robust ATT agrees ({_fmt(c)}, p={_fmt(p)})", c, p))
                survivors.append("alternative_estimator")
        else:
            checks.append(CheckResult("csdid", "NA", "staggered-robust estimator not produced"))


        if "bacon_negative_weight" in rows:
            share = _f(rows["bacon_negative_weight"], "aux") or _f(rows["bacon_negative_weight"], "coef")
            if share is None:
                checks.append(CheckResult("bacon_negative_weight", "NA", "Bacon diagnostic produced no negative-weight share"))
            elif share > 0.2:
                checks.append(CheckResult("bacon_negative_weight", "WARN", f"large negative-weight share in TWFE decomposition ({share:.1%})", extra={"share": share}))
            else:
                checks.append(CheckResult("bacon_negative_weight", "PASS", f"negative-weight share is limited ({share:.1%})", extra={"share": share}))

        if "placebo_time" in rows:
            c = _f(rows["placebo_time"], "coef")
            p = _f(rows["placebo_time"], "cl_p")
            if p is not None and p < SIG:
                checks.append(CheckResult("placebo_time", "FAIL", f"time placebo fires ({_fmt(c)}, p={p:.3f})", c, p))
                core_failures.append("placebo")
            elif p is not None and p < MARGINAL:
                checks.append(CheckResult("placebo_time", "WARN", f"time placebo marginal ({_fmt(c)}, p={p:.3f})", c, p))
                survivors.append("placebo")
            else:
                checks.append(CheckResult("placebo_time", "PASS", f"time placebo null (p={_fmt(p)})", c, p))
                survivors.append("placebo")
        else:
            checks.append(CheckResult("placebo_time", "NA", "time placebo not produced"))


        if "magnitude" in rows:
            implied = _f(rows["magnitude"], "coef")
            actual = _f(rows["magnitude"], "lo")
            ratio = _f(rows["magnitude"], "aux")
            if implied is None or actual is None:
                checks.append(CheckResult("magnitude", "NA", "magnitude reconciliation missing implied or actual change"))

            elif abs(actual) < NEAR_ZERO and abs(implied) >= NEAR_ZERO:
                checks.append(CheckResult("magnitude", "FAIL", f"implied effect {_fmt(implied)} but actual treated change is near flat ({actual:+.3f})", extra={"implied": implied, "actual": actual, "ratio": ratio}))
                core_failures.append("magnitude")
            elif (implied < 0) != (actual < 0):
                checks.append(CheckResult("magnitude", "FAIL", f"implied effect ({implied:+.2f}) has opposite sign from actual treated change ({actual:+.2f})", extra={"implied": implied, "actual": actual, "ratio": ratio}))
                core_failures.append("magnitude")
            elif ratio is not None and not (RATIO_BAND[0] <= abs(ratio) <= RATIO_BAND[1]):
                checks.append(CheckResult("magnitude", "FAIL", f"implied/actual ratio is outside band ({ratio:.2f})", extra={"implied": implied, "actual": actual, "ratio": ratio}))
                core_failures.append("magnitude")
            else:
                checks.append(CheckResult("magnitude", "PASS", f"implied effect is consistent with treated change (ratio {ratio:.2f})" if ratio is not None else "magnitude consistent", extra={"implied": implied, "actual": actual, "ratio": ratio}))
                survivors.append("magnitude")

        checks.extend([
            CheckResult("parallel_trends_assumption", "NA", "a non-rejection of pre-trends does not prove parallel counterfactual trends; human review is required"),
            CheckResult("no_anticipation", "NA", "absence of anticipatory treatment effects is a substantive assumption requiring review"),
            CheckResult("sutva", "NA", "spillovers and treatment-version consistency cannot be established by the statistical battery alone"),
        ])

        decisive = self.decisive_checks()
        if decisive & set(core_failures):
            label, directive = "FAILED", "null"
        elif undetermined:
            label, directive = "UNDETERMINED", "escalate"
        elif core_failures:
            label, directive = "FRAGILE", "conditional"
        elif any(ch.status == "FAIL" for ch in checks):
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
            f"undetermined: {', '.join(undetermined) if undetermined else 'none'}; "
            f"survives: {', '.join(sorted(set(survivors))) if survivors else 'none'}."
        )
        return Verdict(label, directive, b0, checks, core_failures, sorted(set(survivors)), summary, undetermined)


register_design(DiDDesign())



