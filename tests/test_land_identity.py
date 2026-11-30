"""Verify that a finding keeps one id across daedalus-land rounds: matching, moved code, and severity drift."""
import json
import unittest

from land_fixtures import RoundCase, core_report, finding, numbered, recorded, rechecked

ADD = ["def add(a, b):", "    return a - b"]
TOTAL = "TOTAL = add(1, 2)"
IMPORT_RULE = "docs/STANDARDS.md — no work at import time"


def app(*lines):
    return numbered(20) + "".join(f"{line}\n" for line in lines)


def judged(**answers):
    """A recorded reply of the matcher judge: for each new finding, the known finding it repeats, or `new`."""
    return recorded({"matches": [{"new": new, "known": known} for new, known in answers.items()]}, cost=0.01)


class IdentityCase(RoundCase):
    """Round 1 posted F1 (H, correctness) on `return a - b`, line 22, and F2 (M, standards) on line 23.

    Every later round here follows a push that put a comment above them, so F1 is at line 23 and F2 at 24.
    """

    STILL_OPEN = [rechecked("F1", line="23"), rechecked("F2", line="24", code=TOTAL)]

    def setUp(self):
        super().setUp()
        self.push(**{"src/app.py": app(*ADD, TOTAL)})
        report = core_report(
            finding(line="22", severity="H"),
            finding(line="23", severity="M", code=TOTAL, lenses=["standards"], rule=IMPORT_RULE,
                    claim="add() runs at import time."),
        )
        self.round("r1", replay=[recorded(report)])
        self.head = self.push(**{"src/app.py": app("# Arithmetic.", *ADD, TOTAL)})

    def again(self, *findings, replay=(), args=("--full",), recheck=None):
        """Run round 2, in which the code review reports `findings` and both known findings are still open."""
        report = core_report(*findings, recheck=self.STILL_OPEN if recheck is None else recheck)
        return self.round("r2", *args, replay=[recorded(report), *replay], state="r1")

    def ids(self, result):
        return [f["id"] for f in result.state["findings"]]

    def finding(self, result, finding_id="F1"):
        return next(f for f in result.state["findings"] if f["id"] == finding_id)


class TierOneTest(IdentityCase):
    def test_a_finding_reported_again_keeps_its_id_and_takes_its_new_line(self):
        quotes = {
            "the same code": "return a - b",
            "other whitespace": "    return  a -  b",
            "a longer quote": "def add(a, b):\n    return a - b",
            "a shorter quote": "a - b",
        }
        for name, code in quotes.items():
            with self.subTest(quote=name):
                repeat = finding(line="23", severity="H", code=code, lenses=["correctness-b"],
                                 claim="Subtraction where the name promises a sum.")

                result = self.again(repeat)  # no judge reply is recorded: tier 1 needs no model

                self.assertEqual(self.ids(result), ["F1", "F2"])
                self.assertEqual(result.state["nextFindingNumber"], 3)
                self.assertIsNone(result.payload["block"])
                self.assertEqual(result.state["rounds"][-1]["posted"], [])
                found = self.finding(result)
                self.assertEqual((found["line"], found["lastSeen"], found["firstSeen"]), ("23", 2, 1))
                self.assertEqual(result.report["matching"], {"tier1": 1, "tier2": 0})

    def test_a_shared_rule_matches_across_lenses(self):
        repeat = finding(line="24", severity="M", code=TOTAL, lenses=["error-handling"],
                         rule="docs/STANDARDS.md — no work at import time; smell: side effect (smell baseline)")

        result = self.again(repeat)

        self.assertEqual(self.ids(result), ["F1", "F2"])

    def test_two_defects_on_one_line_stay_separate(self):
        other = finding(line="23", severity="M", code="return a - b", lenses=["security"], title="Overflow is unchecked")

        result = self.again(other, replay=[judged(N1="new")])

        self.assertEqual(self.ids(result), ["F1", "F2", "F3"])
        self.assertEqual(result.payload["block"]["body"], "Round 2: 1 new finding (F3 M)")
        self.assertEqual((self.finding(result, "F3")["line"], self.finding(result)["line"]), ("23", "23"))

    def test_the_same_code_in_another_file_is_a_new_finding(self):
        self.push(**{"src/other.py": "def sub(a, b):\n    return a - b\n"})
        other = finding(file="src/other.py", line="2", severity="H")

        result = self.again(other)  # no known finding in that file, so the judge is not asked

        self.assertEqual(self.ids(result), ["F1", "F2", "F3"])

    def test_a_fixed_finding_is_not_matched_again(self):
        fixed = [rechecked("F1", "fixed", line="23", citation="src/app.py:21 — the comment."), self.STILL_OPEN[1]]
        self.again(recheck=fixed, args=())
        self.push(**{"src/app.py": app("# Arithmetic.", ADD[0], "    return a - b  # again", TOTAL)})
        report = core_report(finding(line="23", severity="H"), recheck=[rechecked("F2", line="24", code=TOTAL)])

        result = self.round("r3", replay=[recorded(report), judged(N1="F1")], state="r2")

        self.assertEqual([(f["id"], f["state"]) for f in result.state["findings"]],
                         [("F1", "fixed"), ("F2", "open"), ("F3", "open")])


