"""Verify a daedalus-land round against a forge: what it reads from a PR, and what the publish step sends.

Every suite here runs once per fake forge server in `land_forge_fakes.FAKES`, so both adapters pass the
same tests. A round is driven as CI drives it: the driver CLI writes a dry-run directory from the PR, and
`publish.publish` posts that directory. The tests assert on the directory, on the requests the fake server
received, and on the state it ends with. They need no model and no network beyond localhost.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from land_fixtures import DRIVER, GIT_ENV, Repo, Round, RoundCase, core_report, finding, numbered, rechecked, recorded
from land_forge_fakes import FAKES

sys.path.insert(0, str(DRIVER.parent))
from daedalus_land import forge, publish  # noqa: E402
from daedalus_land import state as states  # noqa: E402
from daedalus_land.gitio import Stop  # noqa: E402

ADDED = "def add(a, b):\n    return a - b\n"  # lines 21 and 22 of src/app.py, which the PR adds


def yaml(value, indent=0):
    """Render nested mappings of scalars as the config's YAML subset."""
    lines = []
    for key, item in value.items():
        if isinstance(item, dict):
            lines += [f"{' ' * indent}{key}:", yaml(item, indent + 2)]
        else:
            lines.append(f"{' ' * indent}{key}: {item}")
    return "\n".join(lines)


def later(*known, severity="L"):
    """The replay of a later round on `next_push`: the review rechecks the `known` findings as open and reports
    one other defect on line 23, and the matcher judge matches it with none of them."""
    report = core_report(finding(line="23", severity=severity, code="print(add(1, 2))"),
                         recheck=[rechecked(name) for name in known])
    return [recorded(report), recorded({"matches": []}, cost=0.01)]


class ForgeCase(RoundCase):
    """A fixture repo whose `pr` branch is the head of the fake forge's pull request."""

    FAKE = None

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.fake = self.FAKE()
        self.addCleanup(self.fake.close)
        self.addCleanup(self.assert_no_forbidden_request)
        self.repo = self.fixture("repo", {"forge": self.fake.settings})
        self.sleeps, self.time = [], 1000.0

    def fixture(self, name, config):
        """A repo whose base branch holds `config`, with the remote refs a clone of the PR's repo has."""
        repo = Repo(self.tmp / name, {"src/app.py": numbered(20), "docs/agents/quality-gate.yml": yaml(config) + "\n"})
        repo.git("update-ref", "refs/remotes/origin/main", "main")
        repo.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        return repo

    def assert_no_forbidden_request(self):
        self.assertEqual(self.fake.forbidden, [], "a resolve, approve, request-changes, or merge request was sent")
        self.assertEqual(self.fake.unexpected, [])

    def push(self, **files):
        head = self.repo.commit(**files)
        self.fake.push(self.repo)
        return head

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.time += seconds

    def adapter(self):
        """Connect to the fake forge with a clock that never really waits."""
        with mock.patch.dict(os.environ, self.fake.env):
            return forge.connect(self.fake.url, self.fake.settings,
                                 forge.Client(sleep=self.sleep, clock=lambda: self.time))

    def land(self, *args, replay=(), env=None):
        """Run the driver CLI on the PR URL with the replay runner."""
        replay_file = self.tmp / "replay.json"
        replay_file.write_text(json.dumps(list(replay)), encoding="utf-8")
        command = [sys.executable, "-B", str(DRIVER), self.fake.url, "--replay", str(replay_file), *args]
        return subprocess.run(command, cwd=self.repo.root, env={**GIT_ENV, **self.fake.env, **(env or {})},
                              capture_output=True, text=True)

    def review(self, name, *args, replay=()):
        """Run the review step: a dry run against the PR."""
        done = self.land("--dry-run", str(self.out(name)), *args, replay=replay)
        self.assertEqual(done.returncode, 0, done.stderr)
        return Round(done, self.out(name))

    def publish(self, name):
        return publish.publish(self.adapter(), self.out(name))

    def round(self, name, *args, replay=()):
        reviewed = self.review(name, *args, replay=replay)
        reviewed.outcome = self.publish(name)
        return reviewed


class DryRunSuite:
    def test_a_dry_run_reads_the_pr_and_sends_no_write_request(self):
        head = self.push(**{"src/app.py": numbered(20) + ADDED})

        first = self.review("r1", replay=[recorded(core_report(finding(line="22")))])

        self.assertEqual(self.fake.writes, [])
        self.assertEqual({request["auth"] for request in self.fake.requests}, {f"Bearer {self.fake.token}"})
        self.assertEqual(first.payload["head"], head)
        self.assertEqual(first.payload["block"]["body"], "Round 1: 1 new finding (F1 H)")
        self.assertEqual(first.state["identity"], self.fake.bot)
        self.assertEqual(first.report["target"], f"origin/{self.fake.target}")
        self.assertIn("state-comment.md", os.listdir(first.out))

    def test_a_round_stops_when_the_checkout_is_not_the_pr_head(self):
        head = self.push(**{"src/app.py": numbered(21)})
        local = self.repo.commit(**{"src/app.py": numbered(22)})  # not pushed

        done = self.land("--dry-run", str(self.out("r1")), replay=[recorded(core_report())])

        self.assertEqual(done.returncode, 2)
        self.assertIn(f"the checkout is at {local[:7]}, and the PR head is {head[:7]}", done.stderr)
        self.assertFalse(self.out("r1").exists())

    def test_a_round_stops_on_uncommitted_changes(self):
        self.push(**{"src/app.py": numbered(21)})
        self.repo.write("src/app.py", numbered(22))

        done = self.land("--dry-run", str(self.out("r1")), replay=[recorded(core_report())])

        self.assertEqual(done.returncode, 2)
        self.assertIn("uncommitted changes", done.stderr)

    def test_the_credential_never_reaches_the_output_or_the_dry_run_directory(self):
        self.push(**{"src/app.py": numbered(21)})

        first = self.review("r1", replay=[recorded(core_report(finding(line="21")))])

        written = "".join(path.read_text(encoding="utf-8") for path in first.out.iterdir())
        self.assertNotIn(self.fake.token, written + first.done.stdout + first.done.stderr)

    def test_a_credential_in_the_environment_is_never_used(self):
        self.repo = self.fixture("unconfigured", {"path": "skill"})  # no forge credential
        self.push(**{"src/app.py": numbered(21)})
        ambient = {name: self.fake.token for name in self.fake.AMBIENT}

        done = self.land("--dry-run", str(self.out("r1")), replay=[recorded(core_report())], env=ambient)

        self.assertEqual(done.returncode, 2)
        self.assertIn("no forge credential is configured", done.stderr)
        self.assertEqual(self.fake.requests, [])

    def test_a_forge_error_names_no_credential(self):
        self.push(**{"src/app.py": numbered(21)})
        self.fake.logins.clear()  # the forge refuses the credential

        done = self.land("--dry-run", str(self.out("r1")), replay=[recorded(core_report())])

        self.assertEqual(done.returncode, 2)
        self.assertIn("HTTP 401", done.stderr)
        self.assertNotIn(self.fake.token, done.stderr + done.stdout)


