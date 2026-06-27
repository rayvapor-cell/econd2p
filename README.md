# econd2p — an econometrics-native, robustness-gated successor to data-to-paper

data-to-paper writes a polished manuscript around whatever coefficient it is
handed. On the Chinese-opera panel it wrote a confident *substitution* paper
around an internet-penetration elasticity of **−1.1** — a number that collapses
the moment you add province trends, switch to PPML, run a placebo, or check it
against the aggregate. data-to-paper has **no robustness gate**.

econd2p adds the two things it lacks:

1. **A robustness battery that gates the writing.** Before any prose, it runs an
   identification + functional-form battery in Stata and scores the headline as
   `ROBUST` / `FRAGILE` / `FAILED`.
2. **Cross-model adversarial review.** It sends the *design* and the *verdict* to
   independent models (GPT via `codex`, Gemini/Claude via an OpenAI-compatible proxy)
   and asks each to **contest** the conclusion before a sentence is written.

The load-bearing rule: **the writer may only claim what the verdict licenses** —
`assert` (ROBUST) / `conditional` (FRAGILE) / `null` (FAILED). Any empirical
number in the draft must also be traceable to `econd2p_results.csv`.

## Pipeline

```
SPEC(yaml) → ESTIMATE(Stata) → ROBUSTNESS battery(Stata) → SCORE(verdict)
          → CROSS-MODEL REVIEW(GPT/Gemini/Claude) → STANDARDS
          → WRITE(verdict-gated + provenance-checked) → COMPILE(best-effort .tex→PDF)
```

## Built-in designs

| design | profile | decisive statistical gates |
|---|---|---|
| `panel_fe` | two-way fixed effects | unit trends, future-treatment placebo, magnitude reconciliation |
| `did` | difference-in-differences | event-study pre-trend joint test |
| `iv` | 2SLS / IV | effective first-stage F |
| `cross_section` | robust cross-sectional OLS | functional-form alternative, placebo outcome |

Non-testable identifying assumptions are emitted as `assumption_review` checks. They are never silently passed or used as automatic vetoes.
## The battery (panel-FE design)

| check | question it answers |
|---|---|
| `reghdfe_base` | reproduces the headline |
| `unit_trends` (linear, quadratic) | does it survive unit-specific differential trends? |
| `ppml` (± trends) | is the sign a log-transform artifact? |
| `placebo_lead` | does *future* treatment predict today (pre-trend / reverse causality)? |
| `leave_one_out` | is it driven by a single cluster? |
| `magnitude` | is the implied long-run change consistent with the aggregate? |

## Usage

```bash
cd econd2p
python -m econd2p configs/examples/opera.yaml --no-stata --no-review
python -m econd2p configs/examples/did_synthetic.yaml --no-stata --no-review
python -m econd2p configs/examples/iv_synthetic.yaml --no-stata --no-review
python -m econd2p configs/examples/cross_section_synthetic.yaml --no-stata --no-review
python -m econd2p doctor                         # check Stata + required ado packages
python -m econd2p doctor --json --no-stata       # machine-readable path-only doctor
python -m econd2p explore data.csv               # metadata profile + identity traps
python -m econd2p propose data.csv "Does x affect y?" --workdir analysis
# add --run to continue only when the proposal clears its confidence/semantic gate
python -X utf8 -m unittest discover -s tests -p "test_*.py" -v
```

Stata is found automatically (StataMP/SE/BE) or via `ECOND2P_STATA`. Reviewer
models via `ECOND2P_GPT` / `ECOND2P_GEMINI` / `ECOND2P_CLAUDE`. The proxy base URL is
set via `ECOND2P_PROXY_BASE` and the key is set via `ECOND2P_PROXY_BASE` and the key is read from `OPENAI_API_KEY`.

## Bounded execution and escalation

All retry loops are bounded. Configure them in nested specs:

```yaml
review:
  reviewers: [gpt, gemini, claude]
  max_rounds: 2
  disagree_threshold: 1
escalation:
  max_debug_iters: 5
  auto_repair: false   # opt-in Codex repair of the generated do-file
  on_undetermined: escalate
```

