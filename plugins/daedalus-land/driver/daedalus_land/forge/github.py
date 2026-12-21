"""The GitHub adapter: REST for everything but a comment's last editor, which only GraphQL reports.

The gate is a commit status, which a GitHub App and a plain token can both set. A check run needs an App.
"""
import contextlib
import os
import re
import time
import urllib.parse

from .. import credential
from ..gitio import Stop
from ..state import finding_marker, one_line
from . import BRANCH, HUNK, MAX_PAGES, ON_FILE, ON_FILE_LINE, SHA, ForgeError, basic_auth, checked_url, repository_path

PR_URL = re.compile(r"https://([A-Za-z0-9.-]+)/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/pull/(\d+)/?")
COMMENT_ID = re.compile(r"(issues|pulls)/comments/(\d+)")
LOGIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*(?:\[bot\])?")
EDITOR_QUERY = "query($id: ID!) { node(id: $id) { ... on IssueComment { editor { __typename login } } } }"
THREADS_QUERY = ("query($owner: String!, $repo: String!, $number: Int!, $after: String) { "
                 "repository(owner: $owner, name: $repo) { pullRequest(number: $number) { "
                 "reviewThreads(first: 100, after: $after) { pageInfo { hasNextPage endCursor } "
                 "nodes { isResolved comments(first: 1) { nodes { databaseId } } } } } } }")
COMMENT_LIMIT = 65536
HINTS = {"budget": "the `budget` input of Run workflow"}  # the example workflow's way to raise the budget
STATUS_CONTEXT = "daedalus-land"
STATUS_CHARS = 140
STATUS = {"pending": "pending", "pass": "success", "blocked": "failure", "incomplete": "failure"}
SIDES = {"new": "RIGHT", "old": "LEFT"}
SPEC_OWNERS = "DAEDALUS_LAND_SPEC_OWNERS"  # other owners whose spec repositories an App may read
TOKEN_SECONDS = 3000  # an installation token lasts an hour: a new one is minted after 50 minutes
CREDENTIAL_KEYS = {"token": {"kind", "token"}, "github-app": {"kind", "appId", "privateKey"}}
# A finding on a file that the PR does not change is a comment on the PR, and its last line names the file,
# the lines, and the head they were read at, so that the comment can be adopted as a finding again.
ON_PR = "\n\n_[`{path}` {lines}]({url}) {verb} outside the PR's files, so this comment is on the pull request._"
ON_PR_LINE = re.compile(r"\n\n_\[`([^`\n]+)` lines? (\d+(?:-\d+)?)\]\(\S+?/blob/([0-9a-f]{40})/\S+?\) (?:is|are) outside "
                        r"the PR's files, so this comment is on the pull request\._\s*\Z")


def matches(url):
    return bool(PR_URL.fullmatch(url))


def connect(url, settings, client):
    """Return the adapter for the pull request at `url`. `settings` is `forge.github` of the config."""
    host, owner, repo, number = PR_URL.fullmatch(url).groups()
    if not isinstance(settings, dict) or set(settings) - {"host", "apiUrl", "credential"}:
        raise Stop("forge.github takes only `host`, `apiUrl`, and `credential`")
    expected = settings.get("host") or "github.com"
    if host != expected:
        raise Stop(f"the pull request is on {host}, and forge.github.host is {expected}")
    if {owner, repo} & {".", ".."}:
        raise Stop("the URL is not a pull request the driver knows")
    api = settings.get("apiUrl") or ("https://api.github.com" if host == "github.com" else f"https://{host}/api/v3")
    api = checked_url(api, "forge.github.apiUrl")
    found = settings.get("credential")
    if not found:
        raise Stop("no forge credential is configured (forge.github.credential): "
                   "without one, a round runs only with --dry-run and --state-file")
    kind = found.get("kind") if isinstance(found, dict) else None
    if kind not in CREDENTIAL_KEYS or set(found) != CREDENTIAL_KEYS[kind]:
        raise Stop("forge.github.credential must be `kind: token` with `token`, "
                   "or `kind: github-app` with `appId` and `privateKey`")
    secret = credential.resolve(found["token" if kind == "token" else "privateKey"],
                                f"forge.github.credential.{'token' if kind == 'token' else 'privateKey'}")
    return GitHub(api, f"https://{host}", owner, repo, int(number), secret, found.get("appId"), client)


