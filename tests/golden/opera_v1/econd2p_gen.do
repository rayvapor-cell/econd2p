*==================================================================
* econd2p_gen.do  --  AUTO-GENERATED robustness battery
* project: opera_media_substitution
*==================================================================
clear all
set more off
cd "/path/to/workdir"
capture log close
log using "econd2p_gen.log", replace text

foreach p in ftools reghdfe ppmlhdfe boottest {
    capture which `p'
    if _rc ssc install `p', replace
}

import delimited "opera.csv", clear case(preserve)
xtset province_id year

* centered time and its square for unit-specific trend slopes
qui sum year
local ymin = r(min)
local ymax = r(max)
local ymid = round((r(min)+r(max))/2)
gen double t  = year - `ymid'
gen double t2 = t*t

* level outcome for the count/PPML model
gen double _ppmldv = exp(ln_xiqu_guanzhong_perca)

local seed 12345
local R 9999

* absorb specifications (reused across estimators)
local base_absorb "province_id year"
local lin_absorb  "province_id year i.province_id#c.t"
local quad_absorb "province_id year i.province_id#c.t i.province_id#c.t2"

tempname pf
postfile `pf' str16 check double coef double se double cl_p double wcr_p ///
    double lo double hi double aux double n using "econd2p_results.dta", replace

scalar bcoef = .

*------------------------------------------------------------------
* panel-FE baseline + unit trends (with wild bootstrap)
*------------------------------------------------------------------
foreach m in base lin quad {
    capture reghdfe ln_xiqu_guanzhong_perca ln_internet_users_perca lngdp_r79 lnpopu lnur lnodr, absorb(``m'_absorb') vce(cluster province_id)
    if !_rc {
        local c  = _b[ln_internet_users_perca]
        local s  = _se[ln_internet_users_perca]
        qui test ln_internet_users_perca
        local clp = r(p)
        if "`m'" == "base" scalar bcoef = `c'
        local wp = .
        local lo = .
        local hi = .
        capture boottest ln_internet_users_perca, reps(`R') nograph seed(`seed')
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
    capture ppmlhdfe _ppmldv ln_internet_users_perca lngdp_r79 lnpopu lnur lnodr, absorb(``m'_absorb') vce(cluster province_id)
    if !_rc {
        qui test ln_internet_users_perca
        post `pf' ("ppml_`m'") (_b[ln_internet_users_perca]) (_se[ln_internet_users_perca]) (r(p)) (.) (.) (.) (.) (e(N))
    }
}

*------------------------------------------------------------------
* placebo: future treatment predicting today's outcome
*------------------------------------------------------------------
capture reghdfe ln_xiqu_guanzhong_perca F.ln_internet_users_perca lngdp_r79 lnpopu lnur lnodr, absorb(`base_absorb') vce(cluster province_id)
if !_rc {
    qui test F.ln_internet_users_perca
    post `pf' ("placebo_lead") (_b[F.ln_internet_users_perca]) (_se[F.ln_internet_users_perca]) (r(p)) (.) (.) (.) (.) (e(N))
}

*------------------------------------------------------------------
* leave-one-cluster-out: range of the coefficient and share significant
*------------------------------------------------------------------
levelsof province_id, local(cls)
local nsig = 0
local ntot = 0
local mn = .
local mx = .
foreach g of local cls {
    capture reghdfe ln_xiqu_guanzhong_perca ln_internet_users_perca lngdp_r79 lnpopu lnur lnodr if province_id!=`g', ///
        absorb(`base_absorb') vce(cluster province_id)
    if !_rc {
        local b = _b[ln_internet_users_perca]
        qui test ln_internet_users_perca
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
qui sum ln_internet_users_perca if year==`ymin'
local t0 = r(mean)
qui sum ln_internet_users_perca if year==`ymax'
local t1 = r(mean)
qui sum ln_xiqu_guanzhong_perca if year==`ymin'
local y0 = r(mean)
qui sum ln_xiqu_guanzhong_perca if year==`ymax'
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

log close
