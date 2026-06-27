from __future__ import annotations

import csv
import json
import os
import shutil
import tempfile
import unittest

import yaml

from econd2p.pipeline import run
from econd2p.provenance import ProvenanceError
from econd2p.score import score
from econd2p.spec import load_spec
from econd2p.writer import write_manuscript

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE = os.path.join(ROOT, "tests", "fixtures", "synthetic", "cross_section_synthetic")


class StandardsAndProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.workdir = self.temp.name
        self.data_path = os.path.join(self.workdir, "cross_section_synthetic.csv")
        self.results_path = os.path.join(self.workdir, "econd2p_results.csv")
        shutil.copyfile(os.path.join(SOURCE, "cross_section_synthetic.csv"), self.data_path)
        shutil.copyfile(os.path.join(SOURCE, "econd2p_results.csv"), self.results_path)

    def tearDown(self):
        self.temp.cleanup()

    def write_config(self, standard: str | None = None) -> str:
        config = {
            "project": "standards_cross_section",
            "workdir": self.workdir,
            "data": "cross_section_synthetic.csv",
            "design": "cross_section",
            "roles": {
                "outcome": "wages",
                "treatment": "schooling",
                "controls": ["experience", "female"],
            },
            "transforms": {"outcome_is_log": False, "treatment_is_log": False},
            "design_params": {
                "placebo_outcome": "height",
                "influence_trim_percent": 1,
                "oster_rmax": 1.3,
                "multiple_testing_m": 2,
            },
            "claim": {
                "sign": "positive",
                "kind": "level",
                "magnitude": 0.18,
                "label": "association between schooling and wages",
            },
            "review": {"reviewers": [], "max_rounds": 1, "disagree_threshold": 1},
        }
        if standard is not None:
            config["standard"] = standard
        path = os.path.join(self.workdir, "spec.yaml")
        with open(path, "w", encoding="utf-8") as handle:
            yaml.safe_dump(config, handle, sort_keys=False)
        return path

    def write_standard(self, name: str, rules: list[dict]) -> str:
        path = os.path.join(self.workdir, name)
        with open(path, "w", encoding="utf-8") as handle:
            yaml.safe_dump({"name": name.removesuffix(".yaml"), "rules": rules}, handle, sort_keys=False)
        return path

    def test_default_standard_passes_gates_and_records_review_items(self):
        report = run(self.write_config(), run_stata=False, do_review=False)
        self.assertEqual("ok", report["status"])
        self.assertTrue(os.path.isfile(report["standards_json"]))
        self.assertTrue(report["standards"]["gate_passed"])
        self.assertTrue(report["standards"]["metrics"]["writer_provenance_ok"])
        # The cross-section battery always carries one assumption-review item
        # (selection on unobservables), which must surface as a review item.
        self.assertIn("assumption_review_confirmed", report["standards"]["review_items"])

        with open(report["standards_json"], encoding="utf-8") as handle:
            saved = json.load(handle)
        self.assertEqual(report["standards"]["failures"], saved["failures"])

    def test_default_standard_blocks_decisive_failures(self):
        # Force the decisive placebo-outcome gate to fire by setting its p-value
        # significant. Done by row, robustly to the exact fixture numbers.
        with open(self.results_path, newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            fieldnames = reader.fieldnames
            rows = list(reader)
        for row in rows:
            if row["check"] == "placebo_outcome":
                row["cl_p"] = "0.001"
        with open(self.results_path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)

        report = run(self.write_config(), run_stata=False, do_review=False)
        self.assertEqual("needs_decision", report["status"])
        self.assertEqual("FAILED", report["verdict"]["label"])
        self.assertFalse(report["standards"]["gate_passed"])
        self.assertIn("decisive_failures_absent", report["standards"]["failures"])
        self.assertEqual("standard", self._decision_step(report))

    def test_custom_gate_failure_escalates_to_standard_decision(self):
        self.write_standard("strict_standard.yaml", [{
            "id": "strict_minimum_observations",
            "metric": "minimum_observations",
            "operator": "ge",
            "value": 100,
            "severity": "gate",
            "message": "Require a larger effective sample.",
        }])
        report = run(self.write_config("strict_standard.yaml"), run_stata=False, do_review=False)
        self.assertEqual("needs_decision", report["status"])
        self.assertFalse(report["standards"]["gate_passed"])
        self.assertIn("strict_minimum_observations", report["standards"]["failures"])
        self.assertEqual("standard", self._decision_step(report))

    def test_invalid_standard_writes_report_and_config_decision(self):
        self.write_standard("invalid_standard.yaml", [{
            "id": "unknown_metric",
            "metric": "not_a_metric",
            "operator": "eq",
            "value": 0,
            "severity": "gate",
        }])
        report = run(self.write_config("invalid_standard.yaml"), run_stata=False, do_review=False)
        self.assertEqual("needs_decision", report["status"])
        self.assertEqual("standard_config", self._decision_step(report))
        self.assertIsNone(report["standards"])

        report_path = os.path.join(self.workdir, "econd2p_report.json")
        self.assertTrue(os.path.isfile(report_path))
        with open(report_path, encoding="utf-8") as handle:
            saved = json.load(handle)
        self.assertEqual("standard_config", self._decision_step(saved))

    def test_writer_blocks_text_numbers_without_results_source(self):
        spec = load_spec(self.write_config())
        verdict = score(spec, self.results_path)
        verdict.checks[0].message = "unsupported empirical claim 123.456"
        out_path = os.path.join(self.workdir, "draft.tex")

        with self.assertRaises(ProvenanceError):
            write_manuscript(spec, verdict, out_path, self.results_path)
        self.assertFalse(os.path.exists(out_path))

    def test_writer_blocks_structured_numbers_without_results_source(self):
        spec = load_spec(self.write_config())
        verdict = score(spec, self.results_path)
        verdict.headline_coef = 999.0

        with self.assertRaises(ProvenanceError):
            write_manuscript(spec, verdict, os.path.join(self.workdir, "draft.tex"), self.results_path)

    def test_writer_scans_claim_label_for_fabricated_numbers(self):
        # The title and claim label come straight from the YAML and must be
        # provenance-checked too, not just the abstract/results/table.
        spec = load_spec(self.write_config())
        verdict = score(spec, self.results_path)
        spec.claim.label = "a fabricated 42 percent effect"
        with self.assertRaises(ProvenanceError):
            write_manuscript(spec, verdict, os.path.join(self.workdir, "draft.tex"), self.results_path)

    def test_provenance_rejects_fabricated_small_integer(self):
        # A small integer that is neither a source, a derived value, nor a
        # structural count must be rejected (the old 0..N whitelist let it pass).
        from econd2p.provenance import verify_writer_provenance
        from econd2p.results import CheckResult, Verdict
        results = os.path.join(self.workdir, "prov_src.csv")
        with open(results, "w", encoding="utf-8") as handle:
            handle.write("check,coef,se,cl_p,wcr_p,lo,hi,aux,n\n")
            handle.write("base,0.9,,0.01,,,,,50\n")
        checks = [CheckResult(f"c{i}", "FAIL" if i == 0 else "PASS", "m") for i in range(5)]
        verdict = Verdict("ROBUST", "assert", 0.9, checks, [], [], "5 checks; 1 fails.")
        with self.assertRaises(ProvenanceError):
            verify_writer_provenance(verdict, "we ran 3 extra regressions", results)

    def test_provenance_ignores_digits_inside_variable_names(self):
        # Variable names with digit suffixes are common controls (e.g. r79).
        # The provenance guard should still reject standalone fabricated
        # numbers, but it must not parse the trailing 9 in r79 as data.
        from econd2p.provenance import verify_writer_provenance
        from econd2p.results import CheckResult, Verdict
        results = os.path.join(self.workdir, "prov_src.csv")
        with open(results, "w", encoding="utf-8") as handle:
            handle.write("check,coef,se,cl_p,wcr_p,lo,hi,aux,n\n")
            handle.write("base,0.9,,0.01,,,,,50\n")
        checks = [CheckResult("baseline", "PASS", "baseline = 0.900", 0.9, 0.01)]
        verdict = Verdict("ROBUST", "assert", 0.9, checks, [], [], "1 checks; 0 fails.")

        report = verify_writer_provenance(verdict, "controls include lngdp r79 and lnodr.", results)
        self.assertEqual(0, report.text_values)

    def _decision_step(self, report: dict) -> str:
        with open(report["decisions"][0]["json"], encoding="utf-8") as handle:
            return json.load(handle)["step"]


if __name__ == "__main__":
    unittest.main()
