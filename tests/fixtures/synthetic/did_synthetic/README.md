# did_synthetic — real-Stata fixture

Synthetic difference-in-differences panel (12 units × 6 years) with parallel
pre-trends and a clean −0.3 treatment effect. The battery passes: TWFE baseline,
event-study pre-trend joint test (not significant), Callaway–Sant'Anna `csdid`
ATT (requires `drdid`), time placebo, and magnitude reconciliation. Verdict:
**ROBUST**.

`econd2p_results.csv` is real `export delimited` output of `econd2p_gen.do`
(full precision), **not** hand-authored. Regenerate with
`python -m econd2p configs/examples/did_synthetic.yaml`.