class TierTwoTest(IdentityCase):
    REWORDED = finding(line="22", severity="H", code="def add(a, b):", lenses=["types"],
                       claim="add() returns the difference of its arguments.")

    def test_the_judge_gives_a_reworded_finding_its_old_id(self):
        result = self.again(self.REWORDED, replay=[judged(N1="F1")])

        self.assertEqual(self.ids(result), ["F1", "F2"])
        self.assertIsNone(result.payload["block"])
        self.assertEqual(result.report["matching"], {"tier1": 0, "tier2": 1})
        review, judge = result.report["calls"]
        self.assertEqual((judge["step"], judge["model"], judge["costUsd"]), ("judge", "claude-haiku-5-5", 0.01))
        self.assertEqual(result.state["rounds"][-1]["cost"], 1.01)

    def test_one_judge_call_covers_every_unmatched_finding_of_the_round(self):
        other = finding(line="24", severity="L", code="add(1, 2)", lenses=["types"])

        result = self.again(self.REWORDED, other, replay=[judged(N1="F1", N2="F2")])

        self.assertEqual(self.ids(result), ["F1", "F2"])
        self.assertEqual([call["step"] for call in result.report["calls"]], ["review", "judge"])

    def test_matching_is_one_to_one(self):
        twin = finding(line="23", severity="H", code="return a - b", lenses=["correctness-a"])
        answers = {
            "a finding that is already matched": judged(N1="F1"),
            "a finding that does not exist": judged(N1="F9"),
            "no answer": judged(),
        }
        for name, answer in answers.items():
            with self.subTest(judge_names=name):
                result = self.again(twin, twin, replay=[answer])

                self.assertEqual(self.ids(result), ["F1", "F2", "F3"])
                self.assertEqual(result.report["matching"], {"tier1": 1, "tier2": 0})

    def test_two_new_findings_cannot_both_take_one_known_finding_from_the_judge(self):
        second = finding(line="22", severity="H", code="def add(a, b):", lenses=["security"])

        result = self.again(self.REWORDED, second, replay=[judged(N1="F1", N2="F1")])

        self.assertEqual(self.ids(result), ["F1", "F2", "F3"])

    def test_the_judge_cannot_match_across_files(self):
        self.push(**{"src/app.py": app("# Arithmetic.", *ADD, TOTAL), "docs/guide.md": "Call add(a, b).\n"})
        self.round("r1b", replay=[recorded(core_report(
            finding(file="docs/guide.md", line="1", severity="L", code="Call add(a, b).", lenses=["standards"]),
            recheck=self.STILL_OPEN))], state="r1")
        report = core_report(self.REWORDED, recheck=[*self.STILL_OPEN, rechecked("F3", file="docs/guide.md", line="1")])

        result = self.round("r2", "--full", replay=[recorded(report), judged(N1="F3")], state="r1b")

        self.assertEqual(self.ids(result), ["F1", "F2", "F3", "F4"])

    def test_a_judge_failure_makes_the_round_incomplete(self):
        failures = {
            "matcher judge failed: boom": recorded(cost=0.02, error="failed", detail="boom"),
            "matcher judge failed: the reply names no match": recorded({"answer": 42}, cost=0.02),
            "budget exceeded ($20.50 of $20.00)": recorded({"matches": []}, cost=19.5),
        }
        for reason, reply in failures.items():
            with self.subTest(reason=reason):
                result = self.again(self.REWORDED, replay=[reply])

                self.assertEqual(result.gate["reasons"], [reason])
                self.assertEqual(self.ids(result), ["F1", "F2"])
                self.assertIsNone(result.payload["block"])
                self.assertNotEqual(result.state["lastReviewedSha"], self.head)
                self.assertEqual(self.finding(result)["line"], "22")


