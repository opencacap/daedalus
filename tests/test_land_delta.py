"""Verify daedalus-land's later rounds in dry run: the interdiff, the delta patch, and when a round is skipped."""
import json
import re
import unittest

from land_fixtures import Repo, RoundCase, core_report, finding, recorded, rechecked, run_round

BASE = [f"line {i}" for i in range(1, 21)]


def text(lines):
    return "".join(f"{line}\n" for line in lines)


def inserted(lines, after, *new):
    """Return `lines` with `new` inserted after the line `after`."""
    at = lines.index(after) + 1
    return lines[:at] + list(new) + lines[at:]


class DeltaCase(RoundCase):
    """Round 1 has reviewed a PR that added `first A` after line 10 of src/app.py."""

    def setUp(self):
        super().setUp()
        self.first = inserted(BASE, "line 10", "first A")
        self.reviewed = self.push(**{"src/app.py": text(self.first)})
        self.round("r1", replay=[recorded(core_report())])

    def on_main(self, **files):
        self.repo.git("switch", "-q", "main")
        self.repo.commit(**files)
        self.repo.git("switch", "-q", "pr")

    def later(self, *args, replay=None):
        """Run the next round. With no `replay`, any model call fails the round."""
        return self.round("r2", *args, replay=[] if replay is None else replay, state="r1")

    def patch(self, result):
        """The delta patch without its `index` lines, whose blob ids are not under test."""
        return re.sub(r"^index .*\n", "", result.text("delta.patch"), flags=re.M)


class SkippedRoundTest(DeltaCase):
    def assert_skipped(self, result, head):
        record = result.state["rounds"][-1]
        self.assertEqual((record["kind"], record["complete"], record["cost"]), ("skipped", True, 0))
        self.assertEqual(result.state["lastReviewedSha"], head)
        self.assertEqual(result.report["calls"], [])
        self.assertIsNone(result.payload["block"])

    def test_a_push_with_no_changed_pr_line_is_skipped_with_no_model_call(self):
        head = self.repo.commit("Empty commit")

        self.assert_skipped(self.later(), head)

    def test_a_base_merge_adds_nothing(self):
        self.on_main(**{"src/app.py": text(["on main"] + BASE), "docs/notes.md": "On main.\n"})
        self.repo.git("merge", "-q", "--no-edit", "main")

        self.assert_skipped(self.later(), self.repo.git("rev-parse", "HEAD"))

    def test_a_rebase_that_keeps_the_patch_adds_nothing(self):
        self.on_main(**{"src/app.py": text(["on main"] + BASE)})
        self.repo.git("rebase", "-q", "main")

        result = self.later()

        self.assertNotEqual(self.repo.git("rev-parse", "HEAD"), self.reviewed)
        self.assert_skipped(result, self.repo.git("rev-parse", "HEAD"))

    def test_a_skipped_round_repeated_on_one_head_adds_no_round_record(self):
        self.later()  # round 2 is skipped: nothing changed since round 1

        again = self.round("r3", replay=[], state="r2")

        self.assertEqual([(r["n"], r["kind"]) for r in again.state["rounds"]], [(1, "full"), (2, "skipped")])
        self.assertEqual((again.report["round"], again.payload["round"], again.state["revision"]), (2, 2, 3))
        self.assertEqual(again.gate["state"], "pass")

    def test_a_round_written_over_the_last_one_leaves_no_stale_patch(self):
        self.push(**{"src/app.py": text(inserted(self.first, "line 1", "top"))})
        self.later(replay=[recorded(core_report())])
        self.repo.commit("Empty commit")

        result = self.round("r2", replay=[], state="r2")  # the /loop line: one directory, round after round

        self.assertEqual(result.state["rounds"][-1]["kind"], "skipped")
        self.assertFalse((self.out("r2") / "delta.patch").exists())

    def test_a_skipped_round_carries_the_gate_forward(self):
        blocked = self.round("r1", replay=[recorded(core_report(finding(line="11")))])
        self.assertEqual(blocked.gate["state"], "blocked")
        head = self.repo.commit("Empty commit")

        result = self.later()

        self.assertEqual((result.gate["state"], result.gate["head"]), ("blocked", head))
        self.assertIn("no new changes", result.text("state-comment.md"))


