from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout

import yaml

from econd2p.__main__ import main
from econd2p.pipeline import run
from econd2p.spec import load_spec

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SYNTHETIC_CONFIGS = [
    "configs/examples/did_synthetic.yaml",
    "configs/examples/iv_synthetic.yaml",
    "configs/examples/cross_section_synthetic.yaml",
]


class ReportCliRegressionTests(unittest.TestCase):
    def test_synthetic_designs_write_report_and_standards(self):
        for relative in SYNTHETIC_CONFIGS:
            with self.subTest(config=relative):
                with tempfile.TemporaryDirectory() as workdir:
                    config_path = self._live_config(relative, workdir)
                    report = run(config_path, run_stata=False, do_review=False)
                    report_path = os.path.join(workdir, "econd2p_report.json")

                    self.assertEqual("ok", report["status"])
                    self.assertEqual([], report["contract_issues"])
                    self.assertTrue(os.path.isfile(report_path))
                    self.assertTrue(os.path.isfile(report["standards_json"]))
                    self.assertTrue(report["standards"]["gate_passed"])
                    self.assertTrue(os.path.abspath(report["checks_json"]).startswith(os.path.abspath(workdir)))
                    self.assertTrue(os.path.abspath(report["verdict_json"]).startswith(os.path.abspath(workdir)))

                    with open(report_path, encoding="utf-8") as handle:
                        saved = json.load(handle)
                    self.assertIn("standards", saved)
                    self.assertEqual(report["standards"]["gate_passed"], saved["standards"]["gate_passed"])

    def test_cli_prints_standards_summary(self):
        with tempfile.TemporaryDirectory() as workdir:
            config_path = self._live_config("configs/examples/cross_section_synthetic.yaml", workdir)
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main([config_path, "--no-stata", "--no-review"])

            output = buffer.getvalue()
            self.assertEqual(0, code)
            self.assertIn("STANDARD: PASS", output)
            self.assertIn("STANDARDS  :", output)
            self.assertIn("econd2p_standards.json", output)
            self.assertIn(workdir, output)

    def _live_config(self, relative: str, workdir: str) -> str:
        source_config = os.path.join(ROOT, relative)
        source_spec = load_spec(source_config)
        source_workdir = os.path.join(ROOT, source_spec.workdir)
        data_name = os.path.basename(source_spec.data)
        shutil.copyfile(os.path.join(source_workdir, source_spec.data),
                        os.path.join(workdir, data_name))
        shutil.copyfile(os.path.join(source_workdir, "econd2p_results.csv"),
                        os.path.join(workdir, "econd2p_results.csv"))

        with open(source_config, encoding="utf-8") as handle:
            raw = yaml.safe_load(handle)
        raw["workdir"] = workdir
        raw["data"] = data_name
        config_path = os.path.join(workdir, "spec.yaml")
        with open(config_path, "w", encoding="utf-8") as handle:
            yaml.safe_dump(raw, handle, sort_keys=False)
        return config_path


if __name__ == "__main__":
    unittest.main()