class MovedCodeTest(IdentityCase):
    def test_a_line_shift_updates_the_line_without_a_report(self):
        result = self.again()

        self.assertEqual([(f["id"], f["line"]) for f in result.state["findings"]], [("F1", "23"), ("F2", "24")])

    def test_a_base_merge_that_shifts_lines_updates_the_line_in_a_skipped_round(self):
        self.again(args=())
        self.repo.git("switch", "-q", "main")
        self.repo.commit(**{"src/app.py": "on main\n" + numbered(20)})
        self.repo.git("switch", "-q", "pr")
        self.repo.git("merge", "-q", "--no-edit", "main")

        result = self.round("r3", replay=[], state="r2")

        self.assertEqual(result.state["rounds"][-1]["kind"], "skipped")
        self.assertEqual([(f["id"], f["line"]) for f in result.state["findings"]], [("F1", "24"), ("F2", "25")])

    def test_a_rename_updates_the_path_and_matches_under_the_new_path(self):
        self.repo.git("mv", "src/app.py", "src/calc.py")
        self.push()
        moved = [rechecked("F1", file="src/calc.py", line="23"), rechecked("F2", file="src/calc.py", line="24", code=TOTAL)]

        result = self.again(finding(file="src/calc.py", line="23", severity="H"), recheck=moved, args=())

        self.assertEqual([k["file"] for k in json.loads(result.text("recheck.json"))], ["src/calc.py", "src/calc.py"])
        self.assertEqual([(f["id"], f["file"]) for f in result.state["findings"]],
                         [("F1", "src/calc.py"), ("F2", "src/calc.py")])


class SeverityTest(IdentityCase):
    def test_a_report_inside_the_delta_updates_the_severity_and_shows_the_change(self):
        result = self.again(finding(line="23", severity="M"))

        self.assertEqual(self.finding(result)["severity"], "M")
        self.assertIn("F1 H→M", result.report["notes"])
        self.assertIn("- F1 H→M", result.text("state-comment.md"))
        self.assertEqual(result.gate["state"], "pass")

    def test_a_match_outside_the_delta_leaves_the_severity_with_a_note(self):
        result = self.again(finding(line="23", severity="L", section="pre-existing"))

        self.assertEqual(self.finding(result)["severity"], "H")
        self.assertIn("F1 reported as L outside the delta", result.report["notes"])
        self.assertEqual(result.state["rounds"][-1]["outside"], {"known": 1, "held": 0, "new": 0})
        self.assertEqual(result.gate["state"], "blocked")


class ClosedFindingTest(IdentityCase):
    def test_a_ruled_or_withdrawn_finding_that_reappears_gets_its_old_id_back_and_is_not_posted(self):
        state_file = self.out("r1") / "state.json"
        state = json.loads(state_file.read_text(encoding="utf-8"))
        state["findings"][0]["state"], state["findings"][1]["state"] = "accept", "withdrawn"
        state_file.write_text(json.dumps(state), encoding="utf-8")

        result = self.again(finding(line="23", severity="H"), finding(line="24", severity="M", code=TOTAL, lenses=["standards"]),
                            recheck=[])

        self.assertEqual([(f["id"], f["state"]) for f in result.state["findings"]], [("F1", "accept"), ("F2", "withdrawn")])
        self.assertIsNone(result.payload["block"])
        self.assertEqual(result.gate["state"], "pass")
        self.assertIn("F1 reported again: known, ruled (accept)", result.report["notes"])
        self.assertIn("F2 reported again: known, withdrawn", result.report["notes"])

    def test_a_finding_the_recheck_calls_fixed_stays_open_when_the_round_reports_it_again(self):
        fixed = [rechecked("F1", "fixed", line="23", citation="src/app.py:21 — the comment."), self.STILL_OPEN[1]]

        result = self.again(finding(line="23", severity="H"), recheck=fixed)

        self.assertEqual(self.finding(result)["state"], "open")
        self.assertIn("F1: fixed claimed, but this round reported it again, kept open", result.report["notes"])


if __name__ == "__main__":
    unittest.main()
