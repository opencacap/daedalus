"""Verify the recheck of open findings in a daedalus-land round: which findings go to it, and what each result does."""
import json
import unittest

from land_fixtures import RoundCase, core_report, finding, numbered, recorded, rechecked, round_in_process

ADD = ["def add(a, b):", "    return a - b"]
TOTAL = "TOTAL = add(1, 2)"


def app(*lines):
    return numbered(20) + "".join(f"{line}\n" for line in lines)


class RecheckCase(RoundCase):
    """Round 1 posted F1 (H) on `return a - b`, line 22 of src/app.py, and F2 (M) on line 1 of docs/guide.md."""

    def setUp(self):
        super().setUp()
        self.push(**{"src/app.py": app(*ADD, TOTAL), "docs/guide.md": "Call add(a, b).\n"})
        report = core_report(
            finding(line="22", severity="H"),
            finding(file="docs/guide.md", line="1", severity="M", code="Call add(a, b).", lenses=["standards"]),
        )
        self.round("r1", replay=[recorded(report)])

    def later(self, *args, replay, name="r2", state="r1"):
        return self.round(name, *args, replay=replay, state=state)

    def finding(self, result, finding_id="F1"):
        return next(f for f in result.state["findings"] if f["id"] == finding_id)


class RecheckTriggerTest(RecheckCase):
    def test_an_open_finding_whose_file_is_in_the_delta_is_rechecked_and_keeps_its_id(self):
        self.push(**{"src/app.py": app("# Adds two numbers.", *ADD, TOTAL)})
        report = core_report(recheck=[rechecked("F1", "open", line="23")])

        result = self.later(replay=[recorded(report)])

        known = json.loads(result.text("recheck.json"))
        self.assertEqual([(k["id"], k["file"], k["code"]) for k in known], [("F1", "src/app.py", "return a - b")])
        self.assertIn(f"--recheck {result.out / 'recheck.json'}", result.report["calls"][0]["prompt"])
        found = self.finding(result)
        self.assertEqual((found["state"], found["line"]), ("open", "23"))
        self.assertEqual(result.gate["blocking"], ["F1"])
        self.assertIsNone(result.payload["block"])

    def test_a_round_with_no_open_finding_in_the_delta_passes_no_recheck(self):
        self.push(**{"src/other.py": "x = 1\n"})

        result = self.later(replay=[recorded(core_report())])

        self.assertNotIn("--recheck", result.report["calls"][0]["prompt"])
        self.assertFalse((result.out / "recheck.json").exists())

    def test_a_report_without_a_result_for_a_rechecked_finding_makes_the_round_incomplete(self):
        self.push(**{"src/app.py": app("# Adds two numbers.", *ADD, TOTAL)})

        result = self.later(replay=[recorded(core_report())])

        self.assertEqual(result.gate["reasons"], ["review failed: the report has no recheck result for F1"])
        self.assertEqual(self.finding(result)["line"], "22")

    def test_a_full_round_on_request_rechecks_too(self):
        report = core_report(recheck=[rechecked("F1", "cannot tell")])

        result = self.later("--full", replay=[recorded(report)])

        self.assertNotIn("--recheck", result.report["calls"][0]["prompt"])  # nothing changed, so nothing is due

        self.push(**{"src/app.py": app("# Adds two numbers.", *ADD, TOTAL)})
        result = self.later("--full", replay=[recorded(report)])

        self.assertIn("--recheck", result.report["calls"][0]["prompt"])
        self.assertNotIn("--diff", result.report["calls"][0]["prompt"])


