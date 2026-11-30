"""Fake forge servers for the daedalus-land tests: one pull request, served on localhost.

The shared suites in `test_land_forge.py` run against every fake in FAKES, so a fake of another forge
offers the same neutral surface as FakeGitHub:

    url, settings, env, token     the PR URL, the `forge` config that reaches the fake, and the credential
    reader(login)                 a second credential, of another identity, as a CI job's read-only token is
    push(repo, force)             the PR head and the PR diff become those of the fixture repo; a forced
                                  push leaves the PR with that one commit
    blocks                        the round blocks posted: {"body", "head", "comments": [{"path", "line",
                                  "startLine", "level": "line" | "file", "body"}]}
    state_body, state             the state comment's body, and the state decoded from it (None without one)
    statuses                      [(sha, "pending" | "passing" | "failing", description)]
    writes                        the kind of every write request, in order: "status", "block", "comment",
                                  "state", "edit", "reply", "note"
    FILE_ROUND_WRITES             the writes that post a block with one comment on a line and one on a file
    forbidden                     every request to a resolve, approve, request-changes, or merge endpoint
    finding_body(id)              the current body of the comment that carries a finding's marker
    fail(kind, status, times)     the next write requests of that kind fail
    limit(kind, retry_after)      the next write request of that kind is rate limited once
    edit_state(by), delete_state(), advance_state(), garble_state(), corrupt_state()
    post_as(user, body), reply_as(user, finding_id, body), state_from(user, state)
    replies_in(finding_id)        the replies in a finding's thread, oldest first: [(author, body)]
    resolve(finding_id)           a person resolves the finding's thread
    edit(comment, body), delete(comment)   a person edits or deletes what `post_as` or `reply_as` returned
    close()
"""
import base64
import gzip
import hashlib
import http.server
import json
import re
import subprocess
import tempfile
import threading
import time
import urllib.parse

STATE = re.compile(r"<!-- daedalus-land:state v1 (\S+) -->")
FINDING = re.compile(r"<!-- daedalus-land:(F\d+) -->")
HUNK = re.compile(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def encode_state(state):
    data = json.dumps(state, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return f"<!-- daedalus-land:state v1 {base64.b64encode(gzip.compress(data, mtime=0)).decode('ascii')} -->"


def verified(jwt, public_key_path):
    """Return the claims of an RS256 JSON web token that `openssl` verifies with the public key, or None."""
    def unpadded(text):
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))

    try:
        header, claims, signature = jwt.split(".")
        if json.loads(unpadded(header)) != {"alg": "RS256", "typ": "JWT"}:
            return None
        with tempfile.NamedTemporaryFile() as file:
            file.write(unpadded(signature))
            file.flush()
            done = subprocess.run(["openssl", "dgst", "-sha256", "-verify", str(public_key_path), "-signature", file.name],
                                  input=f"{header}.{claims}".encode("ascii"), capture_output=True)
        return json.loads(unpadded(claims)) if done.returncode == 0 else None
    except ValueError:
        return None


def decode_state(body):
    marker = STATE.search(body or "")
    return json.loads(gzip.decompress(base64.b64decode(marker[1]))) if marker else None


