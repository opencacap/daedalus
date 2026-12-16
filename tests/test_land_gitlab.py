"""Verify what only the GitLab adapter of daedalus-land has, against the fake GitLab server.

Covered here: draft notes and `bulk_publish` with its cleanup, the positions built from the MR version's
SHAs, GitLab.com's limit of 60 notes a minute, who may give a ruling, a thread that GitLab resolved by
itself, the last editor, the commit status, where the credential may be sent, and one round posted by the
driver CLI itself. The suites that every forge shares are in `test_land_forge.py`.
"""
import base64
import hashlib
import os
import unittest
from unittest import mock

from land_fixtures import core_report, finding, numbered, rechecked, recorded
from land_forge_fakes import FakeGitLab
from test_land_forge import ADDED, ForgeCase, later

from daedalus_land import forge, publish
from daedalus_land.gitio import Stop

NEUTRAL_KEYS = {"id", "thread", "author", "bot", "body", "path", "line", "commit", "createdAt"}


class GitLabCase(ForgeCase):
    FAKE = FakeGitLab

    def first_round(self, *findings):
        self.push(**{"src/app.py": numbered(20) + ADDED})
        return self.round("r1", replay=[recorded(core_report(*(findings or [finding(line="22")])))])


class CommandLineTest(GitLabCase):
    """One round posted by the driver itself. Its writes wait a real second each, so there is one test."""

    def test_a_round_on_an_mr_url_posts_and_sets_the_status(self):
        head = self.push(**{"src/app.py": numbered(20) + ADDED})

        done = self.land(replay=[recorded(core_report(finding(line="22")))])

        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.fake.writes, ["status", "block", "state", "status"])
        self.assertEqual(self.fake.statuses, [(head, "pending", "pending: a review round is running"),
                                              (head, "failing", "blocked: 1 blocking (F1 H)" + self.fake.RULINGS_HINT)])
        self.assertEqual(self.fake.status_posts[-1]["name"], "daedalus-land")
        self.assertIn(self.fake.url + "#note_", self.fake.status_posts[-1]["target_url"])
        self.assertIn(f"Posted to {self.fake.url}#note_", done.stdout)
        self.assertNotIn(self.fake.token, done.stdout + done.stderr)


class DraftsTest(GitLabCase):
    def test_a_dry_run_sends_only_reads(self):
        self.push(**{"src/app.py": numbered(20) + ADDED})

        self.review("r1", replay=[recorded(core_report(finding(line="22")))])

        self.assertEqual({request["method"] for request in self.fake.requests}, {"GET"})

    def test_a_block_is_draft_notes_then_one_bulk_publish_with_the_blocks_line(self):
        self.first_round(finding(line="22"), finding(line="21", severity="M"))

        posts = [(r["path"].rpartition("/")[2], r["body"]) for r in self.fake.requests if r["kind"] in ("draft", "block")]
        self.assertEqual([name for name, _ in posts], ["draft_notes", "draft_notes", "bulk_publish"])
        self.assertEqual(posts[2][1], {"note": "Round 1: 2 new findings (F1 H, F2 M)"})
        self.assertEqual([set(body) for _, body in posts[:2]], [{"note", "position"}] * 2)

    def test_a_failed_bulk_publish_deletes_the_drafts_and_the_round_is_incomplete(self):
        head = self.push(**{"src/app.py": numbered(20) + ADDED})
        found = [finding(line="22"), finding(line="2", severity="M")]
        self.review("r1", replay=[recorded(core_report(*found))])
        self.fake.fail("block")

        with self.assertRaises(forge.ForgeError):
            self.publish("r1")

        self.assertEqual(sum(request["method"] == "DELETE" for request in self.fake.requests), 2)
        self.assertEqual((self.fake.drafts, self.fake.threads, self.fake.blocks, self.fake.state), ([], [], [], None))
        self.assertEqual(self.fake.statuses, [(head, "failing", "incomplete: the round could not be posted")])

        second = self.round("r2", replay=[recorded(core_report(*found))])  # the next round posts the same findings

        self.assertTrue(second.outcome["posted"])
        self.assertEqual([len(block["comments"]) for block in self.fake.blocks], [2])

    def test_a_draft_left_by_a_round_that_died_is_deleted_and_never_published(self):
        self.fake.drafts.append({"id": 1, "note": "**F1 (H)** — left behind\n<!-- daedalus-land:F1 -->", "position": None,
                                 "_author": self.fake.bot})

        self.first_round()

        self.assertEqual([len(block["comments"]) for block in self.fake.blocks], [1])
        self.assertNotIn("left behind", "".join(note["body"] for note in self.fake.notes) + self.fake.finding_body("F1"))

    def test_a_draft_that_is_not_the_bots_stops_the_block_and_stays(self):
        head = self.push(**{"src/app.py": numbered(20) + ADDED})
        self.review("r1", replay=[recorded(core_report(finding(line="22")))])
        own = {"id": 1, "note": "a person's unfinished comment", "position": None, "_author": self.fake.bot}
        self.fake.drafts.append(own)

        with self.assertRaisesRegex(forge.ForgeError, "has draft notes of its own on the merge request"):
            self.publish("r1")

        self.assertEqual((self.fake.drafts, self.fake.blocks), ([own], []))
        self.assertEqual(self.fake.statuses, [(head, "failing", "incomplete: the round could not be posted")])
        self.fake.drafts.clear()

    def test_notes_are_read_across_pages(self):
        self.fake.page_size = 1
        self.first_round(finding(line="22"), finding(line="21"), finding(line="2"))
        self.fake.delete_state()

        still = [rechecked(name) for name in ("F1", "F2", "F3")]
        self.round("r2", replay=[recorded(core_report(finding(line="22", severity="L"), recheck=still)),
                                 recorded({"matches": []}, cost=0.01)])

        self.assertEqual([f["id"] for f in self.fake.state["findings"]], ["F1", "F2", "F3", "F4"])


