"""End-to-end Stata regression for the synthetic designs.

This is the test that frozen `econd2p_results.csv` fixtures structurally cannot
provide: it generates each battery do-file, runs it in *real* Stata, parses the
exported results, and scores them. It is skipped automatically when Stata is not
discoverable (install Stata on the default path or set ECOND2P_STATA) so the rest
of the suite stays Stata-free.

It runs in a temporary workdir and never touches the committed fixtures.
"""
from __future__ import annotations

import os
import shutil
import tempfile
import unittest

import yaml

from econd2p.pipeline import find_stata, run
from econd2p.spec import load_spec

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CONFIGS = {
    "cross_section": "configs/examples/cross_section_synthetic.yaml",
    "did": "configs/examples/did_synthetic.yaml",
    "iv": "configs/examples/iv_synthetic.yaml",
}


@unittest.skipUnless(find_stata(), "Stata not found (set ECOND2P_STATA); end-to-end battery skipped")
class StataEndToEndTests(unittest.TestCase):
    def test_synthetic_designs_run_in_real_stata_and_are_robust(self):
        for name, relative in CONFIGS.items():
            with self.subTest(design=name):
                source = load_spec(os.path.join(ROOT, relative))
                source_dir = os.path.join(ROOT, source.workdir)
                with tempfile.TemporaryDirectory() as workdir:
                    shutil.copyfile(os.path.join(source_dir, source.data),
                                    os.path.join(workdir, source.data))
                    with open(os.path.join(ROOT, relative), encoding="utf-8") as handle:
                        raw = yaml.safe_load(handle)
                    raw["workdir"] = workdir
                    config_path = os.path.join(workdir, "spec.yaml")
                    with open(config_path, "w", encoding="utf-8") as handle:
                        yaml.safe_dump(raw, handle, sort_keys=False)

                    report = run(config_path, run_stata=True, do_review=False, force_stata=True)

                    self.assertEqual("ok", report["status"], msg=str(report.get("message")))
                    self.assertTrue(report["ran_stata"])
                    self.assertEqual("ROBUST", report["verdict"]["label"])
                    self.assertEqual([], report["contract_issues"])


if __name__ == "__main__":
    unittest.main()
