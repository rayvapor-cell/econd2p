from __future__ import annotations

import copy
import csv
import json
import os
import unittest

from econd2p.design import get_design
from econd2p.score import score
from econd2p.spec import load_spec
from econd2p.stata_gen import generate_dofile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CONFIGS = {
    "panel_fe": "configs/opera.yaml",
    "did": "configs/examples/did_synthetic.yaml",
    "iv": "configs/examples/iv_synthetic.yaml",
    "cross_section": "configs/examples/cross_section_synthetic.yaml",
}

EXPECTED = {
    "panel_fe": "FAILED",
    "did": "ROBUST",
    "iv": "ROBUST",
    "cross_section": "ROBUST",
}


def load_rows(path: str) -> dict[str, dict]:
    with open(path, newline="", encoding="utf-8-sig") as handle:
        return {row["check"]: row for row in csv.DictReader(handle)}


def load_row_list(path: str) -> list[dict]:
    with open(path, newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def clean_panel_rows() -> dict[str, dict]:
    """A panel-FE battery on which every decisive gate passes (-> ROBUST)."""
    def row(check: str, **kw) -> dict:
        base = {"check": check, "coef": "", "se": "", "cl_p": "", "wcr_p": "",
                "lo": "", "hi": "", "aux": "", "n": "384"}
        base.update(kw)
        return base
    return {
        "reghdfe_base": row("reghdfe_base", coef="-0.50", se="0.10", cl_p="0.010"),
        "reghdfe_lin": row("reghdfe_lin", coef="-0.45", se="0.10", cl_p="0.020"),
        "reghdfe_quad": row("reghdfe_quad", coef="-0.45", se="0.10", cl_p="0.020"),
        "ppml_base": row("ppml_base", coef="-0.45", se="0.10", cl_p="0.010"),
        "ppml_lin": row("ppml_lin", coef="-0.40", se="0.10", cl_p="0.020"),
        "placebo_lead": row("placebo_lead", coef="-0.05", se="0.10", cl_p="0.600"),
        "leave_one_out": row("leave_one_out", lo="-0.60", hi="-0.40", aux="0.95"),
        "magnitude": row("magnitude", coef="-0.50", lo="-0.45", aux="1.10", n=""),
    }


class DesignProfileTests(unittest.TestCase):
    def spec(self, design_name: str):
        return load_spec(os.path.join(ROOT, CONFIGS[design_name]))

    def rows(self, design_name: str) -> dict[str, dict]:
        spec = self.spec(design_name)
        return load_rows(os.path.join(ROOT, spec.workdir, "econd2p_results.csv"))

    def test_golden_verdicts(self):
        for design_name, expected in EXPECTED.items():
            with self.subTest(design=design_name):
                spec = self.spec(design_name)
                verdict = score(spec, os.path.join(ROOT, spec.workdir, "econd2p_results.csv"))
                self.assertEqual(expected, verdict.label)

    def test_opera_matches_per_item_golden(self):
        spec = self.spec("panel_fe")
        live_results = os.path.join(spec.workdir, "econd2p_results.csv")
        golden_dir = os.path.join(ROOT, "tests", "golden", "opera_v1")
        golden_results = os.path.join(golden_dir, "econd2p_results.csv")
        golden_verdict = os.path.join(golden_dir, "econd2p_verdict.json")

        self._assert_result_rows_equal(load_row_list(golden_results), load_row_list(live_results))

        verdict = score(spec, live_results)
        with open(golden_verdict, encoding="utf-8") as handle:
            expected = json.load(handle)
        self.assertEqual(expected["label"], verdict.label)
        self.assertEqual(expected["directive"], verdict.directive)
        self.assertAlmostEqual(expected["headline_coef"], verdict.headline_coef, places=12)
        self.assertEqual(expected["core_failures"], verdict.core_failures)
        self.assertEqual(expected["survivors"], verdict.survivors)
        self.assertEqual(expected["undetermined_reasons"], verdict.undetermined_reasons)
        self.assertEqual(expected["summary"], verdict.summary)
        self.assertEqual(len(expected["checks"]), len(verdict.checks))
        for expected_check, actual in zip(expected["checks"], verdict.checks):
            with self.subTest(check=expected_check["check"]):
                self.assertEqual(expected_check["check"], actual.check)
                self.assertEqual(expected_check["status"], actual.status)
                self.assertEqual(expected_check["message"], actual.message)
                self._assert_optional_float(expected_check["coef"], actual.coef)
                self._assert_optional_float(expected_check["p"], actual.p)
                self.assertEqual(expected_check["extra"], actual.extra)

    def test_generated_dofiles_have_no_placeholders(self):
        for design_name in CONFIGS:
            with self.subTest(design=design_name):
                dofile = generate_dofile(self.spec(design_name))
                self.assertNotIn("@PROJECT@", dofile)
                self.assertNotIn("@OUTCOME@", dofile)
                self.assertNotIn("@TREAT@", dofile)

    def test_assumption_reviews_are_not_decisive(self):
        for design_name in ("did", "iv", "cross_section"):
            with self.subTest(design=design_name):
                assumptions = [c for c in get_design(design_name).battery() if c.kind == "assumption_review"]
                self.assertTrue(assumptions)
                self.assertTrue(all(not c.decisive for c in assumptions))

    def test_did_gate_and_diagnostic_separation(self):
        spec = self.spec("did")
        design = get_design("did")
        rows = self.rows("did")

        gate_fail = copy.deepcopy(rows)
        gate_fail["event_pre_joint"]["cl_p"] = "0.01"
        self.assertEqual("FAILED", design.score(spec, gate_fail).label)

        diagnostic_fail = copy.deepcopy(rows)
        diagnostic_fail["csdid_att"]["coef"] = "0.20"
        self.assertEqual("FRAGILE", design.score(spec, diagnostic_fail).label)

        missing_gate = copy.deepcopy(rows)
        missing_gate.pop("event_pre_joint")
        self.assertEqual("UNDETERMINED", design.score(spec, missing_gate).label)

    def test_iv_gate_and_diagnostic_separation(self):
        spec = self.spec("iv")
        design = get_design("iv")
        rows = self.rows("iv")

        gate_fail = copy.deepcopy(rows)
        gate_fail["first_stage"]["aux"] = "5.0"
        self.assertEqual("FAILED", design.score(spec, gate_fail).label)

        diagnostic_fail = copy.deepcopy(rows)
        diagnostic_fail["liml"]["coef"] = "-0.10"
        self.assertEqual("FRAGILE", design.score(spec, diagnostic_fail).label)

        missing_gate = copy.deepcopy(rows)
        missing_gate.pop("first_stage")
        self.assertEqual("UNDETERMINED", design.score(spec, missing_gate).label)

    def test_cross_section_gate_and_diagnostic_separation(self):
        spec = self.spec("cross_section")
        design = get_design("cross_section")
        rows = self.rows("cross_section")

        gate_fail = copy.deepcopy(rows)
        gate_fail["placebo_outcome"]["cl_p"] = "0.01"
        self.assertEqual("FAILED", design.score(spec, gate_fail).label)

        diagnostic_fail = copy.deepcopy(rows)
        diagnostic_fail["influence_trim"]["coef"] = "-0.05"
        self.assertEqual("FRAGILE", design.score(spec, diagnostic_fail).label)

        missing_gate = copy.deepcopy(rows)
        missing_gate.pop("functional_form")
        self.assertEqual("UNDETERMINED", design.score(spec, missing_gate).label)

    def test_panel_fe_gate_and_diagnostic_separation(self):
        spec = self.spec("panel_fe")
        design = get_design("panel_fe")
        clean = clean_panel_rows()
        self.assertEqual("ROBUST", design.score(spec, clean).label)

        # A missing decisive gate must escalate, not silently survive as ROBUST.
        for gate in (("reghdfe_lin",), ("reghdfe_quad",), ("reghdfe_lin", "reghdfe_quad"),
                     ("placebo_lead",), ("magnitude",)):
            missing = copy.deepcopy(clean)
            for key in gate:
                missing.pop(key)
            self.assertEqual("UNDETERMINED", design.score(spec, missing).label,
                             msg=f"dropping {gate} must yield UNDETERMINED")

        gate_fail = copy.deepcopy(clean)
        gate_fail["placebo_lead"]["cl_p"] = "0.001"
        self.assertEqual("FAILED", design.score(spec, gate_fail).label)

        diagnostic_fail = copy.deepcopy(clean)
        diagnostic_fail["ppml_base"]["cl_p"] = "0.500"
        self.assertEqual("FRAGILE", design.score(spec, diagnostic_fail).label)

    def _assert_result_rows_equal(self, expected_rows: list[dict], actual_rows: list[dict]) -> None:
        self.assertEqual([row["check"] for row in expected_rows], [row["check"] for row in actual_rows])
        for expected, actual in zip(expected_rows, actual_rows):
            with self.subTest(result_row=expected["check"]):
                self.assertEqual(set(expected), set(actual))
                for key in expected:
                    if key == "check":
                        self.assertEqual(expected[key], actual[key])
                    else:
                        self._assert_optional_float(expected[key], actual[key])

    def _assert_optional_float(self, expected, actual) -> None:
        if expected in (None, ""):
            self.assertTrue(actual in (None, ""), msg=f"expected blank/null, got {actual!r}")
        else:
            self.assertIsNotNone(actual)
            self.assertAlmostEqual(float(expected), float(actual), places=12)


if __name__ == "__main__":
    unittest.main()