class FakeGitHub:
    """The GitHub REST and GraphQL API of one pull request, with the checks GitHub makes on a review."""

    AMBIENT = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN")  # where other tools look for a credential
    FORBIDDEN = (r"/merge$", r"/dismissals$", r"/reviews/\d+/events$", r"/requested_reviewers$", r"/approve")
    FILE_ROUND_WRITES = ("block", "comment")  # the writes that post a block with one comment on a file
    RULINGS_HINT = ""  # what a blocked gate adds on this forge: a reply starts a round on GitHub
    BUDGET_HINT = ", or with the `budget` input of Run workflow"  # how CI raises the budget for one run

    def __init__(self, bot="land-bot", bot_type="User"):
        self.owner, self.repo, self.number = "acme", "widgets", 7
        self.url = f"https://github.com/{self.owner}/{self.repo}/pull/{self.number}"
        self.token = "fake-forge-credential-0123456789"
        self.bot, self.bot_type = bot, bot_type
        self.logins = {self.token: bot}
        self.permissions = {"alice": "admin", "bob": "write", "carol": "read"}
        self.author, self.target, self.head, self.open = "alice", "main", None, True
        self.patches = {}
        self.notes, self.inline, self.reviews, self.status_posts, self.requests = [], [], [], [], []
        self.failures, self.unexpected = [], []
        self.next_id, self.clock, self.page_size = 1000, 0, 100
        self.graphql_bot_suffix = True  # False: GraphQL names a bot actor without `[bot]`
        self.resolved = set()  # the ids of the first comments of the resolved threads
        self.app = None  # {"slug", "public_key_path"} when the credential is a GitHub App
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def respond(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                status, reply, headers = fake.handle(self.command, self.path, body, self.headers)
                data = json.dumps(reply).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = respond

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.api = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    # The neutral surface.

    @property
    def settings(self):
        return {"github": {"apiUrl": self.api, "credential": {"kind": "token", "token": "env:LAND_TEST_FORGE_TOKEN"}}}

    @property
    def env(self):
        return {"LAND_TEST_FORGE_TOKEN": self.token}

    def push(self, repo, force=False):
        self.head = repo.git("rev-parse", "HEAD")
        self.commits = [self.head] if force else [*getattr(self, "commits", []), self.head]
        self.patches = {}
        for part in re.split(r"^diff --git ", repo.git("diff", f"{self.target}...HEAD"), flags=re.M)[1:]:
            path = re.search(r"^\+\+\+ b/(.*)$", part, re.M)
            if path and "\n@@" in part:
                self.patches[path[1]] = part[part.index("\n@@") + 1:]

    @property
    def blocks(self):
        out = []
        for review in self.reviews:
            comments = [c for c in self.inline if c["pull_request_review_id"] == review["id"]]
            comments += [c for c in self.inline if c.get("_block") == review["id"]]
            out.append({"body": review["body"], "head": review["commit_id"], "comments": [{
                "path": c["path"], "line": c["line"], "startLine": c["start_line"] or c["line"],
                "level": c["subject_type"], "body": c["body"],
            } for c in comments]})
        return out

    @property
    def state_note(self):
        notes = [n for n in self.notes if n["user"]["login"] == self.bot and STATE.search(n["body"])]
        return notes[-1] if notes else None

    @property
    def state_body(self):
        return self.state_note and self.state_note["body"]

    @property
    def state(self):
        return decode_state(self.state_body)

    @property
    def statuses(self):
        names = {"pending": "pending", "success": "passing", "failure": "failing", "error": "failing"}
        return [(s["sha"], names[s["state"]], s["description"]) for s in self.status_posts]

    @property
    def writes(self):
        return [r["kind"] for r in self.requests if r["kind"]]

    @property
    def forbidden(self):
        return [f"{r['method']} {r['path']}" for r in self.requests if r["forbidden"]]

    def finding_body(self, finding_id):
        return next(c["body"] for c in self.inline if FINDING.search(c["body"]) and FINDING.search(c["body"])[1] == finding_id)

    def fail(self, kind, status=500, times=1):
        self.failures.append({"kind": kind, "status": status, "times": times, "headers": {}})

    def limit(self, kind, retry_after):
        self.failures.append({"kind": kind, "status": 429, "times": 1, "headers": {"Retry-After": str(retry_after)}})

    def edit_state(self, by):
        self.state_note["_editor"] = {"login": by, "type": "User"}

    def delete_state(self):
        self.notes.remove(self.state_note)

    def advance_state(self):
        """Another round wrote the state: its revision moves on."""
        note = self.state_note
        state = decode_state(note["body"])
        state["revision"] += 1
        note["body"] = STATE.sub(lambda _: encode_state(state), note["body"])

    def garble_state(self):
        note = self.state_note
        note["body"] = note["body"] + "\n" + STATE.search(note["body"])[0] + "\n"

    def corrupt_state(self):
        """The marker still looks like one, and what it holds is no longer compressed data."""
        note = self.state_note
        packed = base64.b64decode(STATE.search(note["body"])[1])
        broken = base64.b64encode(packed[:10] + b"\xff" * 8 + packed[10:]).decode("ascii")
        note["body"] = STATE.sub(lambda _: f"<!-- daedalus-land:state v1 {broken} -->", note["body"])

    def reader(self, login="ci-reader"):
        token = f"fake-read-only-credential-of-{login}"
        self.logins[token] = login
        return token

    def post_as(self, user, body, user_type="User"):
        return self.add_note(user, body, user_type)

    def state_from(self, user, state, user_type="User"):
        return self.add_note(user, "## PR review\n\n" + encode_state(state) + "\n", user_type)

    def top(self, finding_id):
        return next(c for c in self.inline if FINDING.search(c["body"]) and FINDING.search(c["body"])[1] == finding_id)

    def reply_as(self, user, finding_id, body, user_type="User"):
        top = self.top(finding_id)
        return self.add_inline(user, {"body": body, "path": top["path"], "in_reply_to_id": top["id"]}, user_type)

    def replies_in(self, finding_id):
        top = self.top(finding_id)
        return [(c["user"]["login"], c["body"]) for c in self.inline if c.get("in_reply_to_id") == top["id"]]

    def resolve(self, finding_id):
        self.resolved.add(self.top(finding_id)["id"])

    def edit(self, comment, body):
        comment["body"] = body

    def delete(self, comment):
        (self.inline if comment in self.inline else self.notes).remove(comment)

    # The API.

    def stamp(self):
        self.clock += 1
        return f"2026-01-01T00:{self.clock // 60:02d}:{self.clock % 60:02d}Z"

    def new_id(self):
        self.next_id += 1
        return self.next_id

    def user(self, login, user_type=None):
        return {"login": login, "type": user_type or (self.bot_type if login == self.bot else "User")}

    def add_note(self, login, body, user_type=None):
        number = self.new_id()
        note = {"id": number, "node_id": f"IC_{number}", "user": self.user(login, user_type), "body": body,
                "created_at": self.stamp(), "html_url": f"{self.url}#issuecomment-{number}", "_editor": None}
        self.notes.append(note)
        return note

    def add_inline(self, login, fields, user_type=None, review=None, block=None):
        number = self.new_id()
        comment = {
            "id": number, "node_id": f"PRRC_{number}", "user": self.user(login, user_type), "body": fields["body"],
            "path": fields["path"], "line": fields.get("line"), "original_line": fields.get("line"),
            "start_line": fields.get("start_line"), "original_start_line": fields.get("start_line"),
            "side": fields.get("side"), "subject_type": fields.get("subject_type", "line"),
            "in_reply_to_id": fields.get("in_reply_to_id"), "pull_request_review_id": review,
            "commit_id": self.head, "original_commit_id": fields.get("commit_id") or self.head,
            "created_at": self.stamp(), "html_url": f"{self.url}#discussion_r{number}", "_block": block,
        }
        if comment["in_reply_to_id"] is None:
            comment.pop("in_reply_to_id")
        self.inline.append(comment)
        return comment

    def new_lines(self, path):
        """Return the hunks of `path` in the PR diff, as sets of line numbers on the new side."""
        return [set(range(int(start), int(start) + int(count or 1))) for start, count in HUNK.findall(self.patches.get(path, ""))]

    def kind(self, method, path, body):
        if method == "GET" or path.endswith("/access_tokens"):
            return None
        if path == "/graphql":
            return None if str((body or {}).get("query", "")).lstrip().startswith("query") else "mutation"
        if "/statuses/" in path:
            return "status"
        if path.endswith("/reviews"):
            return "block"
        if path.endswith("/replies"):
            return "reply"
        if re.search(r"/issues/(\d+/comments|comments/\d+)$", path):
            return "state" if STATE.search(str((body or {}).get("body"))) else "note"
        if re.search(r"/pulls/comments/\d+$", path):
            return "edit"
        if path.endswith(f"/pulls/{self.number}/comments"):
            return "comment"
        return "other"

    def handle(self, method, target, body, headers):
        parsed = urllib.parse.urlsplit(target)
        path, query = parsed.path, dict(urllib.parse.parse_qsl(parsed.query))
        kind = self.kind(method, path, body)
        event = (body or {}).get("event") if isinstance(body, dict) else None
        forbidden = (kind == "mutation" or any(re.search(pattern, path) for pattern in self.FORBIDDEN)
                     or (path.endswith("/reviews") and method == "POST" and event != "COMMENT"))
        auth = headers.get("Authorization", "")
        record = {"method": method, "path": path, "query": query, "body": body, "kind": kind, "forbidden": forbidden,
                  "auth": auth, "agent": headers.get("User-Agent")}
        self.requests.append(record)
        for failure in self.failures:
            if failure["kind"] == kind and failure["times"] > 0:
                failure["times"] -= 1
                record["failed"] = failure["status"]
                return failure["status"], {"message": "fake failure"}, failure["headers"]
        login = self.logins.get(auth.removeprefix("Bearer "))
        if self.app and re.fullmatch(r"/app(/installations/\d+/access_tokens)?|/repos/[^/]+/[^/]+/installation", path):
            return self.app_route(method, path, body, auth)
        if not login:
            return 401, {"message": "Bad credentials"}, {}
        try:
            return self.route(method, path, query, body, login)
        except LookupError:
            self.unexpected.append(f"{method} {path}")
            return 404, {"message": "Not Found"}, {}

    def app_route(self, method, path, body, auth):
        """Answer a call that a GitHub App signs itself, once its token passes the checks GitHub makes."""
        claims = verified(auth.removeprefix("Bearer "), self.app["public_key_path"])
        if (claims is None or claims.get("iss") != str(self.app["id"]) or not claims["iat"] < time.time() < claims["exp"]
                or claims["exp"] - claims["iat"] > 660):  # 10 minutes, plus the minute by which `iat` is set back
            return 401, {"message": "A JSON web token could not be decoded"}, {}
        if path == "/app":
            return 200, {"slug": self.app["slug"], "id": self.app["id"]}, {}
        if path.endswith("/installation"):
            return 200, {"id": 55}, {}
        self.app["minted"].append(body)
        return 201, {"token": self.token, "expires_at": "2026-01-01T01:00:00Z"}, {}

    def paged(self, items, query):
        size = min(int(query.get("per_page", 30)), self.page_size)
        page = int(query.get("page", 1))
        headers = {"Link": f'<{self.api}/next?page={page + 1}>; rel="next"'} if page * size < len(items) else {}
        return 200, [self.public(item) for item in items[(page - 1) * size:page * size]], headers

    @staticmethod
    def public(item):
        return {key: value for key, value in item.items() if not key.startswith("_")}

    def route(self, method, path, query, body, login):
        repo = f"/repos/{self.owner}/{self.repo}"
        pull = f"{repo}/pulls/{self.number}"
        if (method, path) == ("GET", "/user"):
            if self.bot_type == "Bot":
                return 403, {"message": "Resource not accessible by integration"}, {}
            return 200, self.user(login), {}
        if (method, path) == ("GET", pull):
            return 200, {
                "number": self.number, "state": "open" if self.open else "closed", "draft": False,
                "user": self.user(self.author), "head": {"sha": self.head, "repo": {"full_name": f"{self.owner}/{self.repo}"}},
                "base": {"ref": self.target, "sha": "0" * 40, "repo": {"full_name": f"{self.owner}/{self.repo}"}},
            }, {}
        if (method, path) == ("GET", f"{pull}/commits"):
            return self.paged([{"sha": sha} for sha in self.commits], query)
        if (method, path) == ("GET", f"{pull}/files"):
            return self.paged([{"filename": name, "patch": patch} for name, patch in self.patches.items()], query)
        if path == f"{repo}/issues/{self.number}/comments":
            if method == "GET":
                return self.paged(self.notes, query)
            if method == "POST":
                if len(body["body"]) > 65536:
                    return 422, {"message": "Body is too long (maximum is 65536 characters)"}, {}
                return 201, self.public(self.add_note(login, body["body"])), {}
        match = re.fullmatch(rf"{repo}/issues/comments/(\d+)", path)
        if match:
            note = next((n for n in self.notes if n["id"] == int(match[1])), None)
            if not note:
                return 404, {"message": "Not Found"}, {}
            if method == "PATCH":
                note["body"], note["_editor"] = body["body"], self.user(login)
            return 200, self.public(note), {}
        if path == f"{pull}/comments":
            if method == "GET":
                return self.paged(self.inline, query)
            if method == "POST":
                if body.get("subject_type") != "file" or body["path"] not in self.patches:
                    return 422, {"message": "Validation Failed"}, {}
                block = self.reviews[-1]["id"] if self.reviews else None
                return 201, self.public(self.add_inline(login, body, block=block)), {}
        match = re.fullmatch(rf"{repo}/pulls/comments/(\d+)", path)
        if match:
            comment = next((c for c in self.inline if c["id"] == int(match[1])), None)
            if not comment:
                return 404, {"message": "Not Found"}, {}
            if method == "PATCH":
                comment["body"] = body["body"]
            return 200, self.public(comment), {}
        match = re.fullmatch(rf"{pull}/comments/(\d+)/replies", path)
        if match and method == "POST":
            top = next((c for c in self.inline if c["id"] == int(match[1]) and "in_reply_to_id" not in c), None)
            if not top:
                return 404, {"message": "Not Found"}, {}
            reply = self.add_inline(login, {"body": body["body"], "path": top["path"], "in_reply_to_id": top["id"]})
            return 201, self.public(reply), {}
        if (method, path) == ("POST", f"{pull}/reviews"):
            return self.review(login, body)
        match = re.fullmatch(rf"{pull}/reviews/(\d+)/comments", path)
        if match and method == "GET":
            return self.paged([c for c in self.inline if c["pull_request_review_id"] == int(match[1])], query)
        match = re.fullmatch(rf"{repo}/statuses/([0-9a-f]{{40}})", path)
        if match and method == "POST":
            self.status_posts.append({"sha": match[1], **body})
            return 201, {"id": self.new_id(), **body}, {}
        match = re.fullmatch(rf"{repo}/collaborators/([^/]+)/permission", path)
        if match and method == "GET":
            user = urllib.parse.unquote(match[1])
            if user not in self.permissions:
                return 404, {"message": "Not Found"}, {}
            return 200, {"permission": self.permissions[user], "user": self.user(user)}, {}
        if (method, path) == ("POST", "/graphql") and "reviewThreads" in body["query"]:
            given = body["variables"]
            if (given["owner"], given["repo"], given["number"]) != (self.owner, self.repo, self.number):
                return 200, {"data": {"repository": None}}, {}
            # Two threads a page, so a test with three threads reads two pages.
            tops = [c for c in self.inline if "in_reply_to_id" not in c]
            start = int(given.get("after") or 0)
            nodes = [{"isResolved": c["id"] in self.resolved, "comments": {"nodes": [{"databaseId": c["id"]}]}}
                     for c in tops[start:start + 2]]
            more = start + 2 < len(tops)
            threads = {"pageInfo": {"hasNextPage": more, "endCursor": str(start + 2) if more else None}, "nodes": nodes}
            return 200, {"data": {"repository": {"pullRequest": {"reviewThreads": threads}}}}, {}
        if (method, path) == ("POST", "/graphql"):
            note = next((n for n in self.notes if n["node_id"] == body["variables"]["id"]), None)
            editor = note and note["_editor"]
            if editor:
                bot = editor["type"] == "Bot"
                login = editor["login"] if self.graphql_bot_suffix else editor["login"].removesuffix("[bot]")
                editor = {"__typename": "Bot" if bot else "User", "login": login}
            return 200, {"data": {"node": {"editor": editor} if note else None}}, {}
        raise LookupError(path)

    def review(self, login, body):
        """Post a review the way GitHub does: it takes every comment, or none."""
        if body.get("event") is None or not body.get("body"):
            return 422, {"message": "Validation Failed"}, {}
        for comment in body.get("comments") or []:
            lines = set(range(comment.get("start_line") or comment["line"], comment["line"] + 1))
            inside = any(lines <= hunk for hunk in self.new_lines(comment["path"]))
            if "subject_type" in comment or comment.get("side") != "RIGHT" or not inside:
                return 422, {"message": "Unprocessable Entity"}, {}
        review = {"id": self.new_id(), "user": self.user(login), "body": body["body"], "state": "COMMENTED",
                  "commit_id": body.get("commit_id") or self.head, "event": body["event"]}
        self.reviews.append(review)
        for comment in body.get("comments") or []:
            self.add_inline(login, {**comment, "commit_id": review["commit_id"]}, review=review["id"])
        return 200, review, {}


class FakeGitLab(FakeGitHub):
    """The GitLab REST and GraphQL API of one merge request, with the checks GitLab makes on a draft note.

    It keeps FakeGitHub's server, request log, and failure injection. Every route and every stored shape is
    GitLab's. Only its author sees a draft note, so `writes` leaves the draft requests out: the
    `bulk_publish` that posts them is the "block". A draft that is still pending counts as `forbidden`, so
    no test can end with one. GitLab-only surface: `drafts`, `versions`, `outdate(finding_id, by)`, and
    `now`, a clock with which the fake enforces GitLab.com's limit of 60 notes a minute.
    """

    AMBIENT = ("GITLAB_TOKEN", "GITLAB_ACCESS_TOKEN", "CI_JOB_TOKEN")
    FORBIDDEN = (r"/merge$", r"/(un)?approve$", r"/approvals$", r"/reset_approvals$")
    FILE_ROUND_WRITES = ("block",)
    RULINGS_HINT = "; on GitLab, a ruling or a dispute in a reply takes effect at the next push or manual pipeline run"
    BUDGET_HINT = ", or with the pipeline variable `DAEDALUS_LAND_BUDGET`"
    NOTES_PER_MINUTE = 60

    def __init__(self, bot="land-bot"):
        super().__init__(bot)
        self.project = "acme/widgets"
        self.url = f"https://gitlab.com/{self.project}/-/merge_requests/{self.number}"
        self.api += "/api/v4"
        self.permissions = {"alice": 50, "bob": 30, "carol": 20}  # Owner, Developer, Reporter
        self.user_ids, self.bots = {}, set()
        self.threads, self.drafts, self.versions, self.published = [], [], [], []
        self.now, self.note_times = None, []

    # The neutral surface.

    @property
    def settings(self):
        return {"gitlab": {"apiUrl": self.api, "credential": {"kind": "token", "token": "env:LAND_TEST_FORGE_TOKEN"}}}

    def push(self, repo, force=False):
        super().push(repo, force)
        base = repo.git("merge-base", self.target, "HEAD")
        self.versions.insert(0, {"id": self.new_id(), "head_commit_sha": self.head, "base_commit_sha": base,
                                 "start_commit_sha": base, "_patches": dict(self.patches)})

    @property
    def blocks(self):
        def comment(note):
            position = note["position"]
            on_file = position["position_type"] == "file"
            line = None if on_file else position.get("new_line") or position.get("old_line")
            start = (position.get("line_range") or {}).get("start", {})
            return {"path": position["new_path"], "line": line, "startLine": start.get("new_line") or start.get("old_line") or line,
                    "level": "file" if on_file else "line", "body": note["body"]}

        return [{"body": block["body"], "head": block["notes"][0]["position"]["head_sha"],
                 "comments": [comment(note) for note in block["notes"]]} for block in self.published]

    @property
    def state_note(self):
        notes = [n for n in self.notes if n["author"]["username"] == self.bot and STATE.search(n["body"])]
        return notes[-1] if notes else None

    @property
    def statuses(self):
        names = {"pending": "pending", "success": "passing", "failed": "failing"}
        return [(s["sha"], names[s["state"]], s["description"]) for s in self.status_posts]

    @property
    def writes(self):
        return [r["kind"] for r in self.requests if r["kind"] and r["kind"] != "draft"]

    @property
    def forbidden(self):
        return super().forbidden + [f"draft note {draft['id']} is still pending" for draft in self.drafts]

    def finding_body(self, finding_id):
        return self.thread_of(finding_id)["notes"][0]["body"]

    def edit_state(self, by):
        self.state_note["_editor"] = by

    def reply_as(self, user, finding_id, body, user_type="User"):
        thread = self.thread_of(finding_id)
        thread["notes"].append(self.note(user, body, user_type, position=thread["notes"][0]["position"]))
        return thread["notes"][-1]

    def replies_in(self, finding_id):
        return [(n["author"]["username"], n["body"]) for n in self.thread_of(finding_id)["notes"][1:] if not n["system"]]

    def resolve(self, finding_id):
        for note in self.thread_of(finding_id)["notes"]:
            note.update(resolved=True, resolved_by=self.user("bob"))

    def delete(self, comment):
        next(notes for notes in [self.notes, *(t["notes"] for t in self.threads)] if comment in notes).remove(comment)

    def outdate(self, finding_id, by):
        """A push by `by` changed the finding's lines: GitLab says so in the thread, and resolves it."""
        thread = self.thread_of(finding_id)
        thread["notes"].append(self.note(by, "changed this line in version 2 of the diff", system=True))
        for note in thread["notes"]:
            note.update(resolved=True, resolved_by=self.user(by))

    # The API.

    def user(self, login, user_type=None):
        if user_type == "Bot":
            self.bots.add(login)
        return {"id": self.user_ids.setdefault(login, 500 + len(self.user_ids)), "username": login, "name": login,
                "state": "active"}

    def note(self, login, body, user_type=None, position=None, system=False):
        return {"id": self.new_id(), "type": "DiffNote" if position else None, "body": body,
                "author": self.user(login, user_type), "created_at": self.stamp(), "system": system,
                "resolvable": bool(position), "resolved": False, "resolved_by": None,
                **({"position": position} if position else {}), "_editor": None}

    def add_note(self, login, body, user_type=None):
        self.notes.append(self.note(login, body, user_type))
        return self.notes[-1]

    def thread_of(self, finding_id):
        return next(t for t in self.threads if (FINDING.search(t["notes"][0]["body"]) or [None, None])[1] == finding_id)

    def discussions(self):
        """Every discussion, oldest first. A note that starts no thread is a discussion of its own."""
        alone = [{"id": hashlib.sha1(str(note["id"]).encode("ascii")).hexdigest(), "individual_note": True, "notes": [note]}
                 for note in self.notes]
        return [{**discussion, "notes": [self.public(note) for note in discussion["notes"]]}
                for discussion in sorted(alone + self.threads, key=lambda discussion: discussion["notes"][0]["id"])]

    def find_note(self, number):
        notes = self.notes + [note for thread in self.threads for note in thread["notes"]]
        return next((note for note in notes if note["id"] == int(number)), None)

    @staticmethod
    def rows(patch):
        """Return each line of a file's diff as GitLab numbers it: (old line, new line, "+" | "-" | " ")."""
        out, old, new = [], None, None
        for line in patch.split("\n"):
            hunk = re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)", line)
            if hunk:
                old, new = int(hunk[1]), int(hunk[2])
            elif old is not None and line[:1] in ("+", "-", " "):
                out.append((old, new, line[0]))
                old, new = old + (line[0] != "+"), new + (line[0] != "-")
        return out

    def position_error(self, position):
        """Return why GitLab refuses a draft note's position, or None when it takes it."""
        if not isinstance(position, dict):
            return "position is missing"
        version = next((v for v in self.versions if (v["base_commit_sha"], v["start_commit_sha"], v["head_commit_sha"])
                        == (position.get("base_sha"), position.get("start_sha"), position.get("head_sha"))), None)
        path = position.get("new_path")
        if not version or path not in version["_patches"] or position.get("old_path") != path:
            return "position is incomplete"
        if position.get("position_type") == "file":
            return None
        rows = self.rows(version["_patches"][path])
        file = hashlib.sha1(path.encode("utf-8")).hexdigest()

        def row(pin):
            """Return the diff line that a pair of line numbers names exactly: old only, new only, or both."""
            named = {key: pin[key] for key in ("old_line", "new_line") if pin.get(key) is not None}
            for old, new, sign in rows:
                if named == {**({"old_line": old} if sign != "+" else {}), **({"new_line": new} if sign != "-" else {})}:
                    return old, new, sign
            return None

        end = row(position)
        ok = position.get("position_type") == "text" and end is not None
        for part in ("start", "end") if ok and position.get("line_range") else ():
            pin = position["line_range"][part]
            found = row(pin)
            ok = ok and found is not None and pin.get("line_code") == f"{file}_{found[0]}_{found[1]}" \
                and pin.get("type") == {"+": "new", "-": "old"}.get(found[2]) and (part == "start" or found == end)
        return None if ok else "line_code must be a valid line code"

    def kind(self, method, path, body):
        if method == "GET":
            return None
        if path == "/api/graphql":
            return None if str((body or {}).get("query", "")).lstrip().startswith("query") else "mutation"
        if "/statuses/" in path:
            return "status"
        if path.endswith("/draft_notes/bulk_publish"):
            return "block"
        if "/draft_notes" in path:
            return "draft"
        if re.search(r"/discussions/[0-9a-f]+/notes$", path):
            return "reply"
        if re.search(r"/discussions/[0-9a-f]+/notes/\d+$", path):
            return "edit"
        if re.search(r"/merge_requests/\d+/notes(/\d+)?$", path):
            return "state" if STATE.search(str((body or {}).get("body"))) else "note"
        return "other"

    def handle(self, method, target, body, headers):
        reply = super().handle(method, target, body, headers)
        record, sent = self.requests[-1], body if isinstance(body, dict) else {}
        # GitLab's ways to resolve a thread or to request changes are fields of calls that are otherwise fine.
        record["forbidden"] = bool(record["forbidden"] or "resolved" in sent or sent.get("resolve_discussion")
                                   or "reviewer_state" in sent
                                   or method == "PUT" and re.search(r"/discussions/[0-9a-f]+$", record["path"]))
        return reply

    def paged(self, items, query):
        size = min(int(query.get("per_page", 20)), self.page_size)
        page = int(query.get("page", 1))
        return 200, items[(page - 1) * size:page * size], {"X-Next-Page": str(page + 1) if page * size < len(items) else ""}

    def created(self, make):
        """Answer a request that makes a note, unless the user is over GitLab.com's notes limit."""
        if self.now:
            self.note_times.append(self.now())
            if sum(time > self.now() - 60 for time in self.note_times) > self.NOTES_PER_MINUTE:
                return 429, {"message": "This endpoint has been requested too many times. Try again later."}, {"Retry-After": "60"}
        return 201, self.public(make()), {}

    def route(self, method, path, query, body, login):
        project = f"/api/v4/projects/{urllib.parse.quote(self.project, safe='')}"
        mr = f"{project}/merge_requests/{self.number}"
        if (method, path) == ("GET", "/api/v4/user"):
            return 200, self.user(login), {}
        match = re.fullmatch(r"/api/v4/users/(\d+)", path)
        if match and method == "GET":
            name = next((name for name, number in self.user_ids.items() if number == int(match[1])), None)
            return (200, {**self.user(name), "bot": name in self.bots}, {}) if name else (404, {"message": "404 User Not Found"}, {})
        if (method, path) == ("GET", mr):
            latest = self.versions[0] if self.versions else None
            return 200, {
                "iid": self.number, "state": "opened" if self.open else "closed", "draft": False, "sha": self.head,
                "source_branch": "pr", "target_branch": self.target, "author": self.user(self.author),
                "source_project_id": 1, "target_project_id": 1,
                "diff_refs": latest and {"base_sha": latest["base_commit_sha"], "start_sha": latest["start_commit_sha"],
                                         "head_sha": latest["head_commit_sha"]},
            }, {}
        if (method, path) == ("GET", f"{mr}/commits"):
            return self.paged([{"id": sha} for sha in reversed(self.commits)], query)  # GitLab lists the newest first
        if (method, path) == ("GET", f"{mr}/versions"):
            return self.paged([self.public(version) for version in self.versions], query)
        match = re.fullmatch(rf"{mr}/versions/(\d+)", path)
        if match and method == "GET":
            version = next(v for v in self.versions if v["id"] == int(match[1]))
            return 200, {**self.public(version), "diffs": [{"old_path": name, "new_path": name, "diff": patch}
                                                           for name, patch in version["_patches"].items()]}, {}
        if (method, path) == ("GET", f"{mr}/discussions"):
            return self.paged(self.discussions(), query)
        match = re.fullmatch(rf"{mr}/discussions/([0-9a-f]{{40}})", path)
        if match and method == "GET":
            found = next((d for d in self.discussions() if d["id"] == match[1]), None)
            return (200, found, {}) if found else (404, {"message": "404 Discussion Not Found"}, {})
        if (method, path) == ("POST", f"{mr}/notes"):
            if len(body["body"]) > 1000000:
                return 400, {"message": {"note": ["is too long (maximum is 1000000 characters)"]}}, {}
            return self.created(lambda: self.add_note(login, body["body"]))
        match = re.fullmatch(rf"{mr}/(?:discussions/[0-9a-f]{{40}}/)?notes/(\d+)", path)
        if match and method in ("GET", "PUT") and set(body or {}) <= {"body"}:
            note = self.find_note(match[1])
            if not note:
                return 404, {"message": "404 Not found"}, {}
            if method == "PUT":
                note["body"], note["_editor"] = body["body"], login
            return 200, self.public(note), {}
        match = re.fullmatch(rf"{mr}/discussions/([0-9a-f]{{40}})/notes", path)
        if match and method == "POST":
            thread = next((t for t in self.threads if t["id"] == match[1]), None)
            if not thread:
                return 404, {"message": "404 Discussion Not Found"}, {}

            def reply():
                thread["notes"].append(self.note(login, body["body"], position=thread["notes"][0]["position"]))
                return thread["notes"][-1]

            return self.created(reply)
        if path == f"{mr}/draft_notes":
            own = [draft for draft in self.drafts if draft["_author"] == login]
            if method == "GET":
                return self.paged([self.public(draft) for draft in own], query)
            if method == "POST":
                problem = self.position_error(body.get("position"))
                if problem or not body.get("note"):
                    return 400, {"message": f"400 Bad request - Note {problem or 'is missing'}"}, {}
                self.drafts.append({"id": self.new_id(), "note": body["note"], "position": body["position"], "_author": login})
                return 201, self.public(self.drafts[-1]), {}
        match = re.fullmatch(rf"{mr}/draft_notes/(\d+)", path)
        if match and method == "DELETE":
            before = len(self.drafts)
            self.drafts = [draft for draft in self.drafts if draft["id"] != int(match[1])]
            return (204, None, {}) if len(self.drafts) < before else (404, {"message": "404 Draft Note Not Found"}, {})
        if (method, path) == ("POST", f"{mr}/draft_notes/bulk_publish"):
            own = [draft for draft in self.drafts if draft["_author"] == login]
            self.drafts = [draft for draft in self.drafts if draft["_author"] != login]
            posted = []
            for draft in own:
                if draft["position"]:
                    self.threads.append({"id": hashlib.sha1(str(draft["id"]).encode("ascii")).hexdigest(), "individual_note": False,
                                         "notes": [self.note(login, draft["note"], position=draft["position"])]})
                    posted.append(self.threads[-1]["notes"][0])
                else:
                    self.add_note(login, draft["note"])
            self.published.append({"body": (body or {}).get("note"), "notes": posted})
            if (body or {}).get("note"):
                self.add_note(login, body["note"])
            return 204, None, {}
        match = re.fullmatch(rf"{project}/statuses/([0-9a-f]{{40}})", path)
        if match and method == "POST":
            last = [status for status in self.status_posts if status["sha"] == match[1]][-1:]
            if body["state"] == "pending" and last and last[0]["state"] == "pending":
                return 400, {"message": "Cannot transition status via :enqueue from :pending "
                                        "(Reason(s): Status cannot transition via \"enqueue\")"}, {}
            if len(body.get("description") or "") > 255:
                return 400, {"message": {"description": ["is too long (maximum is 255 characters)"]}}, {}
            self.status_posts.append({"sha": match[1], **body})
            return 201, {"id": self.new_id(), "status": body["state"], **body}, {}
        match = re.fullmatch(rf"{project}/members/all/(\d+)", path)
        if match and method == "GET":
            name = next((name for name, number in self.user_ids.items() if number == int(match[1])), None)
            if name not in self.permissions:
                return 404, {"message": "404 Not found"}, {}
            return 200, {**self.user(name), "access_level": self.permissions[name]}, {}
        if (method, path) == ("POST", "/api/graphql"):
            note = self.find_note(body["variables"]["id"].removeprefix("gid://gitlab/Note/"))
            editor = note and note["_editor"]
            return 200, {"data": {"note": note and {"lastEditedBy": editor and {"username": editor}}}}, {}
        raise LookupError(path)


FAKES = {"github": FakeGitHub, "gitlab": FakeGitLab}
