from __future__ import annotations

import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import yaml

from econd2p.escalate import Decision, write_decision
from econd2p.pipeline import run
from econd2p.review import parse_vote, review
from econd2p.runner import run_stata_bounded
from econd2p.score import score
from econd2p.spec import load_spec

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class EscalationTests(unittest.TestCase):
    def test_decision_contract_writes_json_and_text(self):
        with tempfile.TemporaryDirectory() as workdir:
            paths = write_decision(workdir, Decision(
                step="test",
                question="Choose a path",
                context={"project": "x"},
                observed={"status": "failed"},
                options=[{"id": "stop", "label": "Stop", "description": "Stop safely."}],
                recommended_default="stop",
                artifacts=["a.log"],
            ))
            self.assertTrue(os.path.isfile(paths["json"]))
            self.assertTrue(os.path.isfile(paths["text"]))
            with open(paths["json"], encoding="utf-8") as handle:
                payload = json.load(handle)
            self.assertEqual("test", payload["step"])
            self.assertIn("schema_version", payload)

    def test_runner_is_bounded_and_escalates(self):
        with tempfile.TemporaryDirectory() as workdir:
            do_path = os.path.join(workdir, "job.do")
            results_path = os.path.join(workdir, "econd2p_results.csv")
            with open(do_path, "w", encoding="utf-8") as handle:
                handle.write("bad command\n")

            calls = []

            def failing_executor(*args, **kwargs):
                calls.append(args)
                return SimpleNamespace(returncode=1, stdout="command bad is unrecognized\nr(199);")

            result = run_stata_bounded(
                "stata.exe", do_path, workdir, results_path,
                max_attempts=3, executor=failing_executor,
            )
            self.assertEqual("failed", result.status)
            self.assertEqual(3, result.attempts)
            self.assertEqual(3, len(calls))
            self.assertEqual(199, result.errors[-1]["return_code"])
            self.assertTrue(os.path.isfile(result.decision["json"]))

    def test_runner_can_succeed_before_limit(self):
        with tempfile.TemporaryDirectory() as workdir:
            do_path = os.path.join(workdir, "job.do")
            results_path = os.path.join(workdir, "econd2p_results.csv")
            with open(do_path, "w", encoding="utf-8") as handle:
                handle.write("do work\n")
            state = {"calls": 0}

            def executor(*args, **kwargs):
                state["calls"] += 1
                if state["calls"] == 2:
                    with open(results_path, "w", encoding="utf-8") as handle:
                        handle.write("check,coef,se,cl_p,wcr_p,lo,hi,aux,n\nbase,1,,,,,,,,\n")
                    return SimpleNamespace(returncode=0, stdout="ok")
                return SimpleNamespace(returncode=1, stdout="r(111);")

            result = run_stata_bounded(
                "stata.exe", do_path, workdir, results_path,
                max_attempts=4, executor=executor,
            )
            self.assertEqual("ok", result.status)
            self.assertEqual(2, result.attempts)
            self.assertIsNone(result.decision)

    def test_vote_parser_and_bounded_review(self):
        self.assertEqual("DISAGREE", parse_vote("AGREE earlier\nDISAGREE final"))
        # Negation/embedded mentions must not flip a disagreement into an AGREE.
        self.assertNotEqual("AGREE", parse_vote("I DISAGREE that we should AGREE with this verdict"))
        self.assertNotEqual("AGREE", parse_vote("We do not agree with the tool's conclusion."))
        self.assertEqual("DISAGREE", parse_vote("Reasoning here.\nDISAGREE: the first stage is weak."))
        spec = load_spec(os.path.join(ROOT, "configs/examples/did_synthetic.yaml"))
        spec.reviewers = ["agree_backend", "disagree_backend"]
        spec.review_max_rounds = 2
        spec.review_disagree_threshold = 1
        verdict = score(spec, os.path.join(ROOT, spec.workdir, "econd2p_results.csv"))
        state = {"calls": 0}

        def agree_backend(prompt):
            return "Audit is coherent.\nAGREE: retain the verdict."

        def disagree_backend(prompt):
            state["calls"] += 1
            if state["calls"] == 1:
                return "I need another test."
            return "The missing test is material.\nDISAGREE: add it."

        results = review(
            spec, verdict,
            backends={"agree_backend": agree_backend, "disagree_backend": disagree_backend},
        )
        self.assertEqual(1, results["_summary"]["agree"])
        self.assertEqual(1, results["_summary"]["disagree"])
        self.assertTrue(results["_summary"]["needs_escalation"])
        self.assertEqual(2, results["disagree_backend"]["attempts"])

    def test_undetermined_pipeline_writes_decision(self):
        with tempfile.TemporaryDirectory() as workdir:
            data_path = os.path.join(workdir, "data.csv")
            results_path = os.path.join(workdir, "econd2p_results.csv")
            config_path = os.path.join(workdir, "spec.yaml")
            with open(data_path, "w", encoding="utf-8") as handle:
                handle.write("y,x,c,p\n1,1,1,0\n2,2,1,0\n")
            with open(results_path, "w", encoding="utf-8") as handle:
                handle.write(
                    "check,coef,se,cl_p,wcr_p,lo,hi,aux,n\n"
                    "ols_base,0.2,0.1,0.04,,,,,2\n"
                    "placebo_outcome,0.0,0.1,0.9,,,,,2\n"
                )
            config = {
                "project": "undetermined_test",
                "workdir": workdir,
                "data": "data.csv",
                "design": "cross_section",
                "roles": {"outcome": "y", "treatment": "x", "controls": ["c"]},
                "design_params": {"placebo_outcome": "p"},
                "claim": {"sign": "positive", "kind": "level", "magnitude": 0.2},
                "review": {"reviewers": []},
            }
            with open(config_path, "w", encoding="utf-8") as handle:
                yaml.safe_dump(config, handle)

            report = run(config_path, run_stata=False, do_review=False)
            self.assertEqual("needs_decision", report["status"])
            self.assertEqual("UNDETERMINED", report["verdict"]["label"])
            self.assertTrue(report["decisions"])
            self.assertTrue(os.path.isfile(report["decisions"][0]["json"]))

    def test_missing_stata_writes_decision(self):
        with tempfile.TemporaryDirectory() as workdir:
            data_path = os.path.join(workdir, "data.csv")
            config_path = os.path.join(workdir, "spec.yaml")
            with open(data_path, "w", encoding="utf-8") as handle:
                handle.write("y,x,c,p\n1,1,1,0\n")
            config = {
                "project": "missing_stata_test",
                "workdir": workdir,
                "data": "data.csv",
                "design": "cross_section",
                "roles": {"outcome": "y", "treatment": "x", "controls": ["c"]},
                "design_params": {"placebo_outcome": "p"},
                "claim": {"sign": "positive", "kind": "level", "magnitude": 0.2},
                "review": {"reviewers": []},
            }
            with open(config_path, "w", encoding="utf-8") as handle:
                yaml.safe_dump(config, handle)

            with patch("econd2p.pipeline.find_stata", return_value=None):
                report = run(config_path, run_stata=True, do_review=False)
            self.assertEqual("needs_decision", report["status"])
            self.assertTrue(os.path.isfile(report["decisions"][0]["json"]))


    def test_runner_applies_repair_callback(self):
        with tempfile.TemporaryDirectory() as workdir:
            do_path = os.path.join(workdir, "job.do")
            results_path = os.path.join(workdir, "econd2p_results.csv")
            with open(do_path, "w", encoding="utf-8") as handle:
                handle.write("broken\n")

            def executor(*args, **kwargs):
                with open(do_path, encoding="utf-8") as handle:
                    source = handle.read()
                if "fixed" in source:
                    with open(results_path, "w", encoding="utf-8") as handle:
                        handle.write("check,coef,se,cl_p,wcr_p,lo,hi,aux,n\nbase,1,,,,,,,,\n")
                    return SimpleNamespace(returncode=0, stdout="ok")
                return SimpleNamespace(returncode=1, stdout="r(199);")

            def repair(source, error, attempt):
                self.assertEqual(1, attempt)
                self.assertEqual(199, error["return_code"])
                return "fixed econd2p_results\n"

            result = run_stata_bounded(
                "stata.exe", do_path, workdir, results_path,
                max_attempts=3, executor=executor, repair=repair,
            )
            self.assertEqual("ok", result.status)
            self.assertEqual(2, result.attempts)


if __name__ == "__main__":
    unittest.main()

