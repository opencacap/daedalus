"""Run the code-review Workflow script under node with stubbed agents and read its report."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "plugins/daedalus-core/workflows/code-review-workflow.js"

# The Workflow host runs the script as an async function body with these globals.
# An agent's result is looked up by its label, then by its kind (the label's prefix).
HARNESS = """
const fs = require('fs')
const source = fs.readFileSync(process.argv[1], 'utf8').replace('export const meta', 'const meta')
const { args, agents } = JSON.parse(fs.readFileSync(0, 'utf8'))
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor
const prompts = {}
const agent = async (prompt, { label }) => {
  prompts[label] = prompt
  return label in agents ? agents[label] : agents[label.split(':')[0]]
}
const parallel = (tasks) => Promise.all(tasks.map((task) => task()))
new AsyncFunction('args', 'phase', 'parallel', 'agent', source)(args, () => {}, parallel, agent).then((report) =>
  process.stdout.write(JSON.stringify({ report, prompts })),
)
"""

NOT_BLOCKING = "**Verdict: NOT BLOCKING** — no confirmed C or H finding introduced by this diff."
ARGS = {
    "refs": "/plugin/skills/code-review/references",
    "checklist": "/plugin/skills/security-review/SKILL.md",
    "base": "main",
    "mergeBase": "0000000",
    "diff": "git diff 0000000 HEAD",
    "read": "working tree",
    "files": 1,
    "lenses": ["correctness-a", "security"],
}
AGENTS = {
    "finder": {"status": "no issues", "findings": []},
    "normalize": {"suppressed": [], "groups": []},
    "verify": {"verdict": "CONFIRMED", "origin": "introduced", "citation": "`src/stats.py:13` shows it."},
}


def finding(severity="M", file="src/stats.py", line="13"):
    return {
        "lens": "correctness-a",
        "file": file,
        "line": line,
        "severity": severity,
        "origin": "introduced",
        "title": "Something is wrong",
        "code": "x",
        "claim": "It is wrong.",
        "failure": "It breaks.",
        "rule": "none",
        "fix": "Fix it.",
    }


def run(agents=None, **args):
    """Return the report and the prompt each agent got, by agent label."""
    result = subprocess.run(
        ["node", "-e", HARNESS, str(SCRIPT)],
        input=json.dumps({"args": {**ARGS, **args}, "agents": {**AGENTS, **(agents or {})}}),
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode:
        raise AssertionError(result.stderr)
    output = json.loads(result.stdout)
    return output["report"], output["prompts"]


def review(agents=None, **args):
    return run(agents, **args)[0]


def status_lines(report):
    """Return the verdict line and the verification line that follows it."""
    lines = report.split("\n")
    return lines[2], lines[4]


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class VerificationStatusTest(unittest.TestCase):
    def test_review_passes_only_repository_standards_to_finders_and_verifiers(self):
        _, prompts = run(
            agents={"finder:correctness-a": {"status": "findings", "findings": [finding("H")]}},
            standards=["CODING_STANDARDS.md"],
            rules="/plugin/rules",  # Ignore policy supplied by an older caller.
        )
        for label in ("finder:correctness-a", "verify:src/stats.py:13"):
            self.assertIn("CODING_STANDARDS.md", prompts[label])
            self.assertNotIn("/plugin/rules", prompts[label])

    def test_finder_without_a_result_makes_a_not_blocking_review_incomplete(self):
        verdict, verification = status_lines(review(agents={"finder:security": None}))
        self.assertEqual(verdict, NOT_BLOCKING)
        self.assertEqual(verification, "**Verification: INCOMPLETE** — security returned no result.")

    def test_review_with_every_result_and_passing_checks_is_complete(self):
        checks = [{"command": "npm test", "status": "PASS"}]
        verdict, verification = status_lines(review(agents={"finder:security": {"status": "findings", "findings": [finding()]}}, checks=checks))
        self.assertEqual(verdict, NOT_BLOCKING)
        self.assertEqual(
            verification,
            "**Verification: COMPLETE** — every required check passed, and every finder and verifier returned a result.",
        )

    def test_failed_check_makes_the_review_incomplete_and_is_named(self):
        checks = [{"command": "npm run lint", "status": "PASS"}, {"command": "npm test", "status": "FAIL", "output": "1 failed"}]
        verdict, verification = status_lines(review(checks=checks))
        self.assertEqual(verdict, NOT_BLOCKING)
        self.assertEqual(verification, "**Verification: INCOMPLETE** — check `npm test` failed.")

    def test_check_that_did_not_run_makes_the_review_incomplete_with_its_reason(self):
        checks = [{"command": "npm test", "status": "NOT RUN", "reason": "the host refused it"}]
        _, verification = status_lines(review(checks=checks))
        self.assertEqual(verification, "**Verification: INCOMPLETE** — check `npm test` not run: the host refused it.")

    def test_verifier_without_a_verdict_makes_the_review_incomplete_and_names_the_finding(self):
        agents = {"finder:correctness-a": {"status": "findings", "findings": [finding()]}, "verify": None}
        verdict, verification = status_lines(review(agents=agents))
        self.assertEqual(verdict, NOT_BLOCKING)
        self.assertEqual(verification, "**Verification: INCOMPLETE** — verifier for `src/stats.py:13` returned no result.")

    def test_incomplete_blocking_review_keeps_its_verdict_and_names_every_reason(self):
        agents = {
            "finder:correctness-a": {"status": "findings", "findings": [finding("H")]},
            "finder:security": {"status": "no result", "reason": "the diff command\nwas refused"},
        }
        verdict, verification = status_lines(review(agents=agents, checks=[{"command": "npm test", "status": "FAIL"}]))
        self.assertEqual(verdict, "**Verdict: BLOCKING** — H1 is confirmed and introduced by this diff.")
        self.assertEqual(
            verification,
            "**Verification: INCOMPLETE** — check `npm test` failed; security returned no result (the diff command was refused).",
        )


COMPLETE = "**Verification: COMPLETE** — every required check passed, and every finder and verifier returned a result."


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class NoChecksTest(unittest.TestCase):
    def test_checks_skipped_by_the_caller_are_reported_and_leave_the_review_complete(self):
        report = review(checks="skipped")
        self.assertEqual(status_lines(report), (NOT_BLOCKING, COMPLETE))
        self.assertIn("### Checks\n\nChecks skipped by caller.\n\n### Summary", report)
        self.assertIn(" Checks: skipped by caller. ", report)
        self.assertTrue(report.endswith("Scope gaps: none."))


def tally(**counts):
    return {"C": 0, "H": 0, "M": 0, "L": 0, **counts}


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class JsonReportTest(unittest.TestCase):
    def test_json_report_is_one_object_that_carries_the_whole_review(self):
        report = review(
            agents={"finder:correctness-a": {"status": "findings", "findings": [finding("H")]}},
            json=True,
            baseSha="1111111",
            head="2222222",
            checks=[{"command": "npm test", "status": "PASS"}],
            skipped=[{"id": "spec", "reason": "no spec available"}],
            config="docs/agents/code-review.md",
        )
        self.assertEqual(
            json.loads(report),
            {
                "version": 1,
                "status": "reviewed",
                "base": "1111111",
                "mergeBase": "0000000",
                "head": "2222222",
                "verdict": {"value": "BLOCKING", "reason": "H1 is confirmed and introduced by this diff."},
                "verification": {"status": "COMPLETE", "reasons": []},
                "findings": [
                    {
                        "section": "introduced",
                        "tag": "H1",
                        "lenses": ["correctness-a"],
                        "file": "src/stats.py",
                        "line": "13",
                        "severity": "H",
                        "origin": "introduced",
                        "verdict": "CONFIRMED",
                        "title": "Something is wrong",
                        "code": "x",
                        "claim": "It is wrong.",
                        "failure": "It breaks.",
                        "rule": None,
                        "fix": "Fix it.",
                        "citation": "`src/stats.py:13` shows it.",
                    }
                ],
                "recheck": None,
                "coverage": None,
                "checks": [{"command": "npm test", "status": "PASS", "output": None, "reason": None}],
                "lenses": {"run": ["correctness-a", "security"], "skipped": [{"id": "spec", "reason": "no spec available"}]},
                "counts": {
                    "introduced": tally(H=1),
                    "needs-human": tally(),
                    "pre-existing": tally(),
                    "dropped": {"suppressed": 0, "refuted": 0, "uncertain": 0},
                },
                "config": "docs/agents/code-review.md",
                "scope": {"files": 1, "uncommitted": False, "diff": None},
                "scopeGaps": [],
            },
        )

    def test_json_report_places_each_finding_in_its_section_and_counts_the_dropped_ones(self):
        found = [finding("H"), finding("M", "src/old.py", "3"), finding("C", "src/maybe.py", "7"), finding("M", "src/fine.py", "9")]
        agents = {
            "finder:correctness-a": {"status": "findings", "findings": found},
            "finder:security": {"status": "no result", "reason": "refused"},
            "verify:src/old.py:3": {"verdict": "CONFIRMED", "origin": "pre-existing", "citation": "`src/old.py:3` shows it."},
            "verify:src/maybe.py:7": {"verdict": "UNCERTAIN", "origin": "introduced", "citation": "The caller is not in the repository."},
            "verify:src/fine.py:9": {"verdict": "REFUTED", "origin": "introduced", "citation": "`src/fine.py:2` guards it."},
        }
        report = json.loads(review(agents=agents, json=True, checks="skipped"))
        self.assertEqual(
            [(f["section"], f["tag"], f["file"], f["origin"], f["verdict"]) for f in report["findings"]],
            [
                ("introduced", "H1", "src/stats.py", "introduced", "CONFIRMED"),
                ("needs-human", "C1", "src/maybe.py", "introduced", "UNCERTAIN"),
                ("pre-existing", "M1", "src/old.py", "pre-existing", "CONFIRMED"),
            ],
        )
        self.assertEqual(
            report["counts"],
            {
                "introduced": tally(H=1),
                "needs-human": tally(C=1),
                "pre-existing": tally(M=1),
                "dropped": {"suppressed": 0, "refuted": 1, "uncertain": 0},
            },
        )
        self.assertEqual(report["verdict"]["value"], "BLOCKING")
        self.assertEqual(report["verification"], {"status": "INCOMPLETE", "reasons": ["security returned no result (refused)"]})
        self.assertEqual(report["scopeGaps"], ["security returned no result (refused)"])
        self.assertEqual(report["checks"], "skipped")
        self.assertIsNone(report["config"])

    def test_json_report_carries_the_spec_coverage_and_the_cited_rule(self):
        spec_finding = {**finding("H"), "lens": "spec", "rule": 'docs/spec.md — "Reject an empty code"'}
        rows = [
            {"requirement": "Reject an empty code", "status": "partial", "evidence": "none"},
            {"requirement": "Apply the discount", "status": "done", "evidence": "src/stats.py:9"},
        ]
        report = json.loads(
            review(
                agents={"finder:spec": {"status": "findings", "coverage": rows, "findings": [spec_finding]}},
                json=True,
                lenses=["correctness-a", "spec"],
                spec={"source": "docs/spec.md", "text": "Reject an empty code. Apply the discount."},
            )
        )
        self.assertEqual(report["findings"][0]["rule"], 'docs/spec.md — "Reject an empty code"')
        self.assertEqual(
            report["coverage"],
            {
                "source": "docs/spec.md",
                "rows": [
                    {"requirement": "Reject an empty code", "status": "partial", "evidence": "H1"},
                    {"requirement": "Apply the discount", "status": "done", "evidence": "src/stats.py:9"},
                ],
            },
        )


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class PatchScopeTest(unittest.TestCase):
    PATCH = "/repo/.review/delta.patch"

    def test_every_finder_and_verifier_reviews_the_patch_file_in_place_of_the_branch_diff(self):
        agents = {"finder:correctness-a": {"status": "findings", "findings": [finding()]}}
        report, prompts = run(agents, patch=self.PATCH)
        self.assertEqual(sorted(prompts), ["finder:correctness-a", "finder:security", "normalize", "verify:src/stats.py:13"])
        for label in ("finder:correctness-a", "finder:security", "verify:src/stats.py:13"):
            self.assertIn(self.PATCH, prompts[label], label)
            self.assertNotIn("git diff 0000000 HEAD", prompts[label], label)
        self.assertIn(" Scope: 1 file, `main`...HEAD limited to patch `/repo/.review/delta.patch`. ", report)

    def test_review_without_a_patch_keeps_the_branch_diff_and_its_scope_line(self):
        report, prompts = run()
        self.assertIn("Diff: run `git diff 0000000 HEAD`.", prompts["finder:security"])
        self.assertIn(" Scope: 1 file, `main`...HEAD. ", report)

    def test_json_report_names_the_patch_in_its_scope(self):
        report = json.loads(review(json=True, patch=self.PATCH))
        self.assertEqual(report["scope"], {"files": 1, "uncommitted": False, "diff": self.PATCH})


KNOWN = [
    {"id": "mean-divisor", "file": "src/stats.py", "line": "13", "code": "len(values) - 1", "claim": "mean() divides by one too few.", "rule": None},
    {
        "id": "spread-empty",
        "file": "src/stats.py",
        "line": "20",
        "code": "max(values)",
        "claim": "spread() raises on an empty list.",
        "rule": None,
        "dispute": "The guard on line 18 returns first.",
    },
]
RECHECKED = {
    "recheck:mean-divisor": {
        "result": "fixed",
        "file": "src/stats.py",
        "line": "14",
        "code": "len(values)",
        "citation": "`src/stats.py:14` divides by len(values).",
    },
    "recheck:spread-empty": {
        "result": "refuted",
        "file": "src/stats.py",
        "line": "20",
        "code": "max(values)",
        "citation": "`src/stats.py:18` returns 0\nfor an empty list.",
    },
}


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class RecheckTest(unittest.TestCase):
    def test_each_known_finding_gets_its_own_verifier_and_a_line_in_the_recheck_section(self):
        report, prompts = run(RECHECKED, recheck=KNOWN)
        self.assertEqual(sorted(prompts), ["finder:correctness-a", "finder:security", "recheck:mean-divisor", "recheck:spread-empty"])
        self.assertIn(
            "### Pre-existing\n\nNone.\n\n### Recheck\n\n"
            "- mean-divisor — fixed — `src/stats.py:14` — `src/stats.py:14` divides by len(values).\n"
            "- spread-empty — refuted — `src/stats.py:20` — `src/stats.py:18` returns 0 for an empty list.\n\n"
            "### Spec coverage",
            report,
        )
        self.assertEqual(status_lines(report), (NOT_BLOCKING, COMPLETE))

    def test_a_dispute_reaches_only_its_own_verifier(self):
        _, prompts = run(RECHECKED, recheck=KNOWN)
        self.assertIn("The guard on line 18 returns first.", prompts["recheck:spread-empty"])
        self.assertIn("spread() raises on an empty list.", prompts["recheck:spread-empty"])
        for label in ("recheck:mean-divisor", "finder:correctness-a", "finder:security"):
            self.assertNotIn("The guard on line 18", prompts[label], label)

    def test_review_without_known_findings_has_no_recheck_section(self):
        self.assertNotIn("Recheck", review())

    def test_json_report_carries_each_recheck_result_with_the_current_location_and_code(self):
        report = json.loads(review(RECHECKED, recheck=KNOWN, json=True))
        self.assertEqual(
            report["recheck"],
            [
                {
                    "id": "mean-divisor",
                    "result": "fixed",
                    "file": "src/stats.py",
                    "line": "14",
                    "code": "len(values)",
                    "citation": "`src/stats.py:14` divides by len(values).",
                },
                {
                    "id": "spread-empty",
                    "result": "refuted",
                    "file": "src/stats.py",
                    "line": "20",
                    "code": "max(values)",
                    "citation": "`src/stats.py:18` returns 0 for an empty list.",
                },
            ],
        )

    def test_a_recheck_without_a_result_cannot_tell_and_makes_the_review_incomplete(self):
        report = json.loads(review({**RECHECKED, "recheck:mean-divisor": None}, recheck=KNOWN, json=True))
        self.assertEqual(
            report["recheck"][0],
            {
                "id": "mean-divisor",
                "result": "cannot tell",
                "file": "src/stats.py",
                "line": "13",
                "code": "len(values) - 1",
                "citation": "the verifier returned no result",
            },
        )
        self.assertEqual(report["verification"], {"status": "INCOMPLETE", "reasons": ["recheck of `mean-divisor` returned no result"]})
        self.assertEqual(report["scopeGaps"], [])

    def test_recheck_alone_runs_no_finder_and_does_not_block(self):
        skipped = [{"id": "correctness-a", "reason": "no changes"}, {"id": "security", "reason": "no changes"}]
        report, prompts = run(RECHECKED, recheck=KNOWN, lenses=[], skipped=skipped, files=0)
        self.assertEqual(sorted(prompts), ["recheck:mean-divisor", "recheck:spread-empty"])
        self.assertEqual(status_lines(report), (NOT_BLOCKING, COMPLETE))
        self.assertIn("- mean-divisor — fixed — ", report)
        self.assertIn("Lenses run: none. Lenses skipped: correctness-a (no changes), security (no changes).", report)


if __name__ == "__main__":
    unittest.main()