def summary_state(*findings, rulings=()):
    """A state after two rounds: round 1 posted `findings`, and round 2 reviewed `bbbbbbb`."""
    rounds = [{"n": n, "head": head * 40, "kind": kind, "complete": True, "posted": posted,
               "outside": {"known": 0, "new": 0}, "cost": 1.0}
              for n, head, kind, posted in ((1, "a", "full", [f["id"] for f in findings]), (2, "b", "delta", []))]
    return {**states.new_state(), "revision": 2, "identity": "bot", "rounds": rounds, "rulings": list(rulings),
            "findings": [{"severity": "L", "state": "open", "lastSeen": 1, "commentId": None, "threadId": None,
                          "claim": "A claim.", **f} for f in findings]}


def summary_gate(state="pass"):
    return {"state": state, "head": "b" * 40, "blocking": [], "reasons": [], "details": []}


class SummaryTest(unittest.TestCase):
    def table(self, body):
        start = body.index(states.ISSUE_TABLE)
        return body[start:body.index("\n\n", start)]

    def test_every_round_has_the_same_issue_table_even_with_no_finding(self):
        for state, gate in ((summary_state(), summary_gate()),
                            (summary_state({"id": "F1", "severity": "H", "title": "Bad"}), summary_gate("blocked"))):
            with self.subTest(gate=gate["state"]):
                body = states.comment_body(state, gate)

                self.assertTrue(self.table(body).startswith(
                    "| Issue | Severity | Status | What is wrong | Resolution |\n|---|---|---|---|---|"))

    def test_the_table_lists_open_findings_first_then_closed_ones_with_their_resolution(self):
        state = summary_state(
            {"id": "F1", "severity": "M", "state": "fixed", "lastSeen": 2, "title": "Fixed one"},
            {"id": "F2", "severity": "M", "state": "accept", "title": "Accepted one"},
            {"id": "F3", "severity": "L", "title": "Open | one"},
            {"id": "F4", "severity": "H", "state": "fixed", "lastSeen": 0, "title": "Fixed long ago"},
            rulings=[{"findingId": "F2", "kind": "accept", "reason": "a known limit | for now", "user": "alice"}])

        rows = self.table(states.comment_body(state, summary_gate(), commit_url="https://example.org/commit/"))

        self.assertEqual(rows.splitlines()[2:], [
            "| F3 | Low | Open | Open \\| one | — |",
            "| F4 | **High** | Fixed | Fixed long ago | — |",
            "| F1 | Medium | Fixed | Fixed one | Verified at [bbbbbbb](https://example.org/commit/" + "b" * 40 + ") |",
            "| F2 | Medium | Accepted | Accepted one | By alice: a known limit \\| for now |",
        ])

    def test_a_head_that_is_not_a_sha_never_becomes_a_link(self):
        state = summary_state({"id": "F1", "state": "fixed", "lastSeen": 2, "title": "A"})
        state["rounds"][1]["head"] = "b" * 40 + ") [click](https://evil.example"

        body = states.comment_body(state, summary_gate(), commit_url="https://example.org/commit/")

        self.assertIn("| F1 | Low | Fixed | A | — |", body)
        self.assertNotIn("evil.example)", body.rsplit(states.STATE_MARKER, 1)[0].split("<details>")[0])

    def test_without_a_commit_url_the_verified_head_is_plain(self):
        state = summary_state({"id": "F1", "state": "fixed", "lastSeen": 2, "title": "A"})

        self.assertIn("| F1 | Low | Fixed | A | Verified at `bbbbbbb` |", states.comment_body(state, summary_gate()))

    def test_the_previous_table_takes_the_new_status_and_resolution(self):
        before = summary_state({"id": "F1", "title": "A | B"}, {"id": "F2", "title": "See F1"}, {"id": "F3", "title": "Other"})
        body = states.comment_body(before, summary_gate()).replace("| F2 |", "| [F2](https://example.org) |")
        after = summary_state({"id": "F1", "state": "fixed", "lastSeen": 2, "title": "A | B"}, {"id": "F2", "title": "See F1"},
                              {"id": "F3", "state": "accept", "title": "Other"},
                              rulings=[{"findingId": "F3", "kind": "accept", "reason": "fine", "user": "bob"}])

        archive = publish.archived_summary(body, after, "https://example.org/commit/", 10000)

        self.assertIn("| F1 | Low | Fixed | A \\| B | Verified at [bbbbbbb](https://example.org/commit/" + "b" * 40 + ") |", archive)
        self.assertIn("| [F2](https://example.org) | Low | Open | See F1 | — |", archive)
        self.assertIn("| F3 | Low | Accepted | Other | By bob: fine |", archive)
        self.assertNotIn(states.STATE_MARKER, archive)
        self.assertTrue(archive.rstrip().endswith("</details>"))

    def test_a_large_archive_keeps_the_short_sha_when_links_do_not_fit(self):
        before = summary_state({"id": "F1", "title": "A"})
        after = summary_state({"id": "F1", "state": "fixed", "lastSeen": 2, "title": "A"})
        body = states.comment_body(before, summary_gate())
        plain = publish.archived_summary(body, after, None, 10000)

        archive = publish.archived_summary(body, after, "https://example.org/commit/", len(plain))

        self.assertEqual(archive, plain)
        self.assertIn("| F1 | Low | Fixed | A | Verified at `bbbbbbb` |", archive)

    def test_a_summary_from_before_the_status_column_keeps_its_table(self):
        body = "| Issue | Severity | What is wrong |\n|---|---|---|\n| F1 | Low | A |\n\nHistory\n<!-- daedalus-land:state v1 x -->"
        after = summary_state({"id": "F1", "state": "fixed", "lastSeen": 2, "title": "A"})

        self.assertEqual(publish.archived_summary(body, after, "https://example.org/commit/", 10000),
                         "| Issue | Severity | What is wrong |\n|---|---|---|\n| F1 | Low | A |\n\nHistory\n")