class PositionTest(GitLabCase):
    """A position names a line the way GitLab does. The expected values are worked out by hand from the diff."""

    def positions(self):
        return [thread["notes"][0]["position"] for thread in self.fake.threads]

    def test_an_added_line_is_named_by_its_new_line_and_the_shas_of_the_mr_version(self):
        head = self.push(**{"src/app.py": numbered(20) + ADDED})
        base = self.repo.git("merge-base", "main", "HEAD")

        self.round("r1", replay=[recorded(core_report(finding(line="22")))])

        self.assertEqual(self.positions(), [{"base_sha": base, "start_sha": base, "head_sha": head, "old_path": "src/app.py",
                                             "new_path": "src/app.py", "position_type": "text", "new_line": 22}])

    def test_an_unchanged_line_is_named_by_its_old_and_its_new_line(self):
        self.push(**{"src/app.py": "line 0\n" + numbered(20)})  # the PR adds a first line: `line 2` moves to line 3

        self.round("r1", replay=[recorded(core_report(finding(line="3", code="line 2")))])

        position, = self.positions()
        self.assertEqual((position["position_type"], position.get("old_line"), position.get("new_line")), ("text", 2, 3))

    def test_a_range_names_both_ends_by_their_line_codes(self):
        self.first_round(finding(line="21-22"))

        # The file has 20 old lines, so both added lines sit before old line 21.
        file = hashlib.sha1(b"src/app.py").hexdigest()
        position, = self.positions()
        self.assertEqual(position["new_line"], 22)
        self.assertEqual(position["line_range"], {"start": {"line_code": f"{file}_21_21", "type": "new", "new_line": 21},
                                                  "end": {"line_code": f"{file}_21_22", "type": "new", "new_line": 22}})

    def test_a_finding_on_a_file_has_a_file_position_and_keeps_its_line_when_it_is_adopted(self):
        self.first_round(finding(line="2-3", code="line 2\nline 3"))
        position, = self.positions()
        self.assertEqual((position["position_type"], "new_line" in position, "line_range" in position), ("file", False, False))
        self.fake.delete_state()

        still = rechecked("F1", line="2-3", code="line 2\nline 3")
        self.round("r2", replay=[recorded(core_report(recheck=[still]))])

        adopted, = self.fake.state["findings"]
        self.assertEqual((adopted["line"], adopted["code"], adopted["claim"]),
                         ("2-3", "line 2\nline 3", "The operands are swapped."))

    def test_a_round_posts_on_its_own_head_after_a_newer_push(self):
        head = self.push(**{"src/app.py": numbered(20) + ADDED})
        self.review("r1", replay=[recorded(core_report(finding(line="22")))])
        self.push(**{"src/app.py": numbered(20) + "# a comment\n" + ADDED})  # line 22 is another line now

        self.publish("r1")

        self.assertEqual([(block["head"], block["comments"][0]["line"]) for block in self.fake.blocks], [(head, 22)])
        self.assertEqual(self.fake.statuses[-1][:2], (head, "failing"))

    def test_a_merge_request_that_gitlab_is_still_preparing_stops_the_round(self):
        self.push(**{"src/app.py": numbered(21)})
        self.fake.versions.clear()  # `diff_refs` is empty until GitLab has computed the diff

        with self.assertRaisesRegex(forge.ForgeError, "still preparing the merge request's diff"):
            self.adapter().pull_request()


