from __future__ import annotations

import csv
import json
import os
import shutil
import tempfile
import unittest

from econd2p.explore import explore_csv
from econd2p.pipeline import run
from econd2p.propose import build_proposal_prompt, propose_from_csv

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def write_csv(path: str, fieldnames: list[str], rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def valid_cross_proposal(confidence: float = 0.95, treatment: str = "schooling") -> dict:
    return {
        "confidence": confidence,
        "ambiguities": [],
        "rationale": "The question states the focal variables and the data are cross-sectional.",
        "spec": {
            "project": "front_half_non_opera",
            "design": "cross_section",
            "roles": {
                "outcome": "wages",
                "treatment": treatment,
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
        },
    }


class FrontHalfTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.workdir = self.temp.name
        self.data = os.path.join(self.workdir, "education.csv")
        rows = []
        for index in range(1, 9):
            rows.append({
                "wages": 20 + index,
                "schooling": 8 + index,
                "experience": index * 2,
                "female": index % 2,
                "height": 160 + index,
                "private_name": f"CONFIDENTIAL_{index}",
            })
        write_csv(self.data, list(rows[0]), rows)

    def tearDown(self):
        self.temp.cleanup()

    def test_profile_detects_panel_and_exact_identity(self):
        path = os.path.join(self.workdir, "panel.csv")
        rows = []
        for unit in (1, 2, 3):
            for year in (2020, 2021):
                a = unit + year - 2019
                b = unit * 2
                rows.append({"id": unit, "year": year, "a": a, "b": b, "total": a + b})
        write_csv(path, list(rows[0]), rows)
        profile = explore_csv(path)
        self.assertEqual("panel", profile["structure"])
        expressions = {trap["expression"] for trap in profile["identity_traps"]}
        self.assertIn("total == a + b", expressions)
        self.assertFalse(profile["privacy"]["raw_rows_included"])

    def test_prompt_contains_metadata_only(self):
        profile = explore_csv(self.data)
        prompt = build_proposal_prompt(profile, "Estimate the effect of schooling on wages.")
        self.assertNotIn(self.workdir, prompt)
        self.assertNotIn("CONFIDENTIAL_1", prompt)
        self.assertIn("private_name", prompt)
        self.assertIn('"raw_rows_included": false', prompt)
        # min/max are literal extreme cell values and must not leave the machine.
        self.assertNotIn('"min":', prompt)
        self.assertNotIn('"max":', prompt)

    def test_singleton_column_value_not_leaked(self):
        path = os.path.join(self.workdir, "singleton.csv")
        write_csv(path, ["id", "secret"], [{"id": 1, "secret": 987654}])
        profile = explore_csv(path)
        prompt = build_proposal_prompt(profile, "Estimate the effect.")
        # A value observed once would be exposed via min/max/mean; it must not.
        self.assertNotIn("987654", prompt)

    def test_high_confidence_proposal_runs_existing_pipeline(self):
        result = propose_from_csv(
            self.data,
            "Estimate the association between schooling and wages, controlling for experience and female.",
            workdir=self.workdir,
            proposer=lambda _prompt: valid_cross_proposal(),
        )
        self.assertEqual("ready", result["status"])
        self.assertEqual([], result["privacy"]["leaks"])
        shutil.copyfile(
            os.path.join(ROOT, "tests", "fixtures", "synthetic", "cross_section_synthetic", "econd2p_results.csv"),
            os.path.join(self.workdir, "econd2p_results.csv"),
        )
        report = run(result["spec"], run_stata=False, do_review=False)
        self.assertEqual("ok", report["status"])
        self.assertEqual("ROBUST", report["verdict"]["label"])
        self.assertEqual([], report["contract_issues"])

    def test_low_confidence_stops_for_confirmation(self):
        result = propose_from_csv(
            self.data, "Does schooling affect wages?", workdir=self.workdir,
            proposer=lambda _prompt: valid_cross_proposal(confidence=0.50),
        )
        self.assertEqual("needs_decision", result["status"])
        self.assertTrue(os.path.isfile(result["decision"]["json"]))
        with open(result["decision"]["json"], encoding="utf-8") as handle:
            decision = json.load(handle)
        self.assertEqual("propose", decision["step"])

    def test_unknown_variable_stops_even_at_high_confidence(self):
        result = propose_from_csv(
            self.data, "Does schooling affect wages?", workdir=self.workdir,
            proposer=lambda _prompt: valid_cross_proposal(treatment="invented_treatment"),
        )
        self.assertEqual("needs_decision", result["status"])
        self.assertTrue(any("unknown variable" in issue for issue in result["validation_issues"]))

    def test_local_heuristic_never_bypasses_confirmation(self):
        result = propose_from_csv(
            self.data, "Does schooling affect wages?", workdir=self.workdir, use_llm=False,
        )
        self.assertEqual("needs_decision", result["status"])
        self.assertEqual("local_heuristic", result["provider"])


if __name__ == "__main__":
    unittest.main()
