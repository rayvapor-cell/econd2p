*==================================================================
* econd2p_gen.do  --  AUTO-GENERATED IV robustness battery
* project: iv_synthetic_training
*==================================================================
clear all
set more off
cd "/path/to/workdir/econd2p/tests/fixtures/synthetic/iv_synthetic"
* Batch mode (stata -b / stata /e) auto-creates econd2p_gen.log next to the
* do-file; do NOT open a same-named log here or it collides (r(608)).

foreach p in ftools reghdfe ivreg2 ivreghdfe ranktest weakivtest rivtest {
    capture which `p'
    if _rc capture ssc install `p', replace
}

import delimited "iv_synthetic.csv", clear case(preserve)
xtset school_id year

tempname pf
postfile `pf' str24 check double coef double se double cl_p double wcr_p ///
    double lo double hi double aux double n using "econd2p_results.dta", replace

*------------------------------------------------------------------
* 2SLS baseline and effective first-stage F
*------------------------------------------------------------------
capture ivreghdfe earnings prior_score (training_hours = distance_center lottery_offer), ///
    absorb(school_id year) cluster(school_id) first
if !_rc {
    local c = _b[training_hours]
    local s = _se[training_hours]
    qui test training_hours
    local p = r(p)
    local wf = .
    capture local wf = e(widstat)
    post `pf' ("iv_2sls") (`c') (`s') (`p') (.) (.) (.) (.) (e(N))
    post `pf' ("first_stage") (.) (.) (.) (.) (.) (.) (`wf') (e(N))

    local jp = .
    capture local jp = e(jp)
    post `pf' ("hansen_j") (.) (.) (`jp') (.) (.) (.) (.) (e(N))

    capture rivtest training_hours, null(0)
    if !_rc {
        local arp = .
        capture local arp = r(ar_p)
        post `pf' ("anderson_rubin") (`c') (`s') (`arp') (.) (.) (.) (.) (e(N))
    }
}

*------------------------------------------------------------------
* LIML alternative estimator
*------------------------------------------------------------------
capture ivreghdfe earnings prior_score (training_hours = distance_center lottery_offer), ///
    absorb(school_id year) cluster(school_id) liml
if !_rc {
    qui test training_hours
    post `pf' ("liml") (_b[training_hours]) (_se[training_hours]) (r(p)) (.) (.) (.) (.) (e(N))
}

*------------------------------------------------------------------
* Reduced form and OLS comparison
*------------------------------------------------------------------
capture reghdfe earnings distance_center prior_score, ///
    absorb(school_id year) vce(cluster school_id)
if !_rc {
    qui test distance_center
    post `pf' ("reduced_form") (_b[distance_center]) (_se[distance_center]) (r(p)) (.) (.) (.) (.) (e(N))
}

capture reghdfe earnings training_hours prior_score, absorb(school_id year) vce(cluster school_id)
if !_rc {
    qui test training_hours
    post `pf' ("ols") (_b[training_hours]) (_se[training_hours]) (r(p)) (.) (.) (.) (.) (e(N))
}

postclose `pf'
use "econd2p_results.dta", clear
export delimited using "econd2p_results.csv", replace
list, clean noobs
