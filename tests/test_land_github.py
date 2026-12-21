"""Verify what only the GitHub adapter of daedalus-land has, against the fake GitHub server.

Covered here: the GitHub App credential, the credential references, the bot login that GraphQL reports,
the fallback for a review GitHub refuses, pagination, where the credential may be sent, and one round posted
by the driver CLI itself. The suites that every forge shares are in `test_land_forge.py`.
"""
import base64
import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

from land_fixtures import GIT_ENV, DRIVER, core_report, finding, numbered, rechecked, recorded
from land_forge_fakes import FakeGitHub
from test_land_forge import ADDED, ForgeCase

from daedalus_land import credential, forge, publish
from daedalus_land.gitio import Stop

UNCHANGED = "docs/agents/quality-gate.yml"  # on the base branch, and not in the PR's diff

FAKE_CLAUDE = """\
#!/usr/bin/env python3
import json, os
from pathlib import Path

Path(os.environ["FAKE_CLAUDE_ENV"]).write_text(json.dumps(dict(os.environ)))
report = {"version": 1, "status": "reviewed", "verification": {"status": "COMPLETE", "reasons": []},
          "findings": [], "lenses": {"run": [], "skipped": []}}
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": json.dumps(report),
                  "total_cost_usd": 0.5, "permission_denials": []}))
"""


class GitHubCase(ForgeCase):
    FAKE = FakeGitHub


class CommandLineTest(GitHubCase):
    """One round posted by the driver itself. Its writes wait a real second each, so these tests are few."""

    def test_a_round_on_a_pr_url_posts_and_sets_the_status(self):
        head = self.push(**{"src/app.py": numbered(20) + ADDED})

        done = self.land(replay=[recorded(core_report(finding(line="22")))])

        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.fake.writes, ["status", "block", "state", "status"])
        self.assertEqual(self.fake.statuses, [(head, "pending", "pending: a review round is running"),
                                              (head, "failing", "blocked: 1 blocking (F1 H)")])
        self.assertEqual(self.fake.status_posts[-1]["context"], "daedalus-land")
        self.assertIn(self.fake.url + "#issuecomment-", self.fake.status_posts[-1]["target_url"])
        self.assertIn("Round 1 (full): blocked: 1 blocking (F1 H)", done.stdout)
        self.assertIn(f"Posted to {self.fake.url}#issuecomment-", done.stdout)
        self.assertNotIn(self.fake.token, done.stdout + done.stderr)

    def test_a_round_that_is_not_posted_exits_with_status_1(self):
        self.push(**{"src/app.py": numbered(21)})
        self.fake.state_from(self.fake.bot, {"version": 1, "revision": 1, "identity": self.fake.bot})
        self.fake.edit_state(by="mallory")

        done = self.land()

        self.assertEqual(done.returncode, 1)
        self.assertIn("land.py: round 1 was not posted: state edited by mallory", done.stderr)
        self.assertEqual(self.fake.writes, ["status", "status"])
        self.assertEqual(self.fake.statuses[-1][1:], ("failing", "incomplete: state edited by mallory"))

    @unittest.skipUnless(os.name == "posix", "the fake claude executable needs POSIX exec bits")
    def test_the_model_session_never_sees_a_forge_credential(self):
        self.push(**{"src/app.py": numbered(21)})
        claude = self.tmp / "claude"
        claude.write_text(FAKE_CLAUDE, encoding="utf-8")
        claude.chmod(0o755)
        seen = self.tmp / "session-env.json"
        env = {**GIT_ENV, **self.fake.env, "GH_TOKEN": "ambient-" + self.fake.token, "GITHUB_TOKEN": "ambient-2",
               "DAEDALUS_LAND_CLAUDE": str(claude), "FAKE_CLAUDE_ENV": str(seen)}

        done = subprocess.run([sys.executable, "-B", str(DRIVER), self.fake.url, "--dry-run", str(self.out("r1")), "--path", "skill"],
                              cwd=self.repo.root, env=env, capture_output=True, text=True)

        self.assertEqual(done.returncode, 0, done.stderr)
        session = json.loads(seen.read_text(encoding="utf-8"))
        self.assertEqual([name for name in session if name in (*self.fake.env, "GH_TOKEN", "GITHUB_TOKEN")], [])
        self.assertNotIn(self.fake.token, json.dumps(session))

    @unittest.skipUnless(os.name == "posix", "the fake claude executable needs POSIX exec bits")
    def test_the_model_session_of_the_review_phase_never_sees_the_read_credential(self):
        self.push(**{"src/app.py": numbered(21)})
        claude = self.tmp / "claude"
        claude.write_text(FAKE_CLAUDE, encoding="utf-8")
        claude.chmod(0o755)
        seen, token = self.tmp / "session-env.json", self.fake.reader("ci-reader")
        env = {**GIT_ENV, "LAND_TEST_READ_TOKEN": token, "DAEDALUS_LAND_CLAUDE": str(claude), "FAKE_CLAUDE_ENV": str(seen)}

        done = subprocess.run([sys.executable, "-B", str(DRIVER), self.fake.url, "--phase", "review", "--path", "skill",
                               "--dry-run", str(self.out("r1")), "--read-credential", "env:LAND_TEST_READ_TOKEN",
                               "--bot", self.fake.bot], cwd=self.repo.root, env=env, capture_output=True, text=True)

        self.assertEqual(done.returncode, 0, done.stderr)
        session = json.loads(seen.read_text(encoding="utf-8"))
        self.assertNotIn("LAND_TEST_READ_TOKEN", session)
        self.assertNotIn(token, json.dumps(session))


