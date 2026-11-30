"""Fake forge servers for the daedalus-land tests: one pull request, served on localhost.

The shared suites in `test_land_forge.py` run against every fake in FAKES, so a fake of another forge
offers the same neutral surface as FakeGitHub:

    url, settings, env, token     the PR URL, the `forge` config that reaches the fake, and the credential
    push(repo)                    the PR head and the PR diff become those of the fixture repo
    blocks                        the round blocks posted: {"body", "head", "comments": [{"path", "line",
                                  "startLine", "level": "line" | "file", "body"}]}
    state_body, state             the state comment's body, and the state decoded from it (None without one)
    statuses                      [(sha, "pending" | "passing" | "failing", description)]
    writes                        the kind of every write request, in order: "status", "block", "comment",
                                  "state", "edit", "reply", "note"
    forbidden                     every request to a resolve, approve, request-changes, or merge endpoint
    finding_body(id)              the current body of the comment that carries a finding's marker
    fail(kind, status, times)     the next write requests of that kind fail
    limit(kind, retry_after)      the next write request of that kind is rate limited once
    edit_state(by), delete_state(), advance_state(), garble_state()
    post_as(user, body), reply_as(user, finding_id, body), state_from(user, state)
    replies_in(finding_id)        the replies in a finding's thread, oldest first: [(author, body)]
    resolve(finding_id)           a person resolves the finding's thread
    edit(comment, body), delete(comment)   a person edits or deletes what `post_as` or `reply_as` returned
    close()
"""
import base64
import gzip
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

    def push(self, repo):
        self.head = repo.git("rev-parse", "HEAD")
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


FAKES = {"github": FakeGitHub}
