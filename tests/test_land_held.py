"""Verify held findings in daedalus-land: findings outside a round that are remembered, matched, promoted, and dropped."""
import hashlib
import json
import unittest

from land_fixtures import RoundCase, core_report, finding, numbered, recorded, round_in_process

OUTSIDE = dict(line="3", severity="M", section="pre-existing", code="line 3", claim="Line 3 is wrong.")


class HeldCase(RoundCase):
    """The PR added line 21 to src/app.py. Round 1 reported one finding on line 3, which the PR did not touch."""

    def setUp(self):
        super().setUp()
        self.push(**{"src/app.py": numbered(21)})

    def first(self, **fields):
        return self.round("r1", replay=[recorded(core_report(finding(**{**OUTSIDE, **fields})))])

    def second(self, *findings, args=(), replay=()):
        return self.round("r2", *args, replay=[recorded(core_report(*findings)), *replay], state="r1")


class HeldFindingTest(HeldCase):
    def test_an_unmatched_finding_outside_the_round_is_held_without_an_id(self):
        result = self.first(claim="Line 3   is wrong. " + "x" * 600, lenses=["correctness-a", "security"],
                            code="line   3\n" + "y" * 400)

        held, = result.state["held"]
        self.assertEqual({key: held[key] for key in ("key", "file", "line", "lens", "rule", "severity", "firstRound")},
                         {"key": "h1.1", "file": "src/app.py", "line": "3", "lens": "correctness-a, security",
                          "rule": None, "severity": "M", "firstRound": 1})
        self.assertEqual(sorted(held), ["claim", "code", "file", "firstRound", "key", "lens", "line", "rule", "severity"])
        self.assertTrue(held["claim"].startswith("Line 3 is wrong. xxx") and held["claim"].endswith("…"), held["claim"])
        self.assertTrue(held["code"].startswith("line 3 yyy"), held["code"])
        self.assertEqual((len(held["claim"]), len(held["code"])), (500, 300))
        self.assertEqual(result.state["findings"], [])
        self.assertIsNone(result.payload["block"])
        self.assertEqual(result.state["rounds"][-1]["outside"], {"known": 0, "held": 0, "new": 1})

    def test_a_held_finding_that_repeats_counts_as_known_and_takes_the_latest_severity(self):
        self.first()
        self.push(**{"src/app.py": "top\n" + numbered(22)})

        result = self.second(finding(**{**OUTSIDE, "line": "4", "severity": "H", "lenses": ["correctness-b"]}))

        held, = result.state["held"]
        self.assertEqual((held["key"], held["line"], held["severity"], held["firstRound"]), ("h1.1", "4", "H", 1))
        self.assertEqual(result.state["rounds"][-1]["outside"], {"known": 1, "held": 1, "new": 0})
        self.assertIn("1 outside this round: 1 known (1 held), 0 new, not posted.", result.text("state-comment.md"))
        self.assertEqual(result.gate["state"], "pass")

    def test_the_judge_can_match_a_held_finding(self):
        self.first()
        self.push(**{"src/app.py": numbered(22)})
        reworded = finding(line="2-3", severity="M", section="pre-existing", code="line 2", lenses=["types"])
        same = recorded({"matches": [{"new": "N1", "known": "h1.1"}]}, cost=0.01)

        result = self.second(reworded, replay=[same])

        self.assertEqual([h["key"] for h in result.state["held"]], ["h1.1"])
        self.assertEqual(result.state["rounds"][-1]["outside"], {"known": 1, "held": 1, "new": 0})

    def test_a_full_round_is_suggested_only_for_a_new_c_or_h_outside_the_round(self):
        suggestion = "new H finding outside this round at src/app.py:3: consider a full round"

        first = self.first(severity="H")

        self.assertEqual(first.report["notes"], [suggestion])
        self.assertIn(f"- {suggestion}", first.text("state-comment.md"))
        self.assertEqual(first.gate["state"], "pass")  # it never blocks

        self.push(**{"src/app.py": numbered(22)})
        second = self.second(finding(**{**OUTSIDE, "severity": "H"}), finding(**{**OUTSIDE, "line": "5", "code": "line 5"}),
                             replay=[recorded({"matches": []}, cost=0)])

        self.assertEqual(second.report["notes"], [])  # a known held H, and a new M
        self.assertEqual(second.state["rounds"][-1]["outside"], {"known": 1, "held": 1, "new": 1})

    def test_a_held_finding_is_posted_with_a_new_id_when_a_delta_reaches_it(self):
        self.first()
        self.push(**{"src/app.py": numbered(21).replace("line 3\n", "line 3 again\n")})

        result = self.second(finding(line="3", severity="M", code="line 3 again"))

        self.assertEqual(result.state["held"], [])
        self.assertEqual([(f["id"], f["state"], f["firstSeen"]) for f in result.state["findings"]], [("F1", "open", 2)])
        self.assertEqual(result.payload["block"]["body"], "Round 2: 1 new finding (F1 M)")
        self.assertIn("F1: first seen outside the delta in round 1", result.report["notes"])
        self.assertEqual(result.state["rounds"][-1]["outside"], {"known": 0, "held": 0, "new": 0})

    def test_a_round_that_posts_a_held_finding_and_holds_two_more_gives_each_its_own_key(self):
        self.first()
        self.push(**{"src/app.py": numbered(21).replace("line 3\n", "line 3 again\n")})
        other = dict(severity="M", section="pre-existing", lenses=["security"])

        result = self.second(finding(line="5", code="line 5", **other), finding(line="3", severity="M", code="line 3 again"),
                             finding(line="7", code="line 7", **other))

        self.assertEqual([f["id"] for f in result.state["findings"]], ["F1"])
        keys = [held["key"] for held in result.state["held"]]
        self.assertEqual((len(keys), len(set(keys))), (2, 2), keys)

    def test_a_held_finding_on_the_targets_code_stays_held_in_a_full_round(self):
        self.first()

        result = self.second(finding(**OUTSIDE), args=("--full",))

        self.assertEqual([h["key"] for h in result.state["held"]], ["h1.1"])
        self.assertEqual(result.state["findings"], [])

    def test_a_held_finding_whose_file_is_gone_is_dropped(self):
        self.first(file="docs/old.md", line="1", code="old")
        (self.repo.root / "docs/old.md").unlink()
        self.push()

        result = self.second()

        self.assertEqual(result.state["held"], [])

    def test_an_incomplete_round_holds_nothing(self):
        report = core_report(finding(**OUTSIDE), verification={"status": "INCOMPLETE", "reasons": ["no result"]})

        result = self.round("r1", replay=[recorded(report)])

        self.assertEqual(result.state["held"], [])