class RepliesTest(GitLabCase):
    def test_replies_are_posted_at_most_60_a_minute(self):
        self.first_round()
        thread = self.fake.state["findings"][0]["threadId"]
        adapter = self.adapter()
        self.fake.now = lambda: self.time  # the fake now refuses note 61 of any minute
        self.sleeps.clear()

        for count in range(61):
            adapter.reply(thread, f"reply {count}")

        self.assertEqual([request.get("failed") for request in self.fake.requests if request["kind"] == "reply"], [None] * 61)
        self.assertEqual(self.sleeps, [1.0] * 60)

    def test_a_refused_note_is_sent_again_after_the_wait_gitlab_names(self):
        self.first_round()
        thread = self.fake.state["findings"][0]["threadId"]
        self.fake.limit("reply", retry_after=60)
        self.sleeps.clear()

        self.adapter().reply(thread, "Recorded.")

        self.assertEqual((self.fake.writes[3:], self.sleeps), (["reply", "reply"], [60]))

    def test_developer_and_above_may_rule(self):
        self.fake.permissions = {"owner": 50, "maintainer": 40, "developer": 30, "security": 25, "reporter": 20,
                                 "planner": 15, "guest": 10, "minimal": 5}
        self.first_round()
        adapter = self.adapter()
        _, cursor = adapter.replies(None)
        for user in (*self.fake.permissions, "stranger"):
            self.fake.reply_as(user, "F1", "accept")

        replies, _ = adapter.replies(cursor)

        self.assertEqual({reply["author"]: reply["permission"] for reply in replies}, {
            "owner": "write", "maintainer": "write", "developer": "write", "security": "read", "reporter": "read",
            "planner": "read", "guest": "read", "minimal": "none", "stranger": "none"})

    def test_a_token_bot_is_a_bot_even_as_a_developer(self):
        self.fake.permissions["project_42_bot_a1b2c3"] = 30
        self.first_round()
        adapter = self.adapter()
        _, cursor = adapter.replies(None)
        self.fake.reply_as("project_42_bot_a1b2c3", "F1", "accept")

        (reply,), _ = adapter.replies(cursor)

        self.assertEqual((reply["bot"], reply["permission"]), (True, "none"))

    def test_a_thread_that_gitlab_resolved_after_a_push_is_no_reply_and_no_ruling(self):
        self.first_round()
        adapter = self.adapter()
        _, cursor = adapter.replies(None)
        self.fake.outdate("F1", by="alice")  # alice may rule, and GitLab writes its note under her name

        replies, after = adapter.replies(cursor)

        self.assertEqual((replies, after), ([], cursor))
        thread = [comment for comment in adapter.comments() if comment["thread"]]
        self.assertEqual([(comment["author"], set(comment)) for comment in thread], [(self.fake.bot, NEUTRAL_KEYS)])
        self.assertEqual(publish.read(self.adapter())["reasons"], [])
        self.assertEqual(adapter.resolved(), [])  # nothing tells it from a person's resolve, so it is not reported


class EditorTest(GitLabCase):
    def test_the_bots_own_edit_is_not_an_edit_by_someone_else(self):
        self.first_round(finding(line="22", severity="M"))
        self.push(**{"src/app.py": numbered(20) + ADDED + "print(add(1, 2))\n"})
        self.round("r2", replay=later("F1"))  # the second write is an edit, by the bot

        start = publish.read(self.adapter())

        self.assertEqual((start["reasons"], start["state"]["revision"]), ([], 2))

    def test_an_editor_that_gitlab_does_not_report_stops_the_round(self):
        self.first_round()
        self.fake.find_note = lambda number: None  # GraphQL answers `note: null`

        with self.assertRaisesRegex(forge.ForgeError, "GitLab sent a note's editor that the driver cannot read"):
            publish.read(self.adapter())


class StatusTest(GitLabCase):
    def test_a_pending_status_that_is_pending_already_is_left_as_it_is(self):
        head = self.push(**{"src/app.py": numbered(21)})
        adapter = self.adapter()
        adapter.set_status(head, "pending", "pending: a review round is running")

        adapter.set_status(head, "pending", "pending: a review round is running")  # GitLab refuses this one

        self.assertEqual(self.fake.statuses, [(head, "pending", "pending: a review round is running")])
        adapter.set_status(head, "pass", "pass: 0 blocking, 0 non-blocking open")
        self.assertEqual(self.fake.statuses[-1][1], "passing")

    def test_the_status_description_is_cut_to_what_gitlab_takes(self):
        self.push(**{"src/app.py": numbered(21)})

        self.adapter().set_status(self.fake.head, "blocked", "blocked: " + "F1 H, " * 60)

        description = self.fake.status_posts[-1]["description"]
        self.assertEqual((len(description), description[-1]), (255, "…"))