class PublishSuite:
    """The publish seam: a dry-run directory goes in, and the fake forge shows what was sent."""

    def first_round(self, *findings):
        self.push(**{"src/app.py": numbered(20) + ADDED})
        return self.round("r1", replay=[recorded(core_report(*(findings or [finding(line="22")])))])

    def next_push(self):
        return self.push(**{"src/app.py": numbered(20) + ADDED + "print(add(1, 2))\n"})

    def test_a_round_posts_its_block_then_writes_the_state_then_sets_the_status(self):
        first = self.first_round(finding(line="22", severity="H"), finding(line="21", severity="M"))

        self.assertEqual(self.fake.writes, ["block", "state", "status"])
        self.assertTrue(first.outcome["posted"])
        block, = self.fake.blocks
        self.assertEqual((block["body"], block["head"]), ("Round 1: 2 new findings (F1 H, F2 M)", first.payload["head"]))
        self.assertEqual([(c["path"], c["line"], c["level"]) for c in block["comments"]],
                         [("src/app.py", 22, "line"), ("src/app.py", 21, "line")])
        self.assertIn("<!-- daedalus-land:F1 -->", block["comments"][0]["body"])
        self.assertEqual(self.fake.statuses, [(first.payload["head"], "failing", "blocked: 1 blocking (F1 H)" + self.fake.RULINGS_HINT)])

    def test_the_state_on_the_forge_records_each_finding_with_its_comment(self):
        first = self.first_round()

        state = self.fake.state
        self.assertEqual((state["revision"], state["identity"], state["lastReviewedSha"]),
                         (1, self.fake.bot, first.payload["head"]))
        posted, = state["findings"]
        self.assertTrue(posted["commentId"] and posted["threadId"])
        self.assertEqual({**posted, "commentId": None, "threadId": None}, first.state["findings"][0])
        self.assertTrue(self.fake.state_body.startswith("## AI Quality Gate: Blocked\n\n> [!CAUTION]\n> **1 blocking issue**"))
        self.assertRegex(self.fake.state_body, r"\| \[F1\]\(https://\S+\) \| \*\*High\*\* \|")  # the id links to its thread

    def test_a_range_inside_one_hunk_is_posted_on_its_lines(self):
        self.first_round(finding(line="21-22"))

        comment, = self.fake.blocks[0]["comments"]
        self.assertEqual((comment["startLine"], comment["line"], comment["level"]), (21, 22, "line"))

    def test_a_finding_outside_every_hunk_is_posted_on_its_file(self):
        self.first_round(finding(line="22"), finding(line="2", severity="M"))

        block, = self.fake.blocks
        self.assertEqual([(c["path"], c["line"], c["level"]) for c in block["comments"]],
                         [("src/app.py", 22, "line"), ("src/app.py", None, "file")])
        on_file = block["comments"][1]["body"]
        self.assertIn("<!-- daedalus-land:F2 -->", on_file)
        self.assertIn("Line 2 is outside the PR's diff", on_file)
        self.assertEqual([f["commentId"] is not None for f in self.fake.state["findings"]], [True, True])

    def test_a_round_with_no_new_finding_posts_no_block(self):
        self.push(**{"src/app.py": numbered(21)})

        self.round("r1", replay=[recorded(core_report(finding(section="pre-existing")))])

        self.assertEqual(self.fake.writes, ["state", "status"])
        self.assertEqual(self.fake.statuses[-1][1:], ("passing", "pass: 0 blocking, 0 non-blocking open"))

    def test_a_later_round_posts_a_new_summary_with_open_and_new_issues(self):
        first = self.first_round(finding(line="22", severity="M"))
        first_body = self.fake.state_body
        previous = self.fake.state_note
        self.next_push()

        second = self.round("r2", replay=later("F1"))

        self.assertEqual(second.report["kind"], "delta")  # the state came from the PR
        self.assertNotEqual(first.outcome["comment"], second.outcome["comment"])
        self.assertEqual(self.fake.writes[3:], ["block", "state", "note", "status"])
        self.assertIn("Round 1 reviewed", previous["body"])
        self.assertIn("| [F1]", self.fake.state_body)
        self.assertIn("| [F2]", self.fake.state_body)
        self.assertEqual(sum("daedalus-land:state" in note["body"] for note in self.fake.notes), 1)
        self.assertNotEqual(self.fake.state_body, first_body)
        self.assertEqual((self.fake.state["revision"], [f["id"] for f in self.fake.state["findings"]]), (2, ["F1", "F2"]))
        self.assertEqual(len(self.fake.blocks), 2)

    def test_a_skip_repairs_an_interrupted_archive_without_reposting_the_summary(self):
        self.first_round()
        previous = self.fake.state_note
        head = self.push(**{"src/app.py": numbered(20) + ADDED.replace("a - b", "a + b")})
        self.review("r2", replay=[recorded(core_report(recheck=[rechecked("F1", "fixed")]))])
        self.fake.fail("note")
        with self.assertRaises(forge.ForgeError):
            self.publish("r2")
        latest = self.fake.state_note

        third = self.round("r3")

        self.assertEqual(third.report["kind"], "skipped")
        self.assertEqual(self.fake.state_note["id"], latest["id"])
        self.assertNotIn("daedalus-land:state", previous["body"])
        self.assertIn(f"/commit/{head})", previous["body"])
        self.assertEqual(self.fake.state["revision"], 3)

    def test_a_state_that_changed_during_the_round_posts_nothing(self):
        self.first_round()
        head = self.next_push()
        self.review("r2", replay=later("F1", severity="H"))
        self.fake.advance_state()  # another round finished first
        raced = self.fake.state_body

        outcome = self.publish("r2")

        self.assertFalse(outcome["posted"])
        self.assertEqual(self.fake.writes[3:], ["status"])
        self.assertEqual(self.fake.state_body, raced)
        self.assertEqual(self.fake.statuses[-1][:2], (head, "failing"))
        self.assertIn("incomplete: the state changed during the round", self.fake.statuses[-1][2])

    def test_a_state_edited_by_someone_else_makes_the_round_incomplete(self):
        self.first_round()
        head = self.next_push()
        self.fake.edit_state(by="mallory")
        edited = self.fake.state_body

        second = self.round("r2")  # no recorded result: the model is never called

        self.assertEqual((second.gate["state"], second.gate["reasons"]), ("incomplete", ["state edited by mallory"]))
        self.assertFalse(second.outcome["posted"])
        self.assertEqual(self.fake.writes[3:], ["status"])
        self.assertEqual(self.fake.state_body, edited)
        self.assertEqual(self.fake.statuses[-1], (head, "failing", "incomplete: state edited by mallory"))

    def test_a_changed_identity_stops_the_round(self):
        self.push(**{"src/app.py": numbered(21)})
        self.fake.state_from("old-bot[bot]", {"version": 1, "revision": 4, "identity": "old-bot[bot]"}, user_type="Bot")

        done = self.land("--dry-run", str(self.out("r1")), replay=[recorded(core_report())])

        self.assertEqual(done.returncode, 2)
        self.assertIn(f"forge identity changed: old-bot[bot] -> {self.fake.bot}", done.stderr)
        self.assertEqual(self.fake.writes, [])

    def test_a_state_marker_from_someone_without_write_access_counts_as_nothing(self):
        self.push(**{"src/app.py": numbered(21)})
        self.fake.state_from("carol", {"version": 1, "revision": 4, "identity": "carol", "nextFindingNumber": 50})

        first = self.round("r1", replay=[recorded(core_report(finding(line="21")))])

        self.assertEqual(([f["id"] for f in self.fake.state["findings"]], self.fake.state["revision"]), (["F1"], 1))
        self.assertTrue(first.outcome["posted"])

    def test_a_deleted_state_comment_gives_a_full_round_and_numbering_continues(self):
        first = self.first_round(finding(line="22"), finding(line="21", severity="M"))
        ids = [f["commentId"] for f in self.fake.state["findings"]]
        self.fake.delete_state()
        self.next_push()

        second = self.round("r2", replay=later("F1", "F2"))

        self.assertEqual(second.report["kind"], "full")
        self.assertIn("the state comment was deleted", " ".join(second.report["notes"]))
        self.assertEqual([(f["id"], f["commentId"]) for f in self.fake.state["findings"][:2]], list(zip(["F1", "F2"], ids)))
        self.assertEqual(self.fake.state["findings"][2]["id"], "F3")
        self.assertEqual(self.fake.blocks[1]["body"], "Round 1: 1 new finding (F3 L)")
        self.assertEqual(first.state["findings"][0]["claim"], self.fake.state["findings"][0]["claim"])

    def test_an_unreadable_state_comment_gives_a_full_round_in_the_same_comment(self):
        self.first_round()
        self.fake.garble_state()
        self.next_push()

        second = self.round("r2", replay=later("F1"))

        self.assertEqual(second.report["kind"], "full")
        self.assertEqual(sum("daedalus-land:state" in note["body"] for note in self.fake.notes), 1)
        self.assertEqual([f["id"] for f in self.fake.state["findings"]], ["F1", "F2"])

    def test_a_state_marker_with_corrupt_data_is_an_unreadable_state_comment(self):
        self.first_round()
        self.fake.corrupt_state()
        self.next_push()

        second = self.round("r2", replay=later("F1"))

        self.assertEqual(second.report["kind"], "full")
        self.assertIn("the state comment was unreadable", " ".join(second.report["notes"]))
        self.assertEqual([f["id"] for f in self.fake.state["findings"]], ["F1", "F2"])

    def test_after_a_failed_state_write_the_next_round_adopts_the_posted_comments(self):
        head = self.push(**{"src/app.py": numbered(20) + ADDED})
        self.review("r1", replay=[recorded(core_report(finding(line="22", title="add subtracts")))])
        self.fake.fail("state")

        with self.assertRaisesRegex(forge.ForgeError, "the next round adopts"):
            self.publish("r1")

        self.assertEqual(self.fake.writes, ["block", "state", "status"])
        self.assertIsNone(self.fake.state)
        self.assertEqual(self.fake.statuses, [(head, "failing", "incomplete: the round could not be posted")])

        still = rechecked("F1", code="    return a - b")
        second = self.round("r2", replay=[recorded(core_report(recheck=[still]))])  # the review reports nothing new

        self.assertEqual(len(self.fake.blocks), 1)  # nothing is posted twice
        adopted, = self.fake.state["findings"]
        self.assertEqual((adopted["id"], adopted["severity"], adopted["state"], adopted["file"], adopted["line"]),
                         ("F1", "H", "open", "src/app.py", "22"))
        self.assertEqual((adopted["code"], adopted["claim"]), ("    return a - b", "The operands are swapped."))
        self.assertTrue(adopted["commentId"])
        self.assertEqual(self.fake.state["nextFindingNumber"], 2)
        self.assertIn("adopted F1", " ".join(second.report["notes"]))
        self.assertEqual(self.fake.statuses[-1], (head, "failing", "blocked: 1 blocking (F1 H)" + self.fake.RULINGS_HINT))

    def test_a_finding_that_closes_gets_its_first_line_edited(self):
        self.first_round(finding(line="22", title="add subtracts"))
        previous = self.fake.state_note
        head = self.push(**{"src/app.py": numbered(20) + "def add(a, b):\n    return a + b\n"})
        fixed = rechecked("F1", "fixed", code="return a + b", citation="src/app.py:22 — the operands are added.")

        self.round("r2", replay=[recorded(core_report(recheck=[fixed]))])

        first, _, rest = self.fake.finding_body("F1").partition("\n")
        self.assertEqual(first, f"**F1 (H)** — fixed at {head[:7]}")
        self.assertIn("<!-- daedalus-land:F1 -->\n\nThe operands are swapped.", rest)
        self.assertEqual(self.fake.writes[3:], ["edit", "state", "note", "status"])
        self.assertIn(f"| Fixed | add subtracts | Verified at [{head[:7]}](", previous["body"])
        self.assertIn(f"/commit/{head})", previous["body"])
        self.assertIn(f"| Fixed | add subtracts | Verified at [{head[:7]}](", self.fake.state_body)
        self.assertIn("No open issues", self.fake.state_body)
        self.assertEqual(self.fake.statuses[-1][1:], ("passing", "pass: 0 blocking, 0 non-blocking open"))

    def test_writes_are_spaced_and_a_rate_limit_is_waited_out(self):
        self.push(**{"src/app.py": numbered(20) + ADDED})
        self.review("r1", replay=[recorded(core_report(finding(line="22"), finding(line="2", severity="M")))])
        self.fake.limit("state", retry_after=7)

        self.publish("r1")

        # The block with its comment on a file, the state (refused once), the state again, the status: each
        # write waits a second after the one before, and the refused one waits as long as the forge said.
        # A forge posts a block in its own number of requests (GitHub: 2, GitLab: 2 drafts and the publish).
        self.assertEqual(self.fake.writes, [*self.fake.FILE_ROUND_WRITES, "state", "state", "status"])
        sent = sum(bool(request["kind"]) for request in self.fake.requests)  # a query sent with POST is no write
        self.assertEqual(self.sleeps, [1.0] * (sent - 3) + [7, 1.0])
        self.assertEqual(self.fake.state["revision"], 1)

    def test_a_malformed_or_oversized_payload_is_rejected_before_any_request(self):
        self.push(**{"src/app.py": numbered(20) + ADDED})
        self.review("r1", replay=[recorded(core_report(finding(line="22")))])
        self.fake.requests.clear()
        original ={name: (self.out("r1") / name).read_text(encoding="utf-8") for name in ("payload.json", "gate.json")}

        def comment(payload):
            return payload["block"]["comments"][0]

        cases = {
            "not JSON": ("payload.json", lambda payload: "{"),
            "a marker of another finding": ("payload.json", lambda payload: comment(payload).update(
                body=comment(payload)["body"] + "\n<!-- daedalus-land:F9 -->")),
            "a state marker": ("payload.json", lambda payload: comment(payload).update(
                body=comment(payload)["body"] + "\n<!-- daedalus-land:state v1 AAAA -->")),
            "an anchor on another commit": ("payload.json", lambda payload: comment(payload)["anchor"].update(headSha="0" * 40)),
            "a path out of the repository": ("payload.json", lambda payload: comment(payload)["anchor"].update(path="../x")),
            "a body over the forge's limit": ("payload.json", lambda payload: comment(payload).update(
                body=comment(payload)["body"] + "x" * 70000)),
            "a body over the limit of one comment, under the forge's": ("payload.json", lambda payload: comment(payload).update(
                body=comment(payload)["body"] + "x" * publish.MAX_COMMENT_CHARS)),
            "a block body of several lines": ("payload.json", lambda payload: payload["block"].update(body="Round 1\n\n/approve")),
            "an unknown key in the payload": ("payload.json", lambda payload: payload.update(event="APPROVE")),
            "an unknown key in the block": ("payload.json", lambda payload: payload["block"].update(event="REQUEST_CHANGES")),
            "an unknown key in a comment": ("payload.json", lambda payload: comment(payload).update(resolved=True)),
            "an unknown key in an anchor": ("payload.json", lambda payload: comment(payload)["anchor"].update(commitId="0" * 40)),
            "an unknown key in the gate": ("gate.json", lambda gate: gate.update(conclusion="success")),
            "a gate that the state does not give": ("gate.json", lambda gate: gate.update(
                state="pass", summary="pass: 0 blocking, 0 non-blocking open", blocking=[])),
            "a gate summary that the state does not give": ("gate.json", lambda gate: gate.update(summary="blocked: see elsewhere")),
        }
        for name, (file, change) in cases.items():
            with self.subTest(payload=name):
                value = json.loads(original[file])
                text = change(value)
                (self.out("r1") / file).write_text(text or json.dumps(value), encoding="utf-8")

                with self.assertRaisesRegex(publish.Rejected, "payload rejected"):
                    self.publish("r1")

                self.assertEqual(self.fake.requests, [])
                (self.out("r1") / file).write_text(original[file], encoding="utf-8")

    def test_a_first_round_that_is_incomplete_sets_the_status_and_posts_no_state_comment(self):
        self.push(**{"src/app.py": numbered(20) + ADDED})

        first = self.round("r1", replay=[recorded(error="failed", detail="claude exited with status 1")])

        self.assertEqual(first.outcome, {"posted": True, "gate": first.gate, "reasons": [], "comment": None})
        self.assertEqual(self.fake.writes, ["status"])
        self.assertEqual(self.fake.statuses, [(first.payload["head"], "failing",
                                               "incomplete: review failed: claude exited with status 1")])
        second = self.round("r2", replay=[recorded(core_report(finding(line="22")))])
        self.assertEqual(second.report["round"], 1)  # the incomplete round left no state behind
        self.assertEqual(self.fake.writes, ["status", "block", "state", "status"])

    def test_a_round_over_budget_says_how_to_raise_the_budget_for_one_run_on_this_forge(self):
        self.push(**{"src/app.py": numbered(20) + ADDED})
        self.round("r1", replay=[recorded(core_report())])  # a state comment exists once a round passes

        self.round("r2", "--full", replay=[recorded(cost=20.5, error="budget")])

        self.assertIn("## AI Quality Gate: Incomplete\n\n> [!WARNING]\n> **The review did not finish**", self.fake.state_body)
        self.assertIn("> - budget exceeded ($20.50 of $20.00)\n> - raise the budget for one run with "
                      f"`--budget`{self.fake.BUDGET_HINT}\n", self.fake.state_body)
        self.assertEqual(self.fake.statuses[-1][1], "failing")

    def test_the_state_comment_shows_the_icon_and_the_badge_that_the_config_names(self):
        post = {"iconUrl": "https://example.com/icon.png", "badgeUrl": "https://example.com/badge/F1.svg"}
        self.repo = self.fixture("styled", {"forge": self.fake.settings, "post": post})
        header = '<img src="https://example.com/icon.png" alt="" height="20"> ![](https://example.com/badge/F1.svg)\n\n'

        self.push(**{"src/app.py": numbered(20) + ADDED})

        done = self.land(replay=[recorded(core_report(finding(line="22")))])

        self.assertEqual(done.returncode, 0, done.stderr)
        # The id in the issue table links to its thread, and the same letters in the badge's URL stay as they are.
        self.assertTrue(self.fake.state_body.startswith(header + "## AI Quality Gate: Blocked\n"), self.fake.state_body[:300])
        self.assertIn("| [F1](", self.fake.state_body)

    def test_a_round_sizes_its_state_for_the_forges_comment_limit(self):
        limit = self.adapter().comment_limit
        self.first_round()
        self.next_push()
        large = finding(line="23", code=os.urandom(limit).hex())  # random text does not compress

        second = self.round("r2", replay=[recorded(core_report(large, recheck=[rechecked("F1")])),
                                         recorded({"matches": []}, cost=0.01)])

        # The round itself is incomplete, so nothing of it is posted, and its state comment still fits.
        self.assertRegex(second.gate["reasons"][0], rf"^state over budget \(\d+ of {limit} characters\)$")
        self.assertEqual(self.fake.writes[-2:], ["state", "status"])
        self.assertEqual([found["id"] for found in self.fake.state["findings"]], ["F1"])

    def test_a_round_for_a_commit_outside_the_pr_is_rejected_and_nothing_is_written(self):
        self.push(**{"src/app.py": numbered(20) + ADDED})
        self.review("r1", replay=[recorded(core_report())])  # a round that passes, on a commit...
        self.repo.commit(**{"src/app.py": numbered(22)})
        self.fake.push(self.repo, force=True)  # ...that the PR no longer has

        with self.assertRaisesRegex(publish.Rejected, "payload rejected: its head is not a commit of this pull request"):
            self.publish("r1")

        self.assertEqual(self.fake.writes, [])

    def test_a_round_for_an_older_commit_of_the_pr_is_published_on_that_commit(self):
        first = self.push(**{"src/app.py": numbered(20) + ADDED})
        self.review("r1", replay=[recorded(core_report(finding(line="22")))])
        self.next_push()  # the round ends after a new push

        outcome = self.publish("r1")

        self.assertTrue(outcome["posted"])
        self.assertEqual(self.fake.blocks[0]["head"], first)
        self.assertEqual(self.fake.statuses, [(first, "failing", "blocked: 1 blocking (F1 H)" + self.fake.RULINGS_HINT)])

    def test_a_state_too_large_for_a_comment_makes_the_round_incomplete(self):
        self.push(**{"src/app.py": numbered(20) + ADDED})
        self.review("r1", replay=[recorded(core_report(finding(line="22")))])
        state = json.loads((self.out("r1") / "state.json").read_text(encoding="utf-8"))
        # Random text does not compress, so this state is larger than the forge's longest comment.
        state["findings"][0]["code"] = os.urandom(self.adapter().comment_limit).hex()
        (self.out("r1") / "state.json").write_text(json.dumps(state), encoding="utf-8")

        outcome = self.publish("r1")

        self.assertFalse(outcome["posted"])
        self.assertEqual(self.fake.writes, ["status"])
        self.assertIn("incomplete: the state does not fit in a comment", self.fake.statuses[-1][2])