class DeltaPatchTest(DeltaCase):
    def test_only_delta_lines_stay_changed_and_context_is_three_lines_from_head(self):
        # Round 1 also deleted line 15. This push adds `second` and deletes line 12.
        self.push(**{"src/app.py": text([line for line in inserted(self.first, "first A", "first B") if line != "line 15"])})
        self.round("r1", replay=[recorded(core_report())])
        now = [line for line in inserted(self.first, "first A", "second", "first B") if line not in ("line 12", "line 15")]
        self.push(**{"src/app.py": text(now)})

        result = self.later(replay=[recorded(core_report())])

        self.assertEqual(self.patch(result), text([
            "diff --git a/src/app.py b/src/app.py",
            "--- a/src/app.py",
            "+++ b/src/app.py",
            "@@ -9,9 +9,9 @@",
            " line 9",
            " line 10",
            " first A",      # added in round 1: context now
            "+second",
            " first B",
            " line 11",
            "-line 12",
            " line 13",
            " line 14",      # the round 1 deletion of line 15 is dropped
            " line 16",
        ]))
        self.assertEqual(result.report["delta"], {"files": ["src/app.py"], "lines": 2, "patch": "delta.patch"})

    def test_distant_delta_lines_get_separate_hunks_and_shifted_lines_add_nothing(self):
        self.push(**{"src/app.py": text(inserted(inserted(self.first, "line 1", "top"), "line 19", "bottom"))})

        result = self.later(replay=[recorded(core_report())])

        self.assertEqual(self.patch(result), text([
            "diff --git a/src/app.py b/src/app.py",
            "--- a/src/app.py",
            "+++ b/src/app.py",
            "@@ -1,4 +1,5 @@",
            " line 1",
            "+top",
            " line 2",
            " line 3",
            " line 4",
            "@@ -18,4 +19,5 @@",
            " line 17",
            " line 18",
            " line 19",
            "+bottom",
            " line 20",
        ]))

    def test_a_new_copy_of_a_line_the_pr_already_added_is_a_delta_line(self):
        self.push(**{"src/app.py": text(inserted(self.first, "line 18", "first A"))})

        result = self.later(replay=[recorded(core_report())])

        self.assertEqual(self.patch(result), text([
            "diff --git a/src/app.py b/src/app.py",
            "--- a/src/app.py",
            "+++ b/src/app.py",
            "@@ -17,5 +17,6 @@",
            " line 16",
            " line 17",
            " line 18",
            "+first A",
            " line 19",
            " line 20",
        ]))

    def test_a_new_file_is_in_the_delta_whole(self):
        self.push(**{"src/new.py": "one\ntwo\n"})

        result = self.later(replay=[recorded(core_report())])

        self.assertEqual(self.patch(result), text([
            "diff --git a/src/new.py b/src/new.py",
            "new file mode 100644",
            "--- /dev/null",
            "+++ b/src/new.py",
            "@@ -0,0 +1,2 @@",
            "+one",
            "+two",
        ]))

    def test_a_deleted_file_is_in_the_delta_whole(self):
        self.repo.git("rm", "-q", "docs/old.md")
        self.push()

        result = self.later(replay=[recorded(core_report())])

        self.assertEqual(self.patch(result), text([
            "diff --git a/docs/old.md b/docs/old.md",
            "deleted file mode 100644",
            "--- a/docs/old.md",
            "+++ /dev/null",
            "@@ -1,1 +0,0 @@",
            "-old",
        ]))

    def test_a_renamed_file_is_in_the_delta_whole_under_its_new_path(self):
        self.repo.git("mv", "src/app.py", "src/core.py")
        self.push()

        result = self.later(replay=[recorded(core_report())])

        patch = self.patch(result)
        self.assertIn("rename from src/app.py\nrename to src/core.py\n", patch)
        self.assertIn(" line 10\n+first A\n line 11\n", patch)  # reviewed under the old path, a delta line again
        self.assertEqual(result.report["delta"]["files"], ["src/app.py", "src/core.py"])

    def test_a_push_that_only_removes_pr_lines_is_a_delta_round_with_no_finder(self):
        self.push(**{"docs/notes.md": "one\ntwo\n"})
        self.round("r1b", replay=[recorded(core_report())], state="r1")
        head = self.push(**{"docs/notes.md": "one\n"})

        result = self.round("r2", replay=[], state="r1b")

        self.assertEqual(result.state["rounds"][-1]["kind"], "delta")
        self.assertEqual(result.report["delta"], {"files": ["docs/notes.md"], "lines": 0, "patch": None})
        self.assertEqual(result.report["calls"], [])
        self.assertEqual(result.state["lastReviewedSha"], head)
        note = "this push only removed lines the PR had added: no finder ran"
        self.assertEqual(result.report["notes"], [note])
        self.assertIn(note, result.text("state-comment.md"))