class PostingTest(GitHubCase):
    def test_a_review_that_github_refuses_goes_again_with_every_comment_on_its_file(self):
        self.push(**{"src/app.py": numbered(20) + ADDED})
        self.review("r1", replay=[recorded(core_report(finding(line="22"), finding(line="21", severity="M")))])
        self.fake.fail("block", status=422)

        self.publish("r1")

        self.assertEqual(self.fake.writes, ["block", "block", "comment", "comment", "state", "status"])
        block, = self.fake.blocks
        self.assertEqual([(c["level"], c["line"]) for c in block["comments"]], [("file", None), ("file", None)])
        self.assertIn("Line 22 is outside the PR's diff", block["comments"][0]["body"])
        self.assertEqual([f["commentId"] is not None for f in self.fake.state["findings"]], [True, True])

    def test_a_finding_on_a_file_keeps_its_line_when_it_is_adopted(self):
        self.push(**{"src/app.py": numbered(20) + ADDED})
        self.round("r1", replay=[recorded(core_report(finding(line="2-3", code="line 2\nline 3")))])
        self.fake.delete_state()

        still = rechecked("F1", line="2-3", code="line 2\nline 3")
        self.round("r2", replay=[recorded(core_report(recheck=[still]))])

        adopted, = self.fake.state["findings"]
        self.assertEqual((adopted["line"], adopted["code"], adopted["claim"]),
                         ("2-3", "line 2\nline 3", "The operands are swapped."))

    def test_a_finding_on_a_file_the_pr_does_not_change_is_a_comment_on_the_pr(self):
        head = self.push(**{"src/app.py": numbered(20) + ADDED})
        self.review("r1", replay=[recorded(core_report(finding(line="22"), finding(file=UNCHANGED, line="1-2")))])

        self.publish("r1")

        self.assertEqual(self.fake.writes, ["block", "note", "state", "status"])
        block, = self.fake.blocks
        self.assertEqual([c["path"] for c in block["comments"]], ["src/app.py"])
        on_pr, = [n for n in self.fake.notes if "<!-- daedalus-land:F2 -->" in n["body"]]
        self.assertTrue(on_pr["body"].endswith(
            f"_[`{UNCHANGED}` lines 1-2](https://github.com/acme/widgets/blob/{head}/{UNCHANGED}#L1-L2) "
            "are outside the PR's files, so this comment is on the pull request._"))
        f2 = self.fake.state["findings"][1]
        self.assertEqual((f2["commentId"], f2["threadId"]), (f"issues/comments/{on_pr['id']}", None))

    def test_a_finding_on_the_pr_is_adopted_with_its_file_and_lines(self):
        self.push(**{"src/app.py": numbered(20) + ADDED})
        code = "\n".join((self.repo.root / UNCHANGED).read_text(encoding="utf-8").split("\n")[:2])
        self.round("r1", replay=[recorded(core_report(finding(file=UNCHANGED, line="1-2", code=code)))])
        self.fake.delete_state()

        still = rechecked("F1", file=UNCHANGED, line="1-2", code=code)
        self.round("r2", replay=[recorded(core_report(recheck=[still]))])

        adopted, = self.fake.state["findings"]
        self.assertEqual((adopted["file"], adopted["line"], adopted["code"], adopted["threadId"]),
                         (UNCHANGED, "1-2", code, None))
        self.assertEqual(sum("<!-- daedalus-land:F1 -->" in n["body"] for n in self.fake.notes), 1)

    def test_comments_are_read_across_pages(self):
        self.fake.page_size = 1
        self.push(**{"src/app.py": numbered(20) + ADDED})
        self.round("r1", replay=[recorded(core_report(finding(line="22"), finding(line="21"), finding(line="2")))])
        self.fake.delete_state()

        still = [rechecked(name) for name in ("F1", "F2", "F3")]
        self.round("r2", replay=[recorded(core_report(finding(line="22", severity="L"), recheck=still)),
                                 recorded({"matches": []}, cost=0.01)])

        self.assertEqual([f["id"] for f in self.fake.state["findings"]], ["F1", "F2", "F3", "F4"])

    def test_the_status_description_is_cut_to_what_github_takes(self):
        self.push(**{"src/app.py": numbered(21)})

        self.adapter().set_status(self.fake.head, "blocked", "blocked: " + "F1 H, " * 40)

        description = self.fake.status_posts[-1]["description"]
        self.assertEqual((len(description), description[-1]), (140, "…"))

    def test_a_failed_read_is_sent_again_and_a_redirect_is_never_followed(self):
        self.fake.failures.append({"kind": None, "status": 502, "times": 2, "headers": {}})

        self.assertEqual(self.adapter().identity(), self.fake.bot)
        self.assertEqual(self.sleeps, [1, 2])

        elsewhere = FakeGitHub()
        self.addCleanup(elsewhere.close)
        self.fake.failures.append({"kind": None, "status": 302, "times": 1, "headers": {"Location": elsewhere.api + "/user"}})
        with self.assertRaisesRegex(forge.ForgeError, "GET /user: HTTP 302"):
            self.adapter().identity()
        self.assertEqual(elsewhere.requests, [])


