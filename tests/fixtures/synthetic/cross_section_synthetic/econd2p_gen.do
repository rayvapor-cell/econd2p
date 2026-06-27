*==================================================================
* econd2p_gen.do  --  AUTO-GENERATED cross-sectional OLS battery
* project: cross_section_synthetic_education
*==================================================================
clear all
set more off
cd "/path/to/workdir/econd2p/tests/fixtures/synthetic/cross_section_synthetic"
* Batch mode (stata -b / stata /e) auto-creates econd2p_gen.log next to the
* do-file; do NOT open a same-named log here or it collides (r(608)).

capture which psacalc
if _rc capture ssc install psacalc, replace

import delimited "cross_section_synthetic.csv", clear case(preserve)

tempname pf
postfile `pf' str24 check double coef double se double cl_p double wcr_p ///
    double lo double hi double aux double n using "econd2p_results.dta", replace

*------------------------------------------------------------------
* Robust OLS baseline
*------------------------------------------------------------------
capture regress wages schooling experience female, vce(robust)
if !_rc {
    local b = _b[schooling]
    local s = _se[schooling]
    qui test schooling
    local p = r(p)
    local r2 = e(r2)
    post `pf' ("ols_base") (`b') (`s') (`p') (.) (.) (.) (`r2') (e(N))

    local adjp = min(1, `p' * 2)
    post `pf' ("multiple_testing") (`b') (`s') (`adjp') (.) (.) (.) (2) (e(N))

    * Oster delta and Cook's distance both require a plain (non-robust) regress:
    * psacalc errors after vce(robust) and needs Rmax<=1, and predict, cooksd is
    * not allowed after a robust VCE. Use Oster's Rmax = min(Pi * R2, 1).
    capture regress wages schooling experience female
    if !_rc {
        local rmax = min(1.3 * e(r2), 1)
        capture psacalc delta schooling, rmax(`rmax')
        if !_rc {
            local delta = .
            capture local delta = r(delta)
            post `pf' ("oster_delta") (.) (.) (.) (.) (.) (.) (`delta') (e(N))
        }

        capture predict double _cook, cooksd
        if !_rc {
            capture egen double _cook_cut = pctile(_cook), p(99)
            capture summarize _cook_cut, meanonly
            local cutoff = r(mean)
            capture regress wages schooling experience female if _cook <= `cutoff', vce(robust)
            if !_rc {
                qui test schooling
                post `pf' ("influence_trim") (_b[schooling]) (_se[schooling]) (r(p)) (.) (.) (.) (.) (e(N))
            }
        }
    }
}

*------------------------------------------------------------------
* Functional-form alternative: PPML on a nonnegative outcome
*------------------------------------------------------------------
capture poisson wages schooling experience female, vce(robust)
if !_rc {
    qui test schooling
    post `pf' ("functional_form") (_b[schooling]) (_se[schooling]) (r(p)) (.) (.) (.) (.) (e(N))
}

*------------------------------------------------------------------
* Placebo outcome
*------------------------------------------------------------------
capture regress height schooling experience female, vce(robust)
if !_rc {
    qui test schooling
    post `pf' ("placebo_outcome") (_b[schooling]) (_se[schooling]) (r(p)) (.) (.) (.) (.) (e(N))
}

postclose `pf'
use "econd2p_results.dta", clear
export delimited using "econd2p_results.csv", replace
list, clean noobs