class DeltaRoundTest(DeltaCase):
    def test_the_delta_patch_goes_to_the_review_with_no_spec(self):
        self.push(**{"src/app.py": text(inserted(self.first, "line 1", "top"))})

        result = self.later("--spec", "docs/spec.md", replay=[recorded(core_report())])

        call, = result.report["calls"]
        self.assertIn(f"--diff {self.out('r2') / 'delta.patch'}", call["prompt"])
        self.assertIn("--spec none", call["prompt"])
        self.assertEqual(result.state["rounds"][-1]["kind"], "delta")

    def test_a_delta_round_says_why_the_spec_lens_was_skipped(self):
        self.push(**{"src/app.py": text(inserted(self.first, "line 1", "top"))})
        skipped = [{"id": "spec", "reason": "no spec available"}, {"id": "types", "reason": "no type definitions changed"}]

        result = self.later(replay=[recorded(core_report(skipped=skipped))])

        self.assertEqual(result.report["lensesSkipped"], [
            {"id": "spec", "reason": "delta round"}, {"id": "types", "reason": "no type definitions changed"},
        ])

    def test_findings_outside_the_delta_are_counted_and_not_posted(self):
        self.round("r1", replay=[recorded(core_report(finding(line="11", severity="M", code="first A")))])
        head = self.push(**{"src/app.py": text(inserted(self.first, "line 1", "top"))})
        report = core_report(
            finding(line="2", severity="L", code="top"),
            finding(line="15", severity="C", section="pre-existing", code="line 13"),
            recheck=[rechecked("F1", "open", line="12", code="first A")],
        )

        nothing_known = recorded({"matches": []}, cost=0)  # the matcher judge: neither finding is F1

        result = self.later(replay=[recorded(report), nothing_known])

        self.assertEqual([f["id"] for f in result.state["findings"]], ["F1", "F2"])
        self.assertEqual(result.payload["block"]["body"], "Round 2: 1 new finding (F2 L)")
        self.assertEqual(result.state["rounds"][-1]["outside"], {"known": 0, "held": 0, "new": 1})
        self.assertEqual(result.gate["state"], "pass")
        self.assertEqual(result.state["lastReviewedSha"], head)
        self.assertIn("1 outside this round: 0 known (0 held), 1 new, not posted.", result.text("state-comment.md"))

    def test_full_on_request_reviews_the_whole_pr_again(self):
        result = self.later("--full", "--spec", "docs/spec.md", replay=[recorded(core_report())])

        call, = result.report["calls"]
        self.assertEqual(result.state["rounds"][-1]["kind"], "full")
        self.assertEqual(result.report["reason"], "requested with --full")
        self.assertNotIn("--diff", call["prompt"])
        self.assertIn("--spec docs/spec.md", call["prompt"])

    def test_a_rebase_whose_old_head_the_remote_still_has_stays_a_delta_round(self):
        self.on_main(**{"docs/new.md": "new\n"})
        self.repo.git("update-ref", "refs/pull/1/round-1", self.reviewed)  # a forge keeps the commits of a PR
        self.repo.git("rebase", "-q", "main")
        self.push(**{"src/app.py": text(inserted(self.first, "line 15", "second B"))})
        # As in CI: a clone made after the force-push, which never had the last reviewed head.
        clone = Repo.__new__(Repo)
        clone.root = self.tmp / "clone"
        self.repo.git("clone", "-q", "--branch", "pr", self.repo.root.as_uri(), str(clone.root))
        clone.git("branch", "main", "origin/main")
        with self.assertRaises(AssertionError):
            clone.git("cat-file", "-e", self.reviewed)

        result = run_round(clone, self.out("r2"), replay=[recorded(core_report())], state=self.out("r1"))

        self.assertEqual(result.done.returncode, 0, result.done.stderr)
        self.assertEqual((result.report["kind"], result.report["reason"]), ("delta", f"changes since {self.reviewed[:7]}"))
        self.assertEqual(result.report["delta"]["lines"], 1)

    def test_a_last_reviewed_head_that_cannot_be_fetched_gives_a_full_round(self):
        state_file = self.out("r1") / "state.json"
        state = json.loads(state_file.read_text(encoding="utf-8"))
        state["lastReviewedSha"] = "0123456789abcdef0123456789abcdef01234567"
        state_file.write_text(json.dumps(state), encoding="utf-8")

        result = self.later(replay=[recorded(core_report())])

        self.assertEqual(result.state["rounds"][-1]["kind"], "full")
        self.assertEqual(result.report["reason"], "no baseline: last reviewed head 0123456 cannot be fetched")


if __name__ == "__main__":
    unittest.main()
