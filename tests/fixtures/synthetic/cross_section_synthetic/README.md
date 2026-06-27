# cross_section_synthetic — real-Stata fixture

Synthetic cross-sectional OLS dataset (60 obs) engineered so the schooling→wages
association survives the full battery: PPML functional form, a genuinely null
placebo outcome (`height`), influence trimming, Oster's delta, and the
multiple-testing adjustment. Verdict: **ROBUST**.

`econd2p_results.csv` is real `export delimited` output of `econd2p_gen.do`
(full precision), **not** hand-authored. Regenerate with
`python -m econd2p configs/examples/cross_section_synthetic.yaml`.
