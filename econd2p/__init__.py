"""econd2p -- an econometrics-native, robustness-gated successor to data-to-paper.

Unlike data-to-paper, which writes a polished manuscript around whatever
coefficient it is handed, econd2p runs an identification/functional-form
robustness battery and a cross-model adversarial review BEFORE any prose is
written, and constrains the manuscript's claims to what actually survives.

Pipeline:  SPEC -> ESTIMATE -> ROBUSTNESS -> SCORE -> CROSS-MODEL REVIEW
           -> WRITE (verdict-gated) -> COMPILE (best-effort .tex -> PDF)
"""

__version__ = "0.1.0"
