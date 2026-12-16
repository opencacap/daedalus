"""Verify that a daedalus-land round that did not finish is `incomplete`, keeps its baseline, and never passes."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from land_fixtures import DRIVER, RoundCase, core_report, finding, numbered, recorded

sys.path.insert(0, str(DRIVER.parent))
from daedalus_land import gitio  # noqa: E402

STOPPED = {"version": 1, "status": "stopped", "reason": "Review stopped: 'main' and HEAD share no history."}
NO_LENS_RESULT = core_report(
    finding(severity="L"), verification={"status": "INCOMPLETE", "reasons": ["security returned no result"]}
)


class FailureCase(RoundCase):
    """Round 1 has passed on a PR that added line 21. A push then added line 22."""

    def setUp(self):
        super().setUp()
        self.reviewed = self.push(**{"src/app.py": numbered(21)})
        self.round("r1", replay=[recorded(core_report(), cost=1.0)])
        self.push(**{"src/app.py": numbered(22)})

    def later(self, *args, replay, state="r1", name="r2"):
        return self.round(name, *args, replay=replay, state=state)


class IncompleteRoundTest(FailureCase):
    def test_each_failure_makes_the_round_incomplete_without_advancing(self):
        failures = {
            "usage limit, resets at 2026-12-01T15:45:00Z": [
                recorded(cost=0.4, error="usage-limit", detail="2026-12-01T15:45:00Z")
            ],
            "usage limit, reset time unknown": [recorded(cost=0.4, error="usage-limit")],
            "model overloaded after 3 attempts": [recorded(cost=0.1, error="overload")] * 3,
            "review failed: claude exited with status 1": [
                recorded(error="failed", detail="claude exited with status 1")
            ],
            "security returned no result": [recorded(NO_LENS_RESULT)],
            "Review stopped: 'main' and HEAD share no history.": [recorded(STOPPED)],
            "review failed: the reply is not a code review report": [recorded({"answer": 42})],
            "review failed: the report holds a malformed finding": [recorded(core_report(finding(line="soon")))],
        }
        for reason, replay in failures.items():
            with self.subTest(reason=reason):
                result = self.later(replay=replay)

                record = result.state["rounds"][-1]
                self.assertEqual((record["kind"], record["complete"], record["posted"]), ("delta", False, []))
                self.assertEqual(result.gate["reasons"], [reason])
                self.assertEqual(result.gate["state"], "incomplete")
                self.assertEqual(result.gate["summary"], f"incomplete: {reason}")
                self.assertEqual(result.state["gate"]["state"], "incomplete")
                self.assertEqual(result.state["lastReviewedSha"], self.reviewed)
                self.assertEqual(result.state["findings"], [])
                self.assertIsNone(result.payload["block"])
                self.assertEqual(record["cost"], sum(entry["cost"] for entry in replay))

    def test_a_round_over_budget_is_incomplete_and_says_how_to_raise_the_budget_for_one_run(self):
        result = self.later(replay=[recorded(cost=15.2, error="budget")])

        self.assertEqual(result.gate["reasons"], ["budget exceeded ($15.20 of $15.00)"])
        self.assertEqual(result.gate["summary"], "incomplete: budget exceeded ($15.20 of $15.00); "
                                                 "raise the budget for one run with `--budget`")
        self.assertEqual((result.gate["state"], result.state["lastReviewedSha"]), ("incomplete", self.reviewed))

    def test_a_long_reason_from_the_model_is_cut(self):
        stopped = {"version": 1, "status": "stopped", "reason": "Review stopped: " + "too long " * 200}

        reason, = self.later(replay=[recorded(stopped)]).gate["reasons"]

        self.assertEqual(len(reason), 300)
        self.assertTrue(reason.startswith("Review stopped: too long") and reason.endswith("…"), reason)

    def test_a_review_that_ends_over_budget_is_incomplete_although_it_returned_a_report(self):
        result = self.later(replay=[recorded(core_report(finding(severity="L")), cost=15.5)])

        self.assertEqual(result.gate["reasons"], ["budget exceeded ($15.50 of $15.00)"])
        self.assertEqual(result.state["findings"], [])

    def test_budget_replaces_the_round_budget_for_one_run(self):
        result = self.later("--budget", "3.5", replay=[recorded(cost=3.6, error="budget")])

        self.assertEqual(result.report["calls"][0]["budgetUsd"], 3.5)
        self.assertEqual(result.gate["reasons"], ["budget exceeded ($3.60 of $3.50)"])

    def test_the_round_after_an_incomplete_one_reviews_from_the_same_baseline(self):
        self.later(replay=[recorded(cost=0.2, error="failed", detail="timed out")])
        head = self.push(**{"src/app.py": numbered(23)})

        result = self.later(replay=[recorded(core_report())], state="r2", name="r3")

        self.assertEqual(result.report["reason"], f"changes since {self.reviewed[:7]}")
        self.assertEqual(result.report["delta"]["lines"], 2)
        self.assertEqual(result.state["lastReviewedSha"], head)
        self.assertEqual(result.gate["state"], "pass")

    def test_an_incomplete_full_round_is_run_again_on_its_head_and_never_skipped_into_a_pass(self):
        head = self.repo.git("rev-parse", "HEAD")
        self.later(replay=[recorded(core_report())])  # round 2 passes on this head
        failed = self.later("--full", replay=[recorded(error="usage-limit")], state="r2", name="r3")

        again = self.later(replay=[recorded(core_report())], state="r3", name="r4")

        self.assertEqual(failed.gate["state"], "incomplete")
        self.assertEqual((again.state["rounds"][-1]["kind"], again.report["reason"]),
                         ("full", f"the full round on {head[:7]} was incomplete"))
        self.assertEqual([call["step"] for call in again.report["calls"]], ["review"])
        self.assertEqual(again.gate["state"], "pass")

    def test_an_incomplete_first_round_leaves_no_baseline(self):
        first = self.round("first", replay=[recorded(error="usage-limit")])

        second = self.round("second", replay=[recorded(core_report())], state="first")

        self.assertIsNone(first.state["lastReviewedSha"])
        self.assertEqual([r["kind"] for r in second.state["rounds"]], ["full", "full"])


@unittest.skipUnless(os.name == "posix", "the fake git executable needs POSIX exec bits")
class GitTimeoutTest(unittest.TestCase):
    def test_a_git_command_that_hangs_stops_the_round(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "git"
            fake.write_text("#!/bin/sh\nexec sleep 30\n", encoding="utf-8")
            fake.chmod(0o755)
            with mock.patch.dict(os.environ, {"PATH": f"{tmp}{os.pathsep}{os.environ['PATH']}"}), \
                    mock.patch.object(gitio, "GIT_TIMEOUT_SECONDS", 0.2):
                with self.assertRaisesRegex(gitio.Stop, r"^git status timed out after 0\.2 seconds$"):
                    gitio.git(tmp, "status", check=False)


class OverloadTest(FailureCase):
    def test_an_overloaded_call_is_retried_within_what_is_left_of_the_budget(self):
        overloaded = recorded(cost=0.5, error="overload")

        result = self.later(replay=[overloaded, overloaded, recorded(core_report(finding(severity="L")), cost=2.0)])

        self.assertEqual([call["budgetUsd"] for call in result.report["calls"]], [15, 14.5, 14.0])
        self.assertEqual(result.state["rounds"][-1]["cost"], 3.0)
        self.assertEqual(result.gate["state"], "pass")
        self.assertEqual(result.state["rounds"][-1]["posted"], ["F1"])


class WorkflowRefusedTest(FailureCase):
    REFUSED = recorded(cost=0.1, error="refused", detail="the Workflow tool was denied")

    def test_a_refused_workflow_reruns_once_on_the_skill_path(self):
        result = self.later(replay=[self.REFUSED, recorded(core_report(), cost=1.0)])

        first, second = result.report["calls"]
        self.assertEqual((first["path"], second["path"]), ("workflow", "skill"))
        self.assertIn("--workflow", first["prompt"])
        self.assertNotIn("--workflow", second["prompt"])
        self.assertEqual(result.gate["state"], "pass")
        self.assertIn("Workflow path refused before any agent started (the Workflow tool was denied); "
                      "reran on the skill path", result.report["notes"])
        self.assertIn("reran on the skill path", result.text("state-comment.md"))

    def test_the_fallback_happens_only_once(self):
        result = self.later(replay=[self.REFUSED, self.REFUSED])

        self.assertEqual(len(result.report["calls"]), 2)
        self.assertEqual(result.gate["reasons"], ["review failed: the Workflow tool was denied"])

    def test_the_skill_path_never_falls_back(self):
        result = self.later("--path", "skill", replay=[recorded(error="failed", detail="no result")])

        self.assertEqual([call["path"] for call in result.report["calls"]], ["skill"])
        self.assertEqual(result.gate["state"], "incomplete")


class SpecTest(FailureCase):
    NO_SPEC = recorded({"version": 1, "status": "stopped",
                        "reason": "Review stopped: no spec found; pass --spec <path | issue | none>."}, cost=0.2)

    def prompts(self, result):
        return [call["prompt"].removesuffix(" --workflow") for call in result.report["calls"]]

    def test_a_full_round_lets_the_review_find_the_spec_and_reruns_once_with_none_when_there_is_none(self):
        result = self.later("--full", replay=[self.NO_SPEC, recorded(core_report())])

        self.assertEqual(self.prompts(result), ["/daedalus-core:code-review main --json --no-checks",
                                                "/daedalus-core:code-review main --json --no-checks --spec none"])
        self.assertEqual(result.gate["state"], "pass")
        self.assertIn("the review config leads to no spec: reran with --spec none, so the spec lens did not run",
                      result.text("state-comment.md"))

        named = self.later("--full", "--spec", "docs/spec.md", replay=[self.NO_SPEC], name="r3")

        self.assertEqual(self.prompts(named), ["/daedalus-core:code-review main --json --spec docs/spec.md --no-checks"])
        self.assertEqual(named.gate["state"], "incomplete")
        self.assertIn(" --spec none --diff ", self.later(replay=[recorded(core_report())], name="r4").report["calls"][0]["prompt"])


class GateOrderTest(FailureCase):
    def test_blocked_comes_before_incomplete(self):
        self.round("r1", replay=[recorded(core_report(finding(line="21", severity="H")))])
        self.push(**{"src/app.py": numbered(23)})

        result = self.later(replay=[recorded(error="usage-limit")])

        self.assertEqual(result.gate["state"], "blocked")
        self.assertEqual(result.gate["summary"],
                         "blocked: 1 blocking (F1 H); round incomplete: usage limit, reset time unknown")

    def test_an_incomplete_round_never_carries_an_earlier_pass_forward(self):
        result = self.later(replay=[recorded(error="usage-limit")])

        self.assertEqual(result.gate["state"], "incomplete")


if __name__ == "__main__":
    unittest.main()