class ForbiddenTest(GitLabCase):
    def test_the_fake_reports_every_gitlab_way_to_approve_resolve_request_changes_or_merge(self):
        mr = f"{self.fake.api}/projects/acme%2Fwidgets/merge_requests/7"
        thread = "0" * 40
        calls = [
            ("POST", f"{mr}/approve", None),
            ("POST", f"{mr}/unapprove", None),
            ("PUT", f"{mr}/merge", None),
            ("PUT", f"{mr}/discussions/{thread}", {"resolved": True}),
            ("PUT", f"{mr}/discussions/{thread}/notes/1", {"resolved": True}),
            ("POST", f"{mr}/draft_notes", {"note": "x", "resolve_discussion": True}),
            ("POST", f"{mr}/draft_notes/bulk_publish", {"reviewer_state": "requested_changes"}),
            ("POST", f"{mr}/draft_notes/bulk_publish", {"reviewer_state": "approved"}),
            ("POST", f"{self.fake.api[:-3]}/graphql", {"query": "mutation { mergeRequestSetDraft }"}),
        ]
        client = forge.Client(sleep=self.sleep, clock=lambda: self.time)

        for method, url, body in calls:
            client.request(method, url, {"Authorization": f"Bearer {self.fake.token}"}, body)

        self.assertEqual(len(self.fake.forbidden), len(calls))
        self.fake.requests.clear()  # these requests are the test's own, not the adapter's
        self.fake.unexpected.clear()


class CredentialTest(GitLabCase):
    TOKEN = {"kind": "token", "token": "env:LAND_TEST_FORGE_TOKEN"}

    def connect(self, found, url=None, **settings):
        return forge.connect(url or self.fake.url, {"gitlab": {"apiUrl": self.fake.api, "credential": found, **settings}})

    def test_a_secret_written_in_the_config_is_refused_and_not_shown(self):
        with self.assertRaisesRegex(Stop, "must be env:<NAME>, file:<path>, or keychain:<name>") as raised:
            self.connect({"kind": "token", "token": self.fake.token})

        self.assertNotIn(self.fake.token, str(raised.exception))

    def test_the_credential_is_sent_only_where_the_config_and_the_url_agree(self):
        cases = {
            "another host": ({"url": "https://example.com/acme/widgets/-/merge_requests/7"}, "forge.gitlab.host is gitlab.com"),
            "http": ({"url": "http://gitlab.com/acme/widgets/-/merge_requests/7"}, "not a pull request the driver knows"),
            "credentials in the URL": ({"url": "https://user:secret@gitlab.com/acme/widgets/-/merge_requests/7"}, "not a pull request"),
            "not a merge request": ({"url": "https://gitlab.com/acme/widgets/-/issues/7"}, "not a pull request"),
            "a path that climbs": ({"url": "https://gitlab.com/acme/../-/merge_requests/7"}, "not a merge request"),
            "an API over http": ({"apiUrl": "http://gitlab.example.com/api/v4"}, "forge.gitlab.apiUrl must be an https URL"),
            "an unknown key": ({"identity": "someone"}, "forge.gitlab takes only"),
            "a GitHub App": ({"credential": {"kind": "github-app", "appId": 1, "privateKey": "env:X"}}, "forge.gitlab.credential must be"),
        }
        with mock.patch.dict(os.environ, self.fake.env):
            for name, (settings, message) in cases.items():
                with self.subTest(case=name), self.assertRaisesRegex(Stop, message) as raised:
                    self.connect(settings.pop("credential", self.TOKEN), **settings)
                self.assertNotIn("secret", str(raised.exception))
        self.assertEqual(self.fake.requests, [])

    def test_git_auth_sends_the_token_to_a_project_of_this_host_only(self):
        with mock.patch.dict(os.environ, self.fake.env):
            adapter = self.connect(self.TOKEN)

        token = base64.b64encode(f"oauth2:{self.fake.token}".encode()).decode()
        self.assertEqual(adapter.git_auth("https://gitlab.com/group/sub/specs.git"), f"Authorization: Basic {token}")
        self.assertIsNone(adapter.git_auth("https://github.com/group/specs"))

    def test_a_self_managed_host_and_a_subgroup_get_their_own_api_urls(self):
        with mock.patch.dict(os.environ, self.fake.env):
            adapter = forge.connect("https://gitlab.example.com/acme/tools/widgets/-/merge_requests/7", {"gitlab": {
                "host": "gitlab.example.com", "credential": self.TOKEN}})

        self.assertEqual((adapter.api + adapter.mr, adapter.graphql), (
            "https://gitlab.example.com/api/v4/projects/acme%2Ftools%2Fwidgets/merge_requests/7",
            "https://gitlab.example.com/api/graphql"))


if __name__ == "__main__":
    unittest.main()
