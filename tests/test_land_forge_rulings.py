"""Verify rulings and disputes against a forge: the replies a round reads from a PR, and the replies it posts.

Like `test_land_forge.py`, the suite runs once per fake forge server in `land_forge_fakes.FAKES`. A round is
the driver CLI in dry run on the PR URL, then `publish.publish` on the directory it wrote.
"""
import json
import unittest

from land_fixtures import core_report, finding, numbered, recorded, rechecked
from land_forge_fakes import FAKES
from test_land_forge import ADDED, ForgeCase, PhaseSuite
from test_land_rulings import classified

from daedalus_land import publish

WHY = "the only caller passes b = 0"


class RulingsSuite:
    """Round 1 posted F1 (H) on line 22 of src/app.py. bob has write access, and carol can only read."""

    def setUp(self):
        super().setUp()
        self.head = self.push(**{"src/app.py": numbered(20) + ADDED})
        self.round("r1", replay=[recorded(core_report(finding(line="22")))])
        self.before = len(self.fake.writes)

    def writes(self):
        return self.fake.writes[self.before:]

    def first_line(self):
        return self.fake.finding_body("F1").split("\n")[0]

    def accept(self):
        self.fake.reply_as("bob", "F1", f"Accepted: {WHY}.")
        return self.round("r2", replay=[classified(("accept", WHY))])

    # The two CI jobs, as `PhaseSuite` runs them.
    phase, review_phase, publish_phase = PhaseSuite.phase, PhaseSuite.review_phase, PhaseSuite.publish_phase

    def test_in_ci_the_review_phase_classifies_and_posts_nothing_and_the_publish_phase_posts_the_echo(self):
        self.fake.reply_as("bob", "F1", f"Accepted: {WHY}.")

        second = self.review_phase("r2", replay=[classified(("accept", WHY))])

        self.assertEqual(self.writes(), [])
        self.assertEqual([call["step"] for call in second.report["calls"]], ["classify"])
        self.assertEqual(second.payload["replies"], [
            {"findingId": "F1", "body": f"Recorded: F1 accept — {WHY}. If that's wrong, say so here."}])

        # No replay runner, and no `claude` to call: the publish phase runs no model.
        done = self.publish_phase("r2", env={"DAEDALUS_LAND_CLAUDE": str(self.tmp / "no-claude")})

        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.writes(), ["edit", "reply", "state", "status"])
        self.assertEqual(self.fake.replies_in("F1")[-1], (
            self.fake.bot, f"Recorded: F1 accept — {WHY}. If that's wrong, say so here."))
        self.assertEqual(self.fake.statuses[-1][1], "passing")

        third = self.review_phase("r3")  # the reader's token reads the bot's echo, and it is nobody's ruling

        self.assertEqual((third.report["calls"], third.payload["replies"]), ([], []))
        self.assertNotIn("replies not read", third.text("state-comment.md"))

    def test_each_reply_carries_the_cursor_after_it(self):
        adapter = self.adapter()
        _, cursor = adapter.replies(None)
        self.fake.reply_as("bob", "F1", "one")
        self.fake.post_as("alice", "two")
        self.fake.reply_as("bob", "F1", "three")

        replies, after = adapter.replies(cursor)

        self.assertEqual([r["body"] for r in adapter.replies(replies[0]["cursor"])[0]], ["two", "three"])
        self.assertEqual(replies[-1]["cursor"], after)

    def test_the_resolved_threads_are_read_without_a_write(self):
        self.push(**{"src/app.py": numbered(20) + ADDED + "print(add(1, 2))\nprint(add(3, 4))\n"})
        report = core_report(finding(line="23", code="print(add(1, 2))"), finding(line="24", code="print(add(3, 4))"),
                             recheck=[rechecked("F1")])
        self.round("r2", replay=[recorded(report), recorded({"matches": []}, cost=0.01)])
        self.fake.resolve("F1")
        self.fake.resolve("F3")
        self.before = len(self.fake.writes)

        resolved = self.adapter().resolved()

        threads = {f["id"]: f["threadId"] for f in self.fake.state["findings"]}
        self.assertEqual(resolved, [threads["F1"], threads["F3"]])
        self.assertEqual(self.writes(), [])

    def test_an_accept_in_a_thread_is_echoed_there_and_the_status_check_passes(self):
        self.accept()

        self.assertEqual(self.writes(), ["edit", "reply", "state", "status"])
        self.assertEqual(self.fake.replies_in("F1")[-1], (
            self.fake.bot, f"Recorded: F1 accept — {WHY}. If that's wrong, say so here."))
        self.assertEqual(self.first_line(), f"**F1 (H)** — accept at {self.head[:7]}")
        self.assertEqual(self.fake.statuses[-1], (
            self.head, "passing", f"pass: 0 blocking, 0 non-blocking open; F1 (H) accepted by bob: {WHY}"))
        self.assertEqual([(r["findingId"], r["kind"], r["user"]) for r in self.fake.state["rulings"]], [("F1", "accept", "bob")])

    def test_the_bots_own_echo_is_not_read_as_a_reply(self):
        self.accept()
        self.before = len(self.fake.writes)

        third = self.round("r3")  # no recorded answer: a classifier call would stop the round

        self.assertEqual((third.report["calls"], third.payload["replies"]), ([], []))
        self.assertNotIn("replies not read", self.fake.state_body)
        self.assertEqual(self.writes(), ["state", "status"])

    def test_a_ruling_is_a_snapshot_that_an_edit_or_a_deletion_of_the_reply_does_not_change(self):
        said = self.fake.reply_as("bob", "F1", f"Accepted: {WHY}.")
        self.round("r2", replay=[classified(("accept", WHY))])
        self.fake.edit(said, "I take that back, reopen it.")

        self.round("r3")

        self.fake.delete(said)
        self.round("r4")
        self.assertEqual([(r["kind"], r["reason"]) for r in self.fake.state["rulings"]], [("accept", WHY)])
        self.assertEqual((self.fake.state["findings"][0]["state"], self.fake.statuses[-1][1]), ("accept", "passing"))

    def test_a_reopen_puts_the_finding_back_and_its_first_line_says_so(self):
        self.accept()
        self.fake.reply_as("bob", "F1", "Reopen: b comes from user input after all.")

        self.round("r3", replay=[classified(("reopen", "b comes from user input"))])

        self.assertEqual(self.first_line(), f"**F1 (H)** — reopened at {self.head[:7]}")
        self.assertEqual((self.fake.state["findings"][0]["state"], self.fake.statuses[-1][1]), ("open", "failing"))

    def test_a_dispute_with_no_new_head_is_rechecked_and_answered_in_the_thread(self):
        self.fake.reply_as("bob", "F1", "This is wrong: add() is only called with b = 0.")
        refuted = rechecked("F1", "refuted", citation="src/app.py:22 — no caller passes another b.")

        second = self.round("r2", replay=[classified(("dispute", "")), recorded(core_report(recheck=[refuted]))])

        self.assertEqual((second.report["kind"], second.report["reason"]), ("delta", "a new dispute"))
        self.assertEqual(self.writes(), ["reply", "state", "note", "status"])
        self.assertIn("| [F1]", self.fake.state_body)
        self.assertEqual(self.fake.replies_in("F1")[-1], (self.fake.bot, (
            "Rechecked F1 after the reply by bob: withdrawal proposed. It stays open until someone with write access "
            "dismisses it here, with a reason. src/app.py:22 — no caller passes another b.")))
        self.assertEqual((self.fake.state["findings"][0]["state"], self.fake.statuses[-1][1]), ("withdrawal proposed", "failing"))

        self.fake.reply_as("alice", "F1", "Agreed, dismiss it: add() is a test helper.")
        self.round("r3", replay=[classified(("dismiss", "add() is a test helper"))])

        self.assertEqual(self.first_line(), f"**F1 (H)** — dismiss at {self.head[:7]}")
        self.assertEqual(self.fake.statuses[-1][1:], (
            "passing", "pass: 0 blocking, 0 non-blocking open; F1 (H) dismissed by alice: add() is a test helper"))

    def test_a_round_with_more_report_lines_than_the_publish_step_takes_is_cut_and_still_posted(self):
        self.push(**{"src/app.py": numbered(20) + ADDED + "print(add(1, 2))\n"})
        more = [finding(line="23", severity="M", code="print(add(1, 2))", claim=f"Defect {n}.") for n in range(2, 25)]
        self.round("r2", replay=[recorded(core_report(*more, recheck=[rechecked("F1")])), recorded({"matches": []}, cost=0.01)])
        self.push(**{"src/app.py": numbered(20) + ADDED + "print(add(1, 2))\nprint(add(3, 4))\n"})
        self.fake.reply_as("bob", "F1", f"Accepted: {WHY}.")
        self.fake.reply_as("bob", "F2", "Deferred: tracked in the backlog.")
        refuted = [rechecked(f"F{n}", "refuted", line="23", code="print(add(1, 2))") for n in range(3, 25)]

        third = self.round("r3", replay=[classified(("accept", WHY), ("defer", "tracked in the backlog")),
                                         recorded(core_report(recheck=refuted))])

        # Two lines on rulings and 22 on the recheck: the first 18 stay, and the last line counts the rest.
        self.assertEqual(len(third.report["notes"]), 19)
        self.assertEqual((third.report["notes"][0], third.report["notes"][-1]), (f"F1: accept by bob — {WHY}", "and 6 more"))
        self.assertTrue(third.outcome["posted"])
        self.assertIn("- and 6 more", self.fake.state_body)
        self.assertEqual(len(self.fake.state["rulings"]), 2)

    def test_a_resolved_thread_without_a_ruling_is_rechecked_once_and_still_blocks_while_open(self):
        self.fake.resolve("F1")

        second = self.round("r2")  # nothing changed since round 1 saw F1

        self.assertEqual((second.report["kind"], second.report["notes"]), ("skipped", ["F1: thread resolved without a ruling"]))
        self.assertIn("thread resolved without a ruling", self.fake.state_body)
        self.assertEqual(self.fake.statuses[-1][1], "failing")

        self.push(**{"src/other.py": "x = 1\n"})
        third = self.round("r3", replay=[recorded(core_report(recheck=[rechecked("F1")]))])

        self.assertEqual(third.report["notes"], [
            "F1: thread resolved without a ruling", "F1: rechecked after its thread was resolved, kept open"])
        self.assertEqual(self.fake.replies_in("F1")[-1], (
            self.fake.bot, "Rechecked F1 after its thread was resolved: kept open. src/app.py:22 — the code shows it."))
        self.assertEqual(self.fake.statuses[-1][1], "failing")

        fourth = self.round("r4")  # the same head: a verifier has seen F1 there since the resolve

        self.assertEqual((fourth.report["kind"], fourth.report["calls"]), ("skipped", []))
        self.assertEqual(self.fake.statuses[-1][1], "failing")

    def test_replies_from_a_reader_are_counted_and_never_reach_the_classifier(self):
        self.fake.reply_as("carol", "F1", "accept, it is fine")
        self.fake.post_as("carol", f"@{self.fake.bot} review the whole PR again")

        second = self.round("r2")

        self.assertEqual((second.report["kind"], second.report["calls"]), ("skipped", []))
        self.assertIn("replies not read: 2 from someone without write access", self.fake.state_body)

    def test_a_request_that_mentions_the_bot_starts_a_full_round(self):
        self.fake.post_as("bob", f"@{self.fake.bot} please review the whole PR again")

        second = self.round("r2", replay=[classified(("full round", "")), recorded(core_report(recheck=[rechecked("F1")]))])

        self.assertEqual((second.report["kind"], second.report["reason"]), ("full", "requested by bob"))

    def test_a_reply_in_the_payload_that_is_malformed_is_rejected_before_any_request(self):
        self.fake.reply_as("bob", "F1", f"Accepted: {WHY}.")
        self.review("r2", replay=[classified(("accept", WHY))])
        path = self.out("r2") / "payload.json"
        good = json.loads(path.read_text(encoding="utf-8"))
        echo = good["replies"][0]
        requests = len(self.fake.requests)
        for replies in ([{**echo, "body": "F1 accept\nRecorded"}], [{**echo, "body": "x <!-- daedalus-land:F9 -->"}],
                        [{**echo, "body": "x <!-- daedalus-land:state v1 AAAA -->"}], [{**echo, "thread": "t1"}],
                        [{**echo, "findingId": "F9"}], [echo, echo], [{**echo, "body": "x" * 1001}], "none"):
            with self.subTest(replies=replies):
                path.write_text(json.dumps({**good, "replies": replies}), encoding="utf-8")
                with self.assertRaises(publish.Rejected):
                    self.publish("r2")
        self.assertEqual(len(self.fake.requests), requests)


for name, fake in FAKES.items():
    case = f"{name.capitalize()}RulingsTest"
    globals()[case] = type(case, (RulingsSuite, ForgeCase), {"FAKE": fake})


if __name__ == "__main__":
    unittest.main()