class EditorTest(GitHubCase):
    """GraphQL may name a bot without the `[bot]` that REST gives it."""

    def setUp(self):
        super().setUp()
        self.fake.bot = "land-app[bot]"
        self.fake.bot_type = "Bot"
        self.fake.logins = {self.fake.token: self.fake.bot}
        self.fake.graphql_bot_suffix = False
        self.push(**{"src/app.py": numbered(21)})

    def adapter(self):
        adapter = super().adapter()
        adapter.login = self.fake.bot  # a plain token cannot ask who a bot is; the App tests cover that call
        return adapter

    def test_the_bots_own_edit_is_not_an_edit_by_someone_else(self):
        publish.publish(self.adapter(), self.directory(1))
        publish.publish(self.adapter(), self.directory(2))  # the second write is an edit, by the bot

        start = publish.read(self.adapter())

        self.assertEqual((start["reasons"], start["state"]["revision"]), ([], 2))

    def test_a_user_named_like_the_bot_without_the_suffix_is_someone_else(self):
        publish.publish(self.adapter(), self.directory(1))
        self.fake.edit_state(by="land-app")

        self.assertEqual(publish.read(self.adapter())["reasons"], ["state edited by land-app"])

    def directory(self, revision):
        """A dry-run directory of a round with no finding, as the driver writes it."""
        head = self.fake.head
        gate = {"state": "pass", "head": head, "summary": "pass: 0 blocking, 0 non-blocking open", "blocking": [], "reasons": [],
                "details": []}
        rounds = [{"n": n, "head": head, "kind": "full" if n == 1 else "skipped", "complete": True, "posted": [],
                   "outside": {"known": 0, "held": 0, "new": 0}, "cost": 0.0, "models": {}} for n in range(1, revision + 1)]
        state = {"version": 1, "revision": revision, "lastReviewedSha": head, "nextFindingNumber": 1,
                 "identity": self.fake.bot, "gate": {"state": "pass", "head": head}, "rounds": rounds, "findings": [],
                 "held": [], "rulings": [], "replyCursor": None}
        files = {"payload": {"version": 1, "round": revision, "head": head, "block": None, "replies": []}, "state": state,
                 "gate": gate, "round": {"notes": []}}
        out = self.out(f"r{revision}")
        out.mkdir(parents=True)
        for name, value in files.items():
            (out / f"{name}.json").write_text(json.dumps(value), encoding="utf-8")
        return out