class RecheckResultTest(RecheckCase):
    def test_a_fix_outside_the_anchor_closes_the_finding_as_fixed(self):
        head = self.push(**{"src/app.py": app(ADD[0], "    a, b = b, -a", ADD[1], TOTAL)})
        fixed = rechecked("F1", "fixed", line="23", citation="src/app.py:22 — the operands are swapped before the subtraction.")

        result = self.later(replay=[recorded(core_report(recheck=[fixed]))])

        self.assertEqual(self.finding(result)["state"], "fixed")
        self.assertEqual(result.gate["summary"], "pass: 0 blocking, 1 non-blocking open (F2 M)")
        self.assertIn(f"F1: fixed at {head[:7]}", result.report["notes"])
        self.assertIn(f"- F1: fixed at {head[:7]}", result.text("state-comment.md"))

    def test_fixed_on_an_unchanged_anchor_counts_only_with_a_citation_in_or_next_to_a_delta_hunk(self):
        self.push(**{"src/app.py": "# Arithmetic.\n" + app(*ADD, TOTAL)})  # the delta is line 1, and F1 is at line 23
        citations = {
            "src/app.py:23 — the operands are in order.": "open",
            "docs/guide.md:1 — the guide says so.": "open",
            "nothing to cite": "open",
            "src/app.py:5 — far from the change.": "open",
            "src/app.py:4 — next to the new line.": "fixed",
            "`src/app.py:1-2` — the new line.": "fixed",
        }
        for citation, state in citations.items():
            with self.subTest(citation=citation):
                report = core_report(recheck=[rechecked("F1", "fixed", line="23", citation=citation)])

                result = self.later(replay=[recorded(report)])

                self.assertEqual(self.finding(result)["state"], state)
                self.assertEqual("F1: fixed claimed, no change in delta" in result.report["notes"], state == "open")
                self.assertEqual(result.gate["state"], "blocked" if state == "open" else "pass")

    def test_fixed_on_an_anchor_the_push_edited_needs_no_citation_at_the_delta(self):
        self.push(**{"src/app.py": app(ADD[0], "    return a + b", TOTAL)})
        report = core_report(recheck=[rechecked("F1", "fixed", code="return a + b", citation="README.md:1 — unrelated.")])

        result = self.later(replay=[recorded(report)])

        self.assertEqual(self.finding(result)["state"], "fixed")

    def test_refuted_without_a_dispute_stays_open(self):
        self.push(**{"src/app.py": app("# Adds two numbers.", *ADD, TOTAL)})

        result = self.later(replay=[recorded(core_report(recheck=[rechecked("F1", "refuted", line="23")]))])

        self.assertEqual(self.finding(result)["state"], "open")
        self.assertEqual(result.gate["state"], "blocked")
        self.assertIn("F1: recheck refuted without a dispute, kept open", result.report["notes"])

    def test_cannot_tell_keeps_the_finding_blocking(self):
        self.push(**{"src/app.py": app("# Adds two numbers.", *ADD, TOTAL)})

        result = self.later(replay=[recorded(core_report(recheck=[rechecked("F1", "cannot tell", line="23")]))])

        self.assertEqual(self.finding(result)["state"], "cannot tell")
        self.assertEqual(result.gate["blocking"], ["F1"])
        self.assertIn("F1: recheck cannot tell", result.report["notes"])

    def test_a_recheck_in_an_incomplete_round_changes_no_finding(self):
        self.push(**{"src/app.py": app(ADD[0], "    a, b = b, -a", ADD[1], TOTAL)})
        report = core_report(recheck=[rechecked("F1", "fixed", line="23", citation="src/app.py:22 — swapped.")],
                             verification={"status": "INCOMPLETE", "reasons": ["security returned no result"]})

        result = self.later(replay=[recorded(report)])

        self.assertEqual((self.finding(result)["state"], self.finding(result)["line"]), ("open", "22"))
        self.assertEqual(result.gate["state"], "blocked")