class StateBudgetTest(HeldCase):
    """The state holds F1 and three held findings: `old` from round 1, `mid` from round 2, and `new` from round 3."""

    def setUp(self):
        super().setUp()
        first = self.round("r1", replay=[recorded(core_report(finding(line="21", severity="H", code="line 21")))])
        self.state = first.state
        for position, (name, seen) in enumerate({"new": 3, "old": 1, "mid": 2}.items()):
            noise = "".join(hashlib.sha256(f"{name}{i}".encode()).hexdigest() for i in range(8))  # does not compress
            self.state["held"].append({
                "key": name, "file": "src/app.py", "line": str(position + 2), "lens": "security", "rule": None,
                "code": f"line {position + 2}", "claim": noise, "severity": "M", "firstRound": seen,
            })
        self.push(**{"docs/notes.md": "A note.\n"})

    def later(self, limit=None):
        return round_in_process(self.repo, self.out("r2"), self.state, [recorded(core_report())], stateLimit=limit)

    def held(self, result):
        return [item["key"] for item in result["state"]["held"]]

    def test_a_state_within_the_budget_keeps_every_held_finding(self):
        result = self.later()

        self.assertEqual(self.held(result), ["new", "old", "mid"])
        self.assertEqual(result["report"]["notes"], [])

    def test_held_findings_are_dropped_oldest_first_until_the_state_comment_fits(self):
        size = len(self.later()["comment"])
        for limit, kept, note in ((size - 1, ["new", "mid"], "1 held finding dropped for state size"),
                                  (size - 700, ["new"], "2 held findings dropped for state size")):
            with self.subTest(limit=limit):
                result = self.later(limit)

                self.assertEqual(self.held(result), kept)
                self.assertEqual(result["report"]["notes"], [note])
                self.assertIn(f"- {note}", result["comment"])
                self.assertLessEqual(len(result["comment"]), limit)
                self.assertTrue(result["report"]["complete"])
                self.assertEqual(result["gate"]["blocking"], ["F1"])  # a dropped held finding never changes the gate

    def test_the_oldest_rounds_leave_the_history_after_the_held_findings_and_before_the_round_is_incomplete(self):
        self.state["rounds"] = [{**self.state["rounds"][0], "n": n} for n in range(1, 41)]
        self.state["rulings"] = [{"findingId": "F1", "kind": "reopen", "reason": "", "user": "bob", "commentId": "c1",
                                  "time": None, "round": 1}]
        limit = len(self.later()["comment"]) - 2000  # more than the three held findings take

        result = self.later(limit)

        self.assertEqual(self.held(result), [])
        self.assertTrue(result["report"]["complete"])
        self.assertLessEqual(len(result["comment"]), limit)
        kept = [record["n"] for record in result["state"]["rounds"]]
        self.assertEqual((kept[-1], kept), (41, list(range(kept[0], 42))))  # the numbering goes on from the newest
        self.assertTrue(1 < kept[0] < 41, kept)
        self.assertIn(f"- Rounds 1 to {kept[0] - 1} are no longer kept.", result["comment"])
        self.assertEqual(result["state"]["rulings"], self.state["rulings"])  # rulings are never dropped

    def test_a_state_over_budget_with_no_held_finding_left_makes_the_round_incomplete(self):
        result = self.later(300)

        self.assertEqual(self.held(result), [])
        self.assertEqual([f["id"] for f in result["state"]["findings"]], ["F1"])  # posted findings are never dropped
        reason, = result["gate"]["reasons"]
        self.assertRegex(reason, r"^state over budget \(\d+ of 300 characters\)$")
        self.assertFalse(result["report"]["complete"])
        self.assertEqual(result["state"]["lastReviewedSha"], self.state["lastReviewedSha"])


if __name__ == "__main__":
    unittest.main()
