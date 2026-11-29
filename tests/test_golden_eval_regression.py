"""Regression test executing the Golden Dataset Evaluation Harness."""

from __future__ import annotations

import json
import unittest

from eval.run_eval_harness import (
    EVAL_CONFIG_PATH,
    GOLDEN_EVALSET_PATH,
    run_golden_evaluation,
)


class TestGoldenEvalRegression(unittest.TestCase):
    def test_evalset_and_config_json_are_valid(self) -> None:
        evalset = json.loads(GOLDEN_EVALSET_PATH.read_text(encoding="utf-8"))
        config = json.loads(EVAL_CONFIG_PATH.read_text(encoding="utf-8"))
        self.assertEqual(evalset["eval_set_id"], "trialmatch_ops_golden_v1")
        self.assertEqual(len(evalset["eval_cases"]), 6)
        self.assertIn("tool_trajectory_avg_score", config["criteria"])

    def test_all_golden_eval_cases_pass_without_regression(self) -> None:
        scorecard = run_golden_evaluation()
        self.assertEqual(
            scorecard["passed_cases"],
            scorecard["total_cases"],
            f"Golden eval regression detected: {json.dumps(scorecard, indent=2)}",
        )
        self.assertEqual(scorecard["pass_rate"], 1.0)


if __name__ == "__main__":
    unittest.main()