@unittest.skipUnless(shutil.which("openssl"), "a GitHub App signs its token request with openssl")
class GitHubAppTest(GitHubCase):
    def setUp(self):
        super().setUp()
        # A throwaway key, made for this test and never stored.
        self.key = self.tmp / "app-key.pem"
        subprocess.run(["openssl", "genrsa", "-out", str(self.key), "2048"], check=True, capture_output=True)
        public = self.tmp / "app-key.pub"
        subprocess.run(["openssl", "rsa", "-in", str(self.key), "-pubout", "-out", str(public)], check=True, capture_output=True)
        self.fake.bot, self.fake.bot_type = "land-app[bot]", "Bot"
        self.fake.logins = {self.fake.token: self.fake.bot}
        self.fake.app = {"slug": "land-app", "id": 4242, "public_key_path": public, "minted": []}
        self.settings = {"github": {"apiUrl": self.fake.api, "credential": {
            "kind": "github-app", "appId": 4242, "privateKey": f"file:{self.key}"}}}

    def adapter(self):
        return forge.connect(self.fake.url, self.settings, forge.Client(sleep=self.sleep, clock=lambda: self.time))

    def test_an_app_signs_for_an_installation_token_of_this_repository_and_posts_as_its_bot(self):
        self.repo = self.fixture("app", {"forge": self.settings})
        self.push(**{"src/app.py": numbered(20) + ADDED})

        first = self.round("r1", replay=[recorded(core_report(finding(line="22")))])

        self.assertTrue(first.outcome["posted"])
        self.assertEqual(self.fake.state["identity"], "land-app[bot]")
        self.assertEqual(self.fake.app["minted"][0], {"repositories": ["widgets"]})
        signed = [r for r in self.fake.requests if r["path"].startswith("/app") or r["path"].endswith("/installation")]
        self.assertTrue(all(r["auth"].count(".") == 2 for r in signed), "the App's own calls carry the signed token")
        posts = [r for r in self.fake.requests if r["kind"]]
        self.assertEqual({r["auth"] for r in posts}, {f"Bearer {self.fake.token}"})
        self.assertNotIn("/user", [r["path"] for r in self.fake.requests])

    def test_git_auth_reaches_another_owner_only_when_the_person_running_the_driver_names_it(self):
        adapter = self.adapter()

        with mock.patch.dict(os.environ, {"DAEDALUS_LAND_SPEC_OWNERS": ""}):
            self.assertIsNone(adapter.git_auth("https://github.com/other-org/specs"))
        self.assertEqual(self.fake.app["minted"], [], "the repo's config alone cannot reach another owner")

        with mock.patch.dict(os.environ, {"DAEDALUS_LAND_SPEC_OWNERS": "someone, Other-Org"}):
            header = adapter.git_auth("https://github.com/other-org/specs.git")

        self.assertEqual(self.fake.app["minted"][-1], {"repositories": ["specs"], "permissions": {"contents": "read"}})
        token = base64.b64encode(f"x-access-token:{self.fake.token}".encode()).decode()
        self.assertEqual(header, f"Authorization: Basic {token}")
        self.assertIsNone(adapter.git_auth("https://gitlab.com/other-org/specs"), "another host gets no credential")
        self.assertIsNone(adapter.git_auth("https://github.com/other-org/../specs"))

    def test_a_token_signed_with_another_key_is_refused_and_the_key_is_not_shown(self):
        other = self.tmp / "other.pem"
        subprocess.run(["openssl", "genrsa", "-out", str(other), "2048"], check=True, capture_output=True)
        self.settings["github"]["credential"]["privateKey"] = f"file:{other}"

        with self.assertRaises(forge.ForgeError) as raised:
            self.adapter().identity()

        self.assertIn("HTTP 401", str(raised.exception))
        self.assertNotIn(other.read_text(encoding="utf-8").splitlines()[1], str(raised.exception))

    def test_a_private_key_that_is_not_a_key_stops_the_round(self):
        self.key.write_text("not a key\n", encoding="utf-8")

        with self.assertRaisesRegex(Stop, "openssl could not sign with the GitHub App's private key") as raised:
            self.adapter().identity()

        self.assertNotIn("not a key", str(raised.exception))
        self.assertEqual(self.fake.requests, [])