Missing Stata, exhausted retries, an `UNDETERMINED` verdict, or enough reviewer `DISAGREE` votes produce `econd2p_decision_<step>.json/.txt` and a `needs_decision` pipeline status. `auto_repair` is off by default.

## Explore and propose privacy boundary

`explore` writes `econd2p_profile.json` with column types, missingness, numeric summaries, candidate roles, inferred panel structure, and exact-identity warnings. `propose` sends only that column-level metadata plus the research question to the proposer; it removes the absolute source path and never includes raw rows or cell values. The proposed spec is checked locally against the actual column names and design requirements. Low confidence, unresolved ambiguity, invented variables, and focal-variable identity traps produce `econd2p_decision_propose.json/.txt` instead of starting estimation. `--no-llm` uses a conservative local heuristic that always requires confirmation.

## Standards and numeric provenance

The default acceptance standard is `econd2p/standards/econ_default.yaml`. A spec
can override it with:

```yaml
standard: path/to/custom_standard.yaml
```

Standard rules are evaluated from frozen artifacts: contract issues, verdict
label, decisive check availability/failures, assumption-review count, reviewer
disagreement, result rows, minimum observations, and writer provenance. The
default standard blocks missing decisive gates and decisive statistical failures;
a `FAILED/null` draft may still be generated, but advancement requires an
explicit `decision_standard` disposition. Failed gate rules create
`econd2p_decision_standard.json/.txt`; review rules are recorded in
`econd2p_standards.json`.

Before writing, `writer.py` verifies that structured verdict numbers and numbers
in empirical prose come from `econd2p_results.csv` or explicit derived forms such
as rounded values, percentages, or `expm1()` percentages. Unsupported numbers
raise a provenance error and no manuscript is written.

## Outputs (written to the spec's `workdir`)

- `econd2p_gen.do` — generated battery
- `econd2p_results.csv` — tidy machine-readable results
- `econd2p_checks.json` — contract-shaped check details
- `econd2p_verdict.json` — contract-shaped verdict
- `econd2p_standards.json` — configured acceptance-standard results
- `econd2p_paper.tex` — verdict-gated manuscript (Data/Strategy/Results/Discussion + estimating equation, robustness table, and design-specific references)
- `econd2p_paper.pdf` — compiled PDF when a LaTeX engine (latexmk/tectonic/pdflatex) is on PATH; best-effort and never blocks. Pass `--no-compile` to skip.
- `econd2p_report.json` — verdict + checks + reviews + contract issues
- `econd2p_review_<seam>.txt` — relay prompt for any reviewer that was unreachable
- `econd2p_decision_<step>.json/.txt` — structured human-decision packet
- `econd2p_profile.json` / `econd2p_proposal.json` / `econd2p_proposed.yaml` — front-half profile and gated proposal

## Dogfood result (opera)

`FAILED → null`: 6 of 8 checks fail (trends collapse, PPML insignificant/flips,
placebo fires at p=.008, magnitude off by 35×); only leave-one-out survives — so
it is a *systematic co-trend*, not a single-province artifact. The default
standard marks decisive failures as a gate failure, so this result is routed to
`decision_standard` rather than shown as a clean pass.

## Modules

`spec.py` (Spec/Claim + YAML) · `legacy_adapter.py` (old/new spec adapter) ·
`contracts.py` (artifact contracts) · `doctor.py` (environment checks) ·
`explore.py` (metadata-only profiling) · `propose.py` (gated design/spec proposal) ·
`runner.py` (bounded Stata execution) · `escalate.py` (decision packets) ·
`standards.py` (acceptance gates) · `provenance.py` (writer numeric provenance) ·
`design.py` + `designs/` (`panel_fe`, `did`, `iv`, `cross_section`) · `results.py` (shared result types) ·
`stata_gen.py` (design-dispatched generator) · `score.py` (design-dispatched scorer) · `review.py` (cross-model) · `writer.py`
(verdict-gated LaTeX) · `pipeline.py` (orchestrator) · `__main__.py` (CLI).




