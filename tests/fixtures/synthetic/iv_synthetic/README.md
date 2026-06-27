# iv_synthetic — real-Stata fixture

Synthetic instrumental-variables panel (30 schools × 3 years) where the
instruments (`distance_center`, `lottery_offer`) vary **within** school over time
(so they survive the school fixed effects) and drive a strong first stage
(effective F ≫ 10). 2SLS, LIML, the reduced form, and Hansen's J all support the
positive training→earnings effect. Verdict: **ROBUST**.

`econd2p_results.csv` is real `export delimited` output of `econd2p_gen.do`
(full precision), **not** hand-authored. `anderson_rubin` is NA unless `rivtest`
is installed (it is not on SSC). Regenerate with
`python -m econd2p configs/examples/iv_synthetic.yaml`.