class RepliesSuite:
    """What the rulings step gets from an adapter: replies with their authors' permission, and thread replies."""

    def posted_thread(self):
        self.push(**{"src/app.py": numbered(20) + ADDED})
        self.round("r1", replay=[recorded(core_report(finding(line="22")))])
        return self.fake.state["findings"][0]["threadId"]

    def test_an_adapter_has_every_operation_of_the_interface(self):
        adapter = self.adapter()

        self.assertEqual([name for name in forge.OPERATIONS if not callable(getattr(adapter, name, None))], [])
        self.assertGreater(adapter.comment_limit, 0)

    def test_replies_come_with_the_permission_of_their_author_and_a_cursor(self):
        thread = self.posted_thread()
        adapter = self.adapter()
        _, cursor = adapter.replies(None)
        self.fake.reply_as("bob", "F1", "accepted, the caller handles it")
        self.fake.reply_as("carol", "F1", "looks fine to me")
        self.fake.reply_as("dave", "F1", "me too")
        self.fake.reply_as("helper[bot]", "F1", "automated note", user_type="Bot")
        self.fake.post_as("alice", "F1: dismiss, this is a test fixture")

        replies, after = adapter.replies(cursor)

        self.assertEqual([(r["author"], r["permission"], r["bot"], r["thread"]) for r in replies], [
            ("bob", "write", False, thread), ("carol", "read", False, thread), ("dave", "none", False, thread),
            ("helper[bot]", "none", True, thread), ("alice", "write", False, None),
        ])
        self.assertEqual(replies[0]["body"], "accepted, the caller handles it")
        self.assertEqual(adapter.replies(after)[0], [])
        self.assertEqual(self.fake.writes[3:], [])

    def test_a_thread_reply_is_posted_in_the_thread_of_the_finding(self):
        thread = self.posted_thread()

        posted = self.adapter().reply(thread, "Recorded: F1 accept — the caller handles it. If that's wrong, say so here.")

        self.assertEqual(self.fake.writes[3:], ["reply"])
        self.assertEqual((posted["thread"], posted["author"]), (thread, self.fake.bot))
        self.assertNotEqual(posted["id"], thread)