@contextlib.contextmanager
def shaped(what):
    """Turn a reply that does not have the expected shape into a forge error."""
    try:
        yield
    except (KeyError, TypeError, ValueError, AttributeError):
        raise ForgeError(f"GitHub sent {what} that the driver cannot read") from None


def hunks(patch):
    """Return the hunks of a file's patch, each as the line numbers it shows on the old and on the new side."""
    found, old, new = [], 0, 0
    for line in patch.split("\n"):
        start = HUNK.match(line)
        if start:
            old, new = int(start[1]), int(start[2])
            found.append({"old": set(), "new": set()})
        elif found and line[:1] in ("+", "-", " "):
            if line[0] != "+":
                found[-1]["old"].add(old)
                old += 1
            if line[0] != "-":
                found[-1]["new"].add(new)
                new += 1
    return found


class GitHub:
    comment_limit, hints = COMMENT_LIMIT, HINTS

    def __init__(self, api, web, owner, repo, number, secret, app_id, client, now=time.time):
        self.api, self.web, self.client, self.now = api, web, client, now
        self.graphql = api[:-len("/v3")] + "/graphql" if api.endswith("/api/v3") else api + "/graphql"
        self.owner, self.repo_name, self.number = owner, repo, number
        self.repo = f"/repos/{owner}/{repo}"
        self.pull = f"{self.repo}/pulls/{number}"
        self.issue = f"{self.repo}/issues/{number}"
        self.page = f"{web}/{owner}/{repo}/pull/{number}"
        self.commit_url = f"{web}/{owner}/{repo}/commit/"
        # A GitHub App signs for a short-lived installation token; a plain token is used as it is.
        self.app_id, self.key, self.token, self.expires = app_id, app_id and secret, None if app_id else secret, 0
        self.login, self.permissions = None, {}

    # Calls.

    def app_token(self):
        return credential.app_jwt(self.app_id, self.key, self.now())

    def bearer(self):
        if self.app_id and self.now() >= self.expires:
            signed = self.app_token()
            installation = self.send("GET", f"{self.repo}/installation", bearer=signed, missing=True)
            if installation is None:
                raise Stop("the GitHub App is not installed on this repository")
            with shaped("an installation token"):
                minted = self.send("POST", f"/app/installations/{int(installation['id'])}/access_tokens",
                                   {"repositories": [self.repo_name]}, bearer=signed, write=False)
                self.token, self.expires = str(minted["token"]), self.now() + TOKEN_SECONDS
        return self.token

    def request(self, method, url, body=None, bearer=None, write=None):
        headers = {"Authorization": f"Bearer {bearer or self.bearer()}", "Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "daedalus-land"}
        return self.client.request(method, url, headers, body, write)

    def send(self, method, path, body=None, bearer=None, write=None, missing=False):
        """Return the reply to one REST call, or None for a 404 when `missing` is set."""
        status, data, _ = self.request(method, self.api + path, body, bearer, write)
        if status == 404 and missing:
            return None
        if status not in (200, 201):
            said = data.get("message") if isinstance(data, dict) else None
            raise ForgeError(f"{method} {path}: HTTP {status}" + (f" ({one_line(said)[:200]})" if said else ""), status)
        return data

    def pages(self, path):
        items = []
        for page in range(1, MAX_PAGES + 1):
            status, data, headers = self.request("GET", f"{self.api}{path}?per_page=100&page={page}")
            if status != 200 or not isinstance(data, list):
                raise ForgeError(f"GET {path}: HTTP {status}", status)
            items += data
            if 'rel="next"' not in (headers.get("Link") or ""):
                return items
        raise ForgeError(f"GET {path}: more than {MAX_PAGES} pages")

    # Reading.

    def identity(self):
        if not self.login:
            with shaped("an identity"):
                if self.app_id:
                    login = f"{self.send('GET', '/app', bearer=self.app_token())['slug']}[bot]"
                else:
                    login = self.send("GET", "/user")["login"]
                if not LOGIN.fullmatch(login):
                    raise ValueError
            self.login = login
        return self.login

    def pull_request(self):
        raw = self.send("GET", self.pull)
        with shaped("a pull request"):
            head, target, target_sha = raw["head"]["sha"], raw["base"]["ref"], raw["base"]["sha"]
            if not (SHA.fullmatch(head) and SHA.fullmatch(target_sha) and BRANCH.fullmatch(target)):
                raise ValueError
            return {
                "head": head, "target": target, "targetSha": target_sha, "author": author(raw)[0],
                "open": raw["state"] == "open", "draft": bool(raw.get("draft")),
                "fork": (raw["head"].get("repo") or {}).get("full_name") != raw["base"]["repo"]["full_name"],
                "title": str(raw.get("title") or ""), "body": str(raw.get("body") or ""),
            }

    def git_auth(self, url):
        """Return the header that git fetches a repository of this host with. An App mints a read-only token
        for that repository's own installation, which may be another owner's."""
        path = repository_path(self.web, url)
        if not path or path.count("/") != 1:
            return None
        owner, name = path.split("/")
        if not self.app_id or (owner, name) == (self.owner, self.repo_name):
            return basic_auth("x-access-token", self.bearer())
        # An App may be installed for many owners, and the repo's config names the URL. Another owner's
        # repository is reached only when the person who runs the driver names that owner.
        allowed = {item.strip().lower() for item in os.environ.get(SPEC_OWNERS, "").split(",") if item.strip()}
        if owner.lower() != self.owner.lower() and owner.lower() not in allowed:
            return None
        signed = self.app_token()
        installation = self.send("GET", f"/repos/{owner}/{name}/installation", bearer=signed, missing=True)
        if installation is None:
            return None
        with shaped("an installation token"):
            minted = self.send("POST", f"/app/installations/{int(installation['id'])}/access_tokens",
                               {"repositories": [name], "permissions": {"contents": "read"}}, bearer=signed, write=False)
            return basic_auth("x-access-token", str(minted["token"]))

    def commits(self):
        """Return the SHAs of the PR's commits. GitHub lists 250 of them at most."""
        with shaped("a commit"):
            found = [raw["sha"] for raw in self.pages(f"{self.pull}/commits")]
            if not all(isinstance(sha, str) and SHA.fullmatch(sha) for sha in found):
                raise ValueError
        return found

    def comments(self):
        with shaped("a comment"):
            found = [note(raw) for raw in self.pages(f"{self.issue}/comments")]
            found += [on_code(raw) for raw in self.pages(f"{self.pull}/comments")]
        return sorted(found, key=lambda comment: (comment["createdAt"], comment["id"]))

    def replies(self, cursor=None):
        """Return the comments newer than `cursor`, with each author's permission, and the cursor after them.

        The cursor holds the last id read of each kind of comment. Ids only grow, and an edit does not move
        a comment past the cursor.
        """
        try:
            seen = dict(zip(("issues", "pulls"), map(int, (cursor or "0/0").split("/"))), strict=True)
        except ValueError:
            raise ForgeError("the reply cursor in the state is not one this adapter wrote") from None
        replies, start = [], dict(seen)
        for comment in self.comments():
            kind, number = COMMENT_ID.fullmatch(comment["id"]).groups()
            if int(number) > start[kind]:
                # Comments come oldest first, so the ids of each kind grow, and this is the cursor after this reply.
                seen[kind] = max(seen[kind], int(number))
                replies.append({**comment, "permission": "none" if comment["bot"] else self.permission(comment["author"]),
                                "cursor": f"{seen['issues']}/{seen['pulls']}"})
        return replies, f"{seen['issues']}/{seen['pulls']}"

    def resolved(self):
        """Return the ids of the review threads that are resolved. Only GraphQL reports it."""
        found, after = [], None
        with shaped("the review threads"):
            for _ in range(MAX_PAGES):
                variables = {"owner": self.owner, "repo": self.repo_name, "number": self.number, "after": after}
                status, data, _ = self.request("POST", self.graphql, {"query": THREADS_QUERY, "variables": variables}, write=False)
                if status != 200 or data.get("errors"):
                    raise ForgeError(f"POST /graphql: HTTP {status}, or a GraphQL error", status)
                threads = data["data"]["repository"]["pullRequest"]["reviewThreads"]
                found += [f"pulls/comments/{int(node['comments']['nodes'][0]['databaseId'])}"
                          for node in threads["nodes"] if node["isResolved"] and node["comments"]["nodes"]]
                if not threads["pageInfo"]["hasNextPage"]:
                    return found
                after = threads["pageInfo"]["endCursor"]
        raise ForgeError(f"POST /graphql: more than {MAX_PAGES} pages of review threads")

    def permission(self, user):
        """Return `write` for admin, maintain, and write access, `read` for read and triage, else `none`."""
        if not isinstance(user, str) or not LOGIN.fullmatch(user):
            return "none"
        if user not in self.permissions:
            raw = self.send("GET", f"{self.repo}/collaborators/{urllib.parse.quote(user, safe='')}/permission", missing=True)
            level = raw.get("permission") if isinstance(raw, dict) else None
            self.permissions[user] = "write" if level in ("admin", "write") else "read" if level == "read" else "none"
        return self.permissions[user]

    def read_comment(self, comment_id):
        raw = self.send("GET", f"{self.repo}/{self.checked(comment_id)}", missing=True)
        with shaped("a comment"):
            return raw and (note(raw) if comment_id.startswith("issues/") else on_code(raw))

    def last_editor(self, comment_id):
        raw = self.send("GET", f"{self.repo}/{self.checked(comment_id)}", missing=True)
        if raw is None:
            return None
        with shaped("a comment's editor"):
            status, data, _ = self.request("POST", self.graphql, {"query": EDITOR_QUERY, "variables": {"id": raw["node_id"]}},
                                           write=False)
            if status != 200 or data.get("errors"):
                raise ForgeError(f"POST /graphql: HTTP {status}, or a GraphQL error", status)
            editor = data["data"]["node"]["editor"]
            if editor is None:
                return None
            # REST names a bot `<slug>[bot]`. GraphQL may leave the suffix out, so it is put back.
            bot = editor["__typename"] == "Bot" and not editor["login"].endswith("[bot]")
            return editor["login"] + ("[bot]" if bot else "")

    def link(self, comment_id):
        kind, number = COMMENT_ID.fullmatch(self.checked(comment_id)).groups()
        return f"{self.page}#{'issuecomment-' if kind == 'issues' else 'discussion_r'}{number}"

    @staticmethod
    def checked(comment_id):
        """Return a comment id, once it is one this adapter wrote. An id read from the state is not trusted."""
        if not isinstance(comment_id, str) or not COMMENT_ID.fullmatch(comment_id):
            raise ForgeError("a comment id in the state is not one this adapter wrote")
        return comment_id

    # Writing. Nothing here resolves a thread, approves, requests changes, or merges.

    def post_note(self, body):
        with shaped("a comment"):
            return note(self.send("POST", f"{self.issue}/comments", {"body": body}))

    def edit_comment(self, comment_id, body):
        self.send("PATCH", f"{self.repo}/{self.checked(comment_id)}", {"body": body})

    def reply(self, thread_id, body):
        number = COMMENT_ID.fullmatch(self.checked(thread_id))[2]
        with shaped("a comment"):
            return on_code(self.send("POST", f"{self.pull}/comments/{number}/replies", {"body": body}))

    def set_status(self, sha, state, summary, url=None):
        if not SHA.fullmatch(sha):
            raise ForgeError("the status check needs a commit SHA")
        summary = one_line(summary)
        body = {"state": STATUS[state], "context": STATUS_CONTEXT,
                "description": summary if len(summary) <= STATUS_CHARS else summary[:STATUS_CHARS - 1] + "…"}
        self.send("POST", f"{self.repo}/statuses/{sha}", {**body, **({"target_url": url} if url else {})})

    def diff_hunks(self, paths):
        """Return the hunks of each of `paths` in the PR diff. A file with no patch (binary, too large) has none."""
        with shaped("the files of a pull request"):
            return {raw["filename"]: hunks(raw.get("patch") or "") for raw in self.pages(f"{self.pull}/files")
                    if raw["filename"] in paths}

    def post_block(self, head, block):
        """Post one round: a `COMMENT` review with the comments on lines, then one call per comment on a file or the PR.

        GitHub takes a line only when the PR diff shows it, and the reviews endpoint documents no comment on
        a whole file, so a finding outside every hunk is posted with the single-comment endpoint. That endpoint
        takes a file only when the PR changes it (HTTP 422 otherwise), so a finding on any other file is a
        comment on the PR. Such a finding has no thread: a ruling on it is a comment on the PR that names it.
        """
        shown = self.diff_hunks({comment["anchor"]["path"] for comment in block["comments"]})
        on_lines, on_files, on_pr = [], [], []
        for comment in block["comments"]:
            anchor = comment["anchor"]
            lines = set(range(anchor["startLine"], anchor["line"] + 1))
            inside = any(lines <= hunk[anchor["side"]] for hunk in shown.get(anchor["path"], ()))
            (on_lines if inside else on_files if anchor["path"] in shown else on_pr).append(comment)
        review = {"commit_id": head, "body": block["body"], "event": "COMMENT", "comments": [{
            "path": comment["anchor"]["path"], "line": comment["anchor"]["line"], "side": SIDES[comment["anchor"]["side"]],
            "body": comment["body"],
            **({"start_line": comment["anchor"]["startLine"], "start_side": SIDES[comment["anchor"]["side"]]}
               if comment["anchor"]["startLine"] != comment["anchor"]["line"] else {}),
        } for comment in on_lines]}
        try:
            posted = self.send("POST", f"{self.pull}/reviews", review)
        except ForgeError as error:
            if error.status != 422 or not on_lines:
                raise
            # GitHub refuses a whole review for one line it does not take. Nothing was posted, so the review
            # goes again with its one line of text, and every comment goes on its file.
            on_lines, on_files = [], [comment for comment in block["comments"] if comment["anchor"]["path"] in shown]
            posted = self.send("POST", f"{self.pull}/reviews", {**review, "comments": []})
        ids = {}
        with shaped("a review"):
            if on_lines:
                for raw in self.pages(f"{self.pull}/reviews/{int(posted['id'])}/comments"):
                    comment = on_code(raw)
                    for wanted in on_lines:
                        if finding_marker(wanted["findingId"]) in comment["body"]:
                            ids[wanted["findingId"]] = {"commentId": comment["id"], "threadId": comment["thread"]}
            for wanted in on_files:
                anchor = wanted["anchor"]
                lines = (f"Line {anchor['line']} is" if anchor["startLine"] == anchor["line"]
                         else f"Lines {anchor['startLine']}-{anchor['line']} are")
                comment = on_code(self.send("POST", f"{self.pull}/comments", {
                    "body": wanted["body"] + ON_FILE.format(lines), "commit_id": head, "path": anchor["path"],
                    "subject_type": "file"}))
                ids[wanted["findingId"]] = {"commentId": comment["id"], "threadId": comment["thread"]}
            for wanted in on_pr:
                body = wanted["body"] + self.on_pr(head, wanted["anchor"])
                comment = note(self.send("POST", f"{self.issue}/comments", {"body": body}))
                ids[wanted["findingId"]] = {"commentId": comment["id"], "threadId": comment["thread"]}
        return ids

    def on_pr(self, head, anchor):
        """Return the last line of a comment on the PR: a link to the finding's lines at the round's head."""
        start, end = anchor["startLine"], anchor["line"]
        lines, verb, fragment = ((f"line {end}", "is", f"L{end}") if start == end
                                 else (f"lines {start}-{end}", "are", f"L{start}-L{end}"))
        url = f"{self.web}/{self.owner}/{self.repo_name}/blob/{head}/{urllib.parse.quote(anchor['path'])}#{fragment}"
        return ON_PR.format(path=anchor["path"], lines=lines, url=url, verb=verb)


def author(raw):
    """Return the login of who wrote a comment or a PR, and whether that is a bot. A deleted account has no user."""
    user = raw.get("user") or {}
    login = str(user.get("login") or "ghost")
    return login, user.get("type") == "Bot" or login.endswith("[bot]")


def note(raw):
    """Return a top-level comment on the PR (an issue comment) in the neutral shape.

    A finding's comment on the PR names its file, lines and commit in its last line (ON_PR), and keeps them.
    """
    login, bot = author(raw)
    body = str(raw.get("body") or "")
    on_pr = ON_PR_LINE.search(body)
    path, line, commit = on_pr.groups() if on_pr else (None, None, None)
    return {"id": f"issues/comments/{int(raw['id'])}", "thread": None, "author": login, "bot": bot,
            "body": body, "path": path, "line": line, "commit": commit, "createdAt": str(raw["created_at"])}


def on_code(raw):
    """Return a comment on code (a review comment) in the neutral shape, anchored where it was posted."""
    login, bot = author(raw)
    own = f"pulls/comments/{int(raw['id'])}"
    body = str(raw.get("body") or "")
    end = raw.get("original_line") or raw.get("line")
    start = raw.get("original_start_line") or raw.get("start_line")
    on_file = ON_FILE_LINE.search(body)
    line = on_file[1] if on_file else None if end is None else f"{int(start)}-{int(end)}" if start and start != end else str(int(end))
    commit = raw.get("original_commit_id") or raw.get("commit_id")
    top = raw.get("in_reply_to_id")
    return {"id": own, "thread": f"pulls/comments/{int(top)}" if top else own, "author": login, "bot": bot,
            "body": body, "path": raw.get("path") if isinstance(raw.get("path"), str) else None, "line": line,
            "commit": commit if isinstance(commit, str) and SHA.fullmatch(commit) else None,
            "createdAt": str(raw["created_at"])}