class CredentialTest(GitHubCase):
    def connect(self, found, url=None, **settings):
        return forge.connect(url or self.fake.url, {"github": {"apiUrl": self.fake.api, "credential": found, **settings}})

    def test_a_secret_written_in_the_config_is_refused_and_not_shown(self):
        with self.assertRaisesRegex(Stop, "must be env:<NAME>, file:<path>, or keychain:<name>") as raised:
            self.connect({"kind": "token", "token": self.fake.token})

        self.assertNotIn(self.fake.token, str(raised.exception))

    def test_a_reference_that_resolves_to_nothing_stops_the_round(self):
        empty = self.tmp / "empty"
        empty.write_text("\n", encoding="utf-8")
        cases = {
            "env:LAND_TEST_UNSET": "the environment variable LAND_TEST_UNSET is not set",
            f"file:{self.tmp / 'missing'}": "cannot read",
            f"file:{empty}": "is empty",
        }
        for reference, message in cases.items():
            with self.subTest(reference=reference), self.assertRaisesRegex(Stop, message):
                self.connect({"kind": "token", "token": reference})

    def test_a_token_is_read_from_a_file(self):
        secret = self.tmp / "token"
        secret.write_text(self.fake.token + "\n", encoding="utf-8")

        self.assertEqual(self.connect({"kind": "token", "token": f"file:{secret}"}).identity(), self.fake.bot)

    def test_a_keychain_reference_works_on_macos_only(self):
        with mock.patch.object(credential.sys, "platform", "linux"), \
                self.assertRaisesRegex(Stop, "a keychain: reference works on macOS only"):
            self.connect({"kind": "token", "token": "keychain:daedalus-land-test"})

    def test_the_credential_is_sent_only_where_the_config_and_the_url_agree(self):
        token = {"kind": "token", "token": "env:LAND_TEST_FORGE_TOKEN"}
        cases = {
            "another host": ({"url": "https://example.com/acme/widgets/pull/7"}, "forge.github.host is github.com"),
            "http": ({"url": "http://github.com/acme/widgets/pull/7"}, "not a pull request the driver knows"),
            "credentials in the URL": ({"url": "https://user:secret@github.com/acme/widgets/pull/7"}, "not a pull request"),
            "not a pull request": ({"url": "https://github.com/acme/widgets/issues/7"}, "not a pull request"),
            "an API over http": ({"apiUrl": "http://api.example.com"}, "forge.github.apiUrl must be an https URL"),
            "an API URL with credentials": ({"apiUrl": "https://user:secret@api.example.com"}, "forge.github.apiUrl must be"),
            "an unknown key": ({"identity": "someone"}, "forge.github takes only"),
            "an unknown credential kind": ({"credential": {"kind": "oauth"}}, "forge.github.credential must be"),
        }
        with mock.patch.dict(os.environ, self.fake.env):
            for name, (settings, message) in cases.items():
                with self.subTest(case=name), self.assertRaisesRegex(Stop, message) as raised:
                    self.connect(settings.pop("credential", token), **settings)
                self.assertNotIn("secret", str(raised.exception))
        self.assertEqual(self.fake.requests, [])

    def test_an_enterprise_host_gets_its_own_api_urls(self):
        with mock.patch.dict(os.environ, self.fake.env):
            adapter = forge.connect("https://github.example.com/acme/widgets/pull/7", {"github": {
                "host": "github.example.com", "credential": {"kind": "token", "token": "env:LAND_TEST_FORGE_TOKEN"}}})

        self.assertEqual((adapter.api, adapter.graphql),
                         ("https://github.example.com/api/v3", "https://github.example.com/api/graphql"))


if __name__ == "__main__":
    unittest.main()