class RemovalTest(RecheckCase):
    def test_a_push_that_only_removes_lines_rechecks_the_file_with_no_finder(self):
        self.push(**{"src/app.py": app(*ADD)})
        fixed = rechecked("F1", "fixed", citation="src/app.py:22 — nothing calls add() at import any more.")

        result = self.later(replay=[recorded(core_report(recheck=[fixed]))])

        prompt = result.report["calls"][0]["prompt"]
        self.assertIn(f"--diff {result.out / 'delta.patch'} --recheck {result.out / 'recheck.json'}", prompt)
        self.assertEqual(result.text("delta.patch"), "")
        self.assertEqual(result.report["delta"], {"files": ["src/app.py"], "lines": 0, "patch": "delta.patch"})
        # Where the removed line was is not known, so a citation anywhere in the file counts.
        self.assertEqual(self.finding(result)["state"], "fixed")

    def test_a_finding_whose_code_the_push_removed_closes_as_code_removed_with_no_recheck(self):
        self.push(**{"src/app.py": app(ADD[0], TOTAL)})

        result = self.later(replay=[])

        self.assertEqual(self.finding(result)["state"], "code removed")
        self.assertEqual(result.report["calls"], [])
        self.assertEqual(result.gate["state"], "pass")
        self.assertIn("F1: code removed", result.report["notes"])
        self.assertTrue(result.state["rounds"][-1]["complete"])

    def test_a_finding_in_a_deleted_file_closes_as_code_removed(self):
        (self.repo.root / "docs/guide.md").unlink()
        self.push()

        result = self.later(replay=[recorded(core_report())])

        self.assertEqual(self.finding(result, "F2")["state"], "code removed")
        self.assertEqual(self.finding(result, "F1")["state"], "open")

    def test_a_citation_counts_anywhere_in_a_file_that_lost_a_line_although_the_push_also_added_one(self):
        self.push(**{"src/app.py": "# Arithmetic.\n" + app(*ADD)})  # the new line is line 1; line 24 is gone
        fixed = rechecked("F1", "fixed", line="23", citation="src/app.py:23 — nothing calls add() at import any more.")

        result = self.later(replay=[recorded(core_report(recheck=[fixed]))])

        self.assertEqual(self.finding(result)["state"], "fixed")

    def test_a_finding_whose_file_is_gone_closes_as_code_removed_with_no_baseline(self):
        state_file = self.out("r1") / "state.json"
        state = json.loads(state_file.read_text(encoding="utf-8"))
        state["lastReviewedSha"] = "0123456789abcdef0123456789abcdef01234567"  # a force-push lost the old head
        state_file.write_text(json.dumps(state), encoding="utf-8")
        (self.repo.root / "docs/guide.md").unlink()
        self.push()

        result = self.later(replay=[recorded(core_report(recheck=[rechecked("F1")]))])

        self.assertEqual(result.state["rounds"][-1]["kind"], "full")
        self.assertEqual((self.finding(result, "F1")["state"], self.finding(result, "F2")["state"]), ("open", "code removed"))

    def test_a_renamed_file_keeps_its_findings_under_the_new_path_with_no_baseline(self):
        state_file = self.out("r1") / "state.json"
        state = json.loads(state_file.read_text(encoding="utf-8"))
        state["lastReviewedSha"] = "0123456789abcdef0123456789abcdef01234567"  # a force-push lost the old head
        state_file.write_text(json.dumps(state), encoding="utf-8")
        self.repo.git("mv", "src/app.py", "src/calc.py")
        self.push()
        still = [rechecked("F1", file="src/calc.py"), rechecked("F2", file="docs/guide.md", line="1", code="Call add(a, b).")]

        result = self.later(replay=[recorded(core_report(recheck=still))])

        self.assertEqual(result.state["rounds"][-1]["kind"], "full")
        found = self.finding(result)
        self.assertEqual((found["state"], found["file"], found["line"]), ("open", "src/calc.py", "22"))

    def test_a_snippet_that_lost_one_of_its_lines_is_rechecked_and_not_closed_as_removed(self):
        state_file = self.out("r1") / "state.json"
        state = json.loads(state_file.read_text(encoding="utf-8"))
        state["findings"][0].update(line="21-22", code="def add(a, b):\n    return a - b")
        state_file.write_text(json.dumps(state), encoding="utf-8")
        self.push(**{"src/app.py": app(ADD[0], TOTAL)})  # the push deleted line 22 and added nothing
        still = rechecked("F1", "open", line="21", code="def add(a, b):")

        result = self.later(replay=[recorded(core_report(recheck=[still]))])

        self.assertEqual([k["id"] for k in json.loads(result.text("recheck.json"))], ["F1"])
        found = self.finding(result)
        self.assertEqual((found["state"], found["line"]), ("open", "21"))
        self.assertEqual(result.gate["state"], "blocked")

    def test_a_ruled_finding_whose_code_is_gone_closes_as_code_removed_and_its_ruling_ends(self):
        state_file = self.out("r1") / "state.json"
        state = json.loads(state_file.read_text(encoding="utf-8"))
        state["findings"][0]["state"] = "accept"
        state["rulings"] = [{"findingId": "F1", "kind": "accept", "reason": "the caller checks it", "user": "alice",
                             "commentId": "c1", "time": None, "round": 1}]
        state_file.write_text(json.dumps(state), encoding="utf-8")
        self.push(**{"src/app.py": app(ADD[0], TOTAL)})

        result = self.later(replay=[])

        self.assertEqual(self.finding(result)["state"], "code removed")
        self.assertIn("F1: code removed, its accept ruling ends", result.report["notes"])
        self.assertNotIn("accepted by", result.gate["summary"])
        self.assertEqual(len(result.state["rulings"]), 1)  # the record of the ruling stays

    def test_code_that_was_replaced_is_rechecked_and_not_closed_as_removed(self):
        self.push(**{"src/app.py": app(ADD[0], "    return b - a", TOTAL)})
        still = rechecked("F1", "open", code="return b - a")

        result = self.later(replay=[recorded(core_report(recheck=[still]))])

        found = self.finding(result)
        self.assertEqual((found["state"], found["code"], found["line"]), ("open", "return b - a", "22"))

    def test_a_finding_never_closes_because_a_round_did_not_report_it(self):
        self.push(**{"src/other.py": "x = 1\n"})

        result = self.later("--full", replay=[recorded(core_report())])

        self.assertEqual([f["state"] for f in result.state["findings"]], ["open", "open"])