FAKE_CLAUDE_THAT_MUST_NOT_RUN = """\
#!/usr/bin/env python3
import os, sys
from pathlib import Path

Path(os.environ["FAKE_CLAUDE_CALLED"]).write_text("called")
sys.exit(1)
"""


class PhaseSuite:
    """The two CI jobs: `--phase review` holds a read-only token, and `--phase publish` holds no model."""

    def phase(self, phase, name, *args, replay=None, env=None):
        command = [sys.executable, "-B", str(DRIVER), self.fake.url, "--phase", phase, "--dry-run", str(self.out(name)), *args]
        if replay is not None:
            replay_file = self.tmp / "replay.json"
            replay_file.write_text(json.dumps(list(replay)), encoding="utf-8")
            command += ["--replay", str(replay_file)]
        return subprocess.run(command, cwd=self.repo.root, env={**GIT_ENV, **(env or {})}, capture_output=True, text=True)

    def review_phase(self, name, *args, replay=()):
        """The review job: the token of another identity than the bot, and no write credential anywhere."""
        self.read_token = self.fake.reader("ci-reader")
        done = self.phase("review", name, "--read-credential", "env:LAND_TEST_READ_TOKEN", "--bot", self.fake.bot, *args,
                          replay=replay, env={"LAND_TEST_READ_TOKEN": self.read_token})
        self.assertEqual(done.returncode, 0, done.stderr)
        return Round(done, self.out(name))

    def publish_phase(self, name, env=None):
        """The publish job: the credential of the config, and no replay runner."""
        return self.phase("publish", name, env={**self.fake.env, **(env or {})})

    def pending_phase(self, env=None):
        """The pending job: the credential of the config, no directory, and no replay runner."""
        command = [sys.executable, "-B", str(DRIVER), self.fake.url, "--phase", "pending"]
        return subprocess.run(command, cwd=self.repo.root, env={**GIT_ENV, **self.fake.env, **(env or {})},
                              capture_output=True, text=True)

    def test_the_pending_phase_sets_pending_on_the_prs_head_and_runs_no_model(self):
        head = self.push(**{"src/app.py": numbered(20) + ADDED})

        done = self.pending_phase(env={"DAEDALUS_LAND_CLAUDE": str(self.tmp / "no-claude")})

        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.fake.writes, ["status"])
        self.assertEqual(self.fake.statuses, [(head, "pending", "pending: a review round is running")])
        self.assertNotIn(self.fake.token, done.stdout + done.stderr)

    def test_the_pending_phase_stops_without_the_write_credential(self):
        self.push(**{"src/app.py": numbered(20) + ADDED})

        done = self.pending_phase(env={"LAND_TEST_FORGE_TOKEN": ""})

        self.assertEqual(done.returncode, 2)
        self.assertEqual(self.fake.writes, [])

    def test_the_publish_phase_reports_a_review_job_that_left_no_round(self):
        head = self.push(**{"src/app.py": numbered(20) + ADDED})
        self.out("empty").mkdir(parents=True)
        for name in ("missing", "empty"):  # the review job died before, or while, it wrote the round
            with self.subTest(directory=name):
                done = self.publish_phase(name)

                self.assertEqual(done.returncode, 1)
                self.assertIn("land.py: the round was not posted: review job produced no round", done.stderr)
                self.assertEqual(self.fake.statuses[-1], (head, "failing", "incomplete: review job produced no round"))
        self.assertEqual(self.fake.writes, ["status", "status"])
        self.assertIsNone(self.fake.state_note)

    def test_the_review_phase_reads_with_its_own_token_and_resolves_no_write_credential(self):
        head = self.push(**{"src/app.py": numbered(20) + ADDED})

        # The variable that the config's credential names is not set: resolving it would stop the round.
        first = self.review_phase("r1", replay=[recorded(core_report(finding(line="22")))])

        self.assertEqual(self.fake.writes, [])
        self.assertEqual({request["auth"] for request in self.fake.requests}, {f"Bearer {self.read_token}"})
        self.assertEqual(first.payload["head"], head)
        self.assertEqual(first.payload["block"]["body"], "Round 1: 1 new finding (F1 H)")
        self.assertEqual(first.state["identity"], self.fake.bot)

    def test_the_review_phase_finds_the_state_that_the_bot_posted(self):
        self.push(**{"src/app.py": numbered(20) + ADDED})
        self.review_phase("r1", replay=[recorded(core_report(finding(line="22")))])
        self.publish("r1")
        self.push(**{"src/app.py": numbered(20) + ADDED + "print(add(1, 2))\n"})

        second = self.review_phase("r2", replay=later("F1"))

        self.assertEqual((second.report["round"], second.report["kind"]), (2, "delta"))
        self.assertEqual(second.state["revision"], 2)

    def test_every_round_passes_no_checks_to_the_code_review(self):
        # The review session allows git commands only, so the project's own checks could never run in it.
        self.push(**{"src/app.py": numbered(20) + ADDED})

        in_ci = self.review_phase("ci", replay=[recorded(core_report())])
        local = self.review("local", replay=[recorded(core_report())])

        self.assertIn(" --no-checks", in_ci.report["calls"][0]["prompt"])
        self.assertIn(" --no-checks", local.report["calls"][0]["prompt"])

    @unittest.skipUnless(os.name == "posix", "the fake claude executable needs POSIX exec bits")
    def test_the_publish_phase_posts_the_directory_and_runs_no_model(self):
        head = self.push(**{"src/app.py": numbered(20) + ADDED})
        self.review_phase("r1", replay=[recorded(core_report(finding(line="22")))])
        claude, called = self.tmp / "claude", self.tmp / "claude-was-called"
        claude.write_text(FAKE_CLAUDE_THAT_MUST_NOT_RUN, encoding="utf-8")
        claude.chmod(0o755)

        done = self.publish_phase("r1", env={"DAEDALUS_LAND_CLAUDE": str(claude), "FAKE_CLAUDE_CALLED": str(called)})

        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(called.exists())
        self.assertEqual(self.fake.writes, ["block", "state", "status"])
        self.assertEqual(self.fake.statuses, [(head, "failing", "blocked: 1 blocking (F1 H)" + self.fake.RULINGS_HINT)])
        self.assertEqual((self.fake.state["revision"], self.fake.state["identity"]), (1, self.fake.bot))
        self.assertIn("blocked: 1 blocking (F1 H)", done.stdout)
        self.assertIn("Posted to ", done.stdout)
        self.assertNotIn(self.fake.token, done.stdout + done.stderr)

    def test_the_publish_phase_rejects_a_directory_that_was_tampered_with(self):
        self.push(**{"src/app.py": numbered(20) + ADDED})
        first = self.review_phase("r1", replay=[recorded(core_report(finding(line="22")))])
        (first.out / "payload.json").write_text(json.dumps({**first.payload, "event": "APPROVE"}), encoding="utf-8")

        done = self.publish_phase("r1")

        self.assertEqual(done.returncode, 1)
        self.assertIn("land.py: payload rejected", done.stderr)
        self.assertEqual(self.fake.writes, [])

    def test_the_publish_phase_posts_nothing_when_the_state_changed_since_the_review(self):
        self.push(**{"src/app.py": numbered(20) + ADDED})
        self.review_phase("r1", replay=[recorded(core_report(finding(line="22")))])
        self.publish("r1")
        head = self.push(**{"src/app.py": numbered(20) + ADDED + "print(add(1, 2))\n"})
        self.review_phase("r2", replay=later("F1"))
        self.fake.advance_state()

        done = self.publish_phase("r2")

        self.assertEqual(done.returncode, 1)
        self.assertIn("was not posted: the state changed during the round", done.stderr)
        self.assertEqual(self.fake.writes[3:], ["status"])
        self.assertEqual(self.fake.statuses[-1][:2], (head, "failing"))

    def test_the_publish_phase_stops_without_the_write_credential(self):
        self.push(**{"src/app.py": numbered(20) + ADDED})
        self.review_phase("r1", replay=[recorded(core_report(finding(line="22")))])
        self.fake.requests.clear()

        done = self.phase("publish", "r1")  # the variable that the config names is not set

        self.assertEqual(done.returncode, 2)
        self.assertIn("LAND_TEST_FORGE_TOKEN is not set", done.stderr)
        self.assertEqual(self.fake.requests, [])

    def test_a_phase_without_what_it_needs_is_a_usage_error(self):
        self.push(**{"src/app.py": numbered(21)})
        directory = ["--dry-run", str(self.out("r1"))]
        cases = {
            "review without a read credential": ["--phase", "review", "--bot", self.fake.bot, *directory],
            "review without the bot": ["--phase", "review", "--read-credential", "env:LAND_TEST_READ_TOKEN", *directory],
            "review without a directory": ["--phase", "review", "--read-credential", "env:LAND_TEST_READ_TOKEN",
                                           "--bot", self.fake.bot],
            "publish without a directory": ["--phase", "publish"],
            "publish with a read credential": ["--phase", "publish", "--read-credential", "env:LAND_TEST_READ_TOKEN", *directory],
            "pending with a read credential": ["--phase", "pending", "--read-credential", "env:LAND_TEST_READ_TOKEN"],
            "pending with the bot": ["--phase", "pending", "--bot", self.fake.bot],
            "a step timeout of zero": ["--step-timeout", "0", *directory],
            "a read credential without a phase": ["--read-credential", "env:LAND_TEST_READ_TOKEN", *directory],
            "the bot without a phase": ["--bot", self.fake.bot, *directory],
        }
        for name, args in cases.items():
            with self.subTest(name):
                done = self.land(*args, replay=[recorded(core_report())], env={"LAND_TEST_READ_TOKEN": self.fake.token})

                self.assertEqual(done.returncode, 2)
                self.assertIn("land.py: error:", done.stderr)
                self.assertEqual(self.fake.requests, [])


SUITES = (DryRunSuite, PublishSuite, RepliesSuite, PhaseSuite)
for name, fake in FAKES.items():
    for suite in SUITES:
        case = f"{name.capitalize()}{suite.__name__.removesuffix('Suite')}Test"
        globals()[case] = type(case, (suite, ForgeCase), {"FAKE": fake})


if __name__ == "__main__":
    unittest.main()
