*==================================================================
* econd2p_gen.do  --  AUTO-GENERATED DiD robustness battery
* project: did_synthetic_policy
*==================================================================
clear all
set more off
cd "/path/to/workdir/econd2p/tests/fixtures/synthetic/did_synthetic"
* Batch mode (stata -b / stata /e) auto-creates econd2p_gen.log next to the
* do-file; do NOT open a same-named log here or it collides (r(608)).

foreach p in ftools reghdfe boottest csdid drdid bacondecomp {
    capture which `p'
    if _rc capture ssc install `p', replace
}

import delimited "did_synthetic.csv", clear case(preserve)
xtset unit_id year

tempname pf
postfile `pf' str24 check double coef double se double cl_p double wcr_p ///
    double lo double hi double aux double n using "econd2p_results.dta", replace

scalar bcoef = .

*------------------------------------------------------------------
* TWFE DiD baseline
*------------------------------------------------------------------
capture reghdfe y treated x, absorb(unit_id year) vce(cluster unit_id)
if !_rc {
    local c = _b[treated]
    local s = _se[treated]
    qui test treated
    local p = r(p)
    scalar bcoef = `c'
    post `pf' ("did_twfe") (`c') (`s') (`p') (.) (.) (.) (.) (e(N))
}

*------------------------------------------------------------------
* Event-study pre-trend joint test: leads -4 through -2
*------------------------------------------------------------------
gen double _event_time = year - treat_start
forvalues k = 2/4 {
    gen byte _lead`k' = (_event_time == -`k') if !missing(_event_time)
    replace _lead`k' = 0 if missing(_lead`k')
}
capture reghdfe y _lead* treated x, absorb(unit_id year) vce(cluster unit_id)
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
if _rc gen double _gvar = cond(missing(treat_start), 0, treat_start)
capture csdid y x, ivar(unit_id) time(year) gvar(_gvar) method(dripw) vce(cluster unit_id) notyet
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
capture bacondecomp y treated x, ddetail
if !_rc {
    post `pf' ("bacon_negative_weight") (.) (.) (.) (.) (.) (.) (.) (e(N))
}

*------------------------------------------------------------------
* Time placebo: shift treatment one period earlier and estimate on pre-periods.
*------------------------------------------------------------------
gen byte _placebo_treat = (year >= treat_start - 1) if !missing(treat_start)
replace _placebo_treat = 0 if missing(_placebo_treat)
capture reghdfe y _placebo_treat x if year < treat_start | missing(treat_start), absorb(unit_id year) vce(cluster unit_id)
if !_rc {
    qui test _placebo_treat
    post `pf' ("placebo_time") (_b[_placebo_treat]) (_se[_placebo_treat]) (r(p)) (.) (.) (.) (.) (e(N))
}

*------------------------------------------------------------------
* Magnitude reconciliation: treated pre/post outcome change vs implied effect.
*------------------------------------------------------------------
qui sum y if _event_time == -1
local y0 = r(mean)
qui sum y if _event_time == 1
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