class DisputeTest(RecheckCase):
    """A dispute is a reply that argues against a finding. The reply classifier supplies it from a reply (`test_land_rulings.py`); here the round gets it."""

    REPLY = "add() is only called with b = 0, so the sign does not matter."

    def setUp(self):
        super().setUp()
        self.state = json.loads((self.out("r1") / "state.json").read_text(encoding="utf-8"))

    def disputed(self, *results, **disputes):
        report = core_report(recheck=list(results))
        return round_in_process(self.repo, self.out("r2"), self.state, [recorded(report)], disputes=disputes)

    def state_of(self, result, finding_id):
        return next(f["state"] for f in result["state"]["findings"] if f["id"] == finding_id)

    def test_a_dispute_sends_its_finding_to_the_recheck_although_nothing_changed(self):
        result = self.disputed(rechecked("F1", "open"), F1=self.REPLY)

        known = json.loads((self.out("r2") / "recheck.json").read_text(encoding="utf-8"))
        self.assertEqual([(k["id"], k.get("dispute")) for k in known], [("F1", self.REPLY)])
        self.assertEqual((result["report"]["kind"], result["report"]["reason"]), ("delta", "a new dispute"))
        prompt = result["report"]["calls"][0]["prompt"]
        self.assertIn("--diff", prompt)  # an empty patch: only the recheck runs
        self.assertEqual((self.out("r2") / "delta.patch").read_text(encoding="utf-8"), "")
        self.assertEqual(self.state_of(result, "F1"), "open")

    def test_refuted_after_a_dispute_withdraws_an_m_finding_and_proposes_it_for_an_h_finding(self):
        guide = dict(file="docs/guide.md", line="1", code="Call add(a, b).")

        result = self.disputed(rechecked("F1", "refuted"), rechecked("F2", "refuted", **guide), F1=self.REPLY, F2="No.")

        self.assertEqual((self.state_of(result, "F1"), self.state_of(result, "F2")), ("withdrawal proposed", "withdrawn"))
        self.assertEqual(result["gate"]["blocking"], ["F1"])  # a person confirms the dismissal of a C or H finding
        self.assertEqual(result["report"]["notes"], ["F1: refuted after a dispute, withdrawal proposed",
                                                     "F2: refuted after a dispute, withdrawn"])
        self.assertEqual(result["report"]["recheck"], [
            {"id": "F1", "result": "refuted", "from": "open", "to": "withdrawal proposed"},
            {"id": "F2", "result": "refuted", "from": "open", "to": "withdrawn"},
        ])

    def test_with_a_dispute_a_fix_may_be_cited_anywhere(self):
        fixed = rechecked("F1", "fixed", citation="src/app.py:2 — the caller passes b = 0 since round 1.")

        result = self.disputed(fixed, F1=self.REPLY)

        self.assertEqual(self.state_of(result, "F1"), "fixed")

    def test_a_dispute_on_a_finding_that_is_not_open_starts_no_round(self):
        self.state["findings"][0]["state"] = "accept"

        result = self.disputed(F1=self.REPLY, F9="No such finding.")

        self.assertEqual((result["report"]["kind"], result["report"]["calls"]), ("skipped", []))


if __name__ == "__main__":
    unittest.main()
