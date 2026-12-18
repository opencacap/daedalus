"""The GitLab adapter: REST for everything but a note's last editor, which only GraphQL reports.

A round's block is a set of draft notes that one `bulk_publish` posts. The gate is a commit status. Every
write goes through the shared client, one a second, which keeps thread replies at GitLab.com's limit of 60
notes a minute.
"""
import contextlib
import hashlib
import re
import urllib.parse

from .. import credential
from ..gitio import Stop
from ..state import FINDING_MARKER, one_line
from . import BRANCH, HUNK, MAX_PAGES, ON_FILE, ON_FILE_LINE, SHA, ForgeError, basic_auth, checked_url, repository_path

MR_URL = re.compile(r"https://([A-Za-z0-9.-]+)/((?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+)/-/merge_requests/(\d+)/?")
# A note on the MR is `notes/<id>`. A note in a thread on code also names its discussion, which a reply needs.
COMMENT_ID = re.compile(r"(?:discussions/([0-9a-f]{40})/)?notes/(\d+)")
DISCUSSION = re.compile(r"[0-9a-f]{40}")
USERNAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
TOKEN_BOT = re.compile(r"(?:project|group)_\d+_bot\w*")  # the user of a project or group access token
EDITOR_QUERY = "query($id: NoteID!) { note(id: $id) { lastEditedBy { username } } }"
COMMENT_LIMIT = 1000000
# GitLab starts no pipeline for a comment, and the example CI file reads the budget from a variable.
HINTS = {"rulings": "on GitLab, a ruling or a dispute in a reply takes effect at the next push or manual pipeline run",
         "budget": "the pipeline variable `DAEDALUS_LAND_BUDGET`"}
STATUS_NAME = "daedalus-land"
STATUS_CHARS = 255
STATUS = {"pending": "pending", "pass": "success", "blocked": "failed", "incomplete": "failed"}
LINE_TYPES = {"+": "new", "-": "old"}
DEVELOPER, GUEST = 30, 10  # access levels: Developer and above may give a ruling


def matches(url):
    return bool(MR_URL.fullmatch(url))


def connect(url, settings, client):
    """Return the adapter for the merge request at `url`. `settings` is `forge.gitlab` of the config."""
    host, project, number = MR_URL.fullmatch(url).groups()
    if not isinstance(settings, dict) or set(settings) - {"host", "apiUrl", "credential"}:
        raise Stop("forge.gitlab takes only `host`, `apiUrl`, and `credential`")
    expected = settings.get("host") or "gitlab.com"
    if host != expected:
        raise Stop(f"the merge request is on {host}, and forge.gitlab.host is {expected}")
    if {".", ".."} & set(project.split("/")):
        raise Stop("the URL is not a merge request the driver knows")
    api = checked_url(settings.get("apiUrl") or f"https://{host}/api/v4", "forge.gitlab.apiUrl")
    found = settings.get("credential")
    if not found:
        raise Stop("no forge credential is configured (forge.gitlab.credential): "
                   "without one, a round runs only with --dry-run and --state-file")
    if not isinstance(found, dict) or found.get("kind") != "token" or set(found) != {"kind", "token"}:
        raise Stop("forge.gitlab.credential must be `kind: token` with `token`")
    secret = credential.resolve(found["token"], "forge.gitlab.credential.token")
    return GitLab(api, f"https://{host}", project, int(number), secret, client)


@contextlib.contextmanager
def shaped(what):
    """Turn a reply that does not have the expected shape into a forge error."""
    try:
        yield
    except (LookupError, TypeError, ValueError, AttributeError):
        raise ForgeError(f"GitLab sent {what} that the driver cannot read") from None


def hunks(patch):
    """Return the hunks of a file's diff. Each maps the lines it shows, per side, to how GitLab knows a line:
    the old and the new line number at that point of the diff, and "+" (added), "-" (removed), or " "."""
    found, old, new = [], 0, 0
    for line in patch.split("\n"):
        start = HUNK.match(line)
        if start:
            old, new = int(start[1]), int(start[2])
            found.append({"old": {}, "new": {}})
        elif found and line[:1] in ("+", "-", " "):
            sign = line[0]
            if sign != "+":
                found[-1]["old"][old] = (old, new, sign)
            if sign != "-":
                found[-1]["new"][new] = (old, new, sign)
            old, new = old + (sign != "+"), new + (sign != "-")
    return found


def pin(row):
    """Return the line numbers that name one line of a diff: old for a removed line, new for an added one, both for an unchanged one."""
    old, new, sign = row
    return {**({"old_line": old} if sign != "+" else {}), **({"new_line": new} if sign != "-" else {})}


def position(anchor, refs, shown):
    """Return the `position` of an anchor: on its lines when one hunk of the diff shows them all, else on its file."""
    old_path, found = shown.get(anchor["path"], (anchor["path"], []))
    where = {**refs, "old_path": old_path, "new_path": anchor["path"]}
    lines = range(anchor["startLine"], anchor["line"] + 1)
    hunk = next((hunk[anchor["side"]] for hunk in found if all(line in hunk[anchor["side"]] for line in lines)), None)
    if hunk is None:
        return {**where, "position_type": "file"}
    start, end = hunk[anchor["startLine"]], hunk[anchor["line"]]
    where = {**where, "position_type": "text", **pin(end)}
    if start != end:
        # A line code is the SHA-1 of the file's path, then the two line numbers of the line.
        file = hashlib.sha1(anchor["path"].encode("utf-8"), usedforsecurity=False).hexdigest()
        where["line_range"] = {name: {
            "line_code": f"{file}_{row[0]}_{row[1]}", **({"type": LINE_TYPES[row[2]]} if row[2] in LINE_TYPES else {}), **pin(row),
        } for name, row in (("start", start), ("end", end))}
    return where


def number(comment):
    return int(comment["id"].rpartition("/")[2])


class GitLab:
    comment_limit, hints = COMMENT_LIMIT, HINTS

    def __init__(self, api, web, project, number, token, client):
        self.api, self.web, self.client, self.token = api, web, client, token
        self.graphql = (api[:-len("/v4")] if api.endswith("/api/v4") else api) + "/graphql"
        self.project = f"/projects/{urllib.parse.quote(project, safe='')}"
        self.mr = f"{self.project}/merge_requests/{number}"
        self.page = f"{web}/{project}/-/merge_requests/{number}"
        self.commit_url = f"{web}/{project}/-/commit/"
        self.login, self.users, self.bots, self.permissions = None, {}, {}, {}

    # Calls.

    def request(self, method, url, body=None, write=None):
        headers = {"Authorization": f"Bearer {self.token}", "User-Agent": "daedalus-land"}
        return self.client.request(method, url, headers, body, write)

    def send(self, method, path, body=None, missing=False):
        """Return the reply to one REST call, or None for a 404 when `missing` is set."""
        status, data, _ = self.request(method, self.api + path, body)
        if status == 404 and missing:
            return None
        if not 200 <= status < 300:
            said = (data.get("message") or data.get("error")) if isinstance(data, dict) else None
            raise ForgeError(f"{method} {path}: HTTP {status}" + (f" ({one_line(said)[:200]})" if said else ""), status)
        return data

    def pages(self, path):
        items = []
        for page in range(1, MAX_PAGES + 1):
            status, data, headers = self.request("GET", f"{self.api}{path}?per_page=100&page={page}")
            if status != 200 or not isinstance(data, list):
                raise ForgeError(f"GET {path}: HTTP {status}", status)
            items += data
            if not headers.get("X-Next-Page"):
                return items
        raise ForgeError(f"GET {path}: more than {MAX_PAGES} pages")

    # Reading.

    def identity(self):
        if not self.login:
            with shaped("an identity"):
                login = self.send("GET", "/user")["username"]
                if not USERNAME.fullmatch(login):
                    raise ValueError
            self.login = login
        return self.login

    def pull_request(self):
        raw = self.send("GET", self.mr)
        with shaped("a merge request"):
            refs = raw.get("diff_refs")
            if not refs or not raw.get("sha"):
                raise ForgeError("GitLab is still preparing the merge request's diff: run the round again")
            head, target, target_sha = raw["sha"], raw["target_branch"], refs["start_sha"]
            if not (SHA.fullmatch(head) and SHA.fullmatch(target_sha) and BRANCH.fullmatch(target)):
                raise ValueError
            return {
                "head": head, "target": target, "targetSha": target_sha, "author": self.author(raw),
                "open": raw["state"] == "opened", "draft": bool(raw.get("draft")),
                "fork": raw["source_project_id"] != raw["target_project_id"],
                "title": str(raw.get("title") or ""), "body": str(raw.get("description") or ""),
            }

    def git_auth(self, url):
        """Return the header that git fetches a project of this host with: the configured token."""
        return basic_auth("oauth2", self.token) if repository_path(self.web, url) else None

    def commits(self):
        with shaped("a commit"):
            found = [raw["id"] for raw in self.pages(f"{self.mr}/commits")]
            if not all(isinstance(sha, str) and SHA.fullmatch(sha) for sha in found):
                raise ValueError
        return found

    def author(self, raw):
        """Return the username of who wrote a note or an MR, and keep the user's id. A deleted account has no author."""
        user = raw.get("author") or {}
        name = str(user.get("username") or "ghost")
        if type(user.get("id")) is int:
            self.users[name] = user["id"]
        return name

    def bot(self, name):
        """Return whether a user is a bot. A note's author has no such field, so each user is read once."""
        if name not in self.bots:
            known = bool(TOKEN_BOT.fullmatch(name))
            raw = None if known or name not in self.users else self.send("GET", f"/users/{self.users[name]}", missing=True)
            self.bots[name] = known or isinstance(raw, dict) and raw.get("bot") is True
        return self.bots[name]

    def comment(self, raw, discussion=None, top=None):
        """Return a note in the neutral shape. One in a thread on code names its discussion and the thread's first note."""
        name = self.author(raw)
        where = raw.get("position") if discussion else None
        where = where if isinstance(where, dict) else {}
        prefix = f"discussions/{discussion}/" if discussion else ""
        body = str(raw.get("body") or "")
        side = "new_line" if where.get("new_line") else "old_line"
        end = where.get(side)
        start = ((where.get("line_range") or {}).get("start") or {}).get(side) or end
        on_file = ON_FILE_LINE.search(body)
        line = on_file[1] if on_file else None if end is None else f"{int(start)}-{int(end)}" if start != end else str(int(end))
        commit = where.get("head_sha" if side == "new_line" else "base_sha")
        path = where.get("new_path") or where.get("old_path")
        return {"id": f"{prefix}notes/{int(raw['id'])}", "thread": f"{prefix}notes/{int(top)}" if discussion else None,
                "author": name, "bot": self.bot(name), "body": body, "path": path if isinstance(path, str) else None,
                "line": line, "commit": commit if isinstance(commit, str) and SHA.fullmatch(commit) else None,
                "createdAt": str(raw["created_at"])}

    def thread(self, discussion):
        """Return the notes of one discussion. A thread is one whose first note is on code.

        GitLab's own notes (`system`) are left out. One of them says that a push outdated a thread, under the
        name of whoever pushed: that is nobody's reply. Whether a thread is resolved is not read at all.
        """
        notes = discussion["notes"]
        on_code = isinstance(notes[0].get("position"), dict)
        key = DISCUSSION.fullmatch(discussion["id"])[0] if on_code else None
        return [self.comment(raw, key, notes[0]["id"]) for raw in notes if not raw.get("system")]

    def comments(self):
        with shaped("a note"):
            found = [comment for discussion in self.pages(f"{self.mr}/discussions") for comment in self.thread(discussion)]
        return sorted(found, key=number)

    def replies(self, cursor=None):
        """Return the notes newer than `cursor`, with each author's permission, and the cursor after them.

        The cursor is the last note id read. Ids only grow, and an edit does not move a note past the cursor.
        """
        try:
            seen = int(cursor or 0)
        except (TypeError, ValueError):
            raise ForgeError("the reply cursor in the state is not one this adapter wrote") from None
        new = [comment for comment in self.comments() if number(comment) > seen]
        replies = [{**comment, "permission": "none" if comment["bot"] else self.permission(comment["author"]),
                    "cursor": str(number(comment))} for comment in new]
        return replies, str(max([seen, *map(number, new)]))

    def resolved(self):
        """Return the ids of the threads on code that a person resolved.

        GitLab can resolve a thread by itself when a push changes its lines, under the name of whoever
        pushed, and it then leaves a note of its own in the thread. Nothing else tells that from a person's
        resolve, so a resolved thread that holds a note by GitLab is never listed.
        """
        with shaped("a discussion"):
            return [f"discussions/{DISCUSSION.fullmatch(found['id'])[0]}/notes/{int(found['notes'][0]['id'])}"
                    for found in self.pages(f"{self.mr}/discussions")
                    if isinstance(found["notes"][0].get("position"), dict) and found["notes"][0].get("resolved") is True
                    and not any(note.get("system") for note in found["notes"])]

    def permission(self, user):
        """Return `write` for Developer and above, `read` for a lower role, else `none`.

        Only a user that this adapter has read as an author is known: anyone else has `none`.
        """
        if not isinstance(user, str) or user not in self.users:
            return "none"
        if user not in self.permissions:
            raw = self.send("GET", f"{self.project}/members/all/{self.users[user]}", missing=True)
            level = raw.get("access_level") if isinstance(raw, dict) else None
            level = level if type(level) is int else 0
            self.permissions[user] = "write" if level >= DEVELOPER else "read" if level >= GUEST else "none"
        return self.permissions[user]

    def read_comment(self, comment_id):
        discussion, note = COMMENT_ID.fullmatch(self.checked(comment_id)).groups()
        raw = self.send("GET", f"{self.mr}/discussions/{discussion}" if discussion else f"{self.mr}/notes/{note}", missing=True)
        with shaped("a note"):
            if raw is None or not discussion:
                return raw and self.comment(raw)
            return next((comment for comment in self.thread(raw) if comment["id"] == comment_id), None)

    def last_editor(self, comment_id):
        note = COMMENT_ID.fullmatch(self.checked(comment_id))[2]
        with shaped("a note's editor"):
            status, data, _ = self.request("POST", self.graphql, {"query": EDITOR_QUERY, "variables": {"id": f"gid://gitlab/Note/{note}"}},
                                           write=False)
            if status != 200 or data.get("errors"):
                raise ForgeError(f"POST /api/graphql: HTTP {status}, or a GraphQL error", status)
            editor = data["data"]["note"]["lastEditedBy"]
            return editor and str(editor["username"])

    def link(self, comment_id):
        return f"{self.page}#note_{COMMENT_ID.fullmatch(self.checked(comment_id))[2]}"

    @staticmethod
    def checked(comment_id):
        """Return a comment id, once it is one this adapter wrote. An id read from the state is not trusted."""
        if not isinstance(comment_id, str) or not COMMENT_ID.fullmatch(comment_id):
            raise ForgeError("a comment id in the state is not one this adapter wrote")
        return comment_id

    # Writing. Nothing here resolves a thread, approves, sets a reviewer state, or merges.

    def post_note(self, body):
        with shaped("a note"):
            return self.comment(self.send("POST", f"{self.mr}/notes", {"body": body}))

    def edit_comment(self, comment_id, body):
        self.send("PUT", f"{self.mr}/{self.checked(comment_id)}", {"body": body})

    def reply(self, thread_id, body):
        discussion, top = COMMENT_ID.fullmatch(self.checked(thread_id)).groups()
        if not discussion:
            raise ForgeError("a thread id in the state is not one this adapter wrote")
        with shaped("a note"):
            return self.comment(self.send("POST", f"{self.mr}/discussions/{discussion}/notes", {"body": body}), discussion, top)

    def set_status(self, sha, state, summary, url=None):
        if not SHA.fullmatch(sha):
            raise ForgeError("the status check needs a commit SHA")
        summary = one_line(summary)
        body = {"state": STATUS[state], "name": STATUS_NAME,
                "description": summary if len(summary) <= STATUS_CHARS else summary[:STATUS_CHARS - 1] + "…"}
        try:
            self.send("POST", f"{self.project}/statuses/{sha}", {**body, **({"target_url": url} if url else {})})
        except ForgeError as error:
            # GitLab refuses to set a pending status to pending again, as after a round that was killed.
            if not (state == "pending" and error.status == 400 and "Cannot transition status" in str(error)):
                raise

    def clear_drafts(self):
        """Delete the bot's own pending draft notes, and return how many other drafts this user has on the MR.

        `bulk_publish` posts every pending draft of the user. A draft with a finding marker is the bot's, left
        by a round that died. Any other draft is a person's unfinished comment: it is never deleted.
        """
        with shaped("a draft note"):
            drafts = [(int(raw["id"]), FINDING_MARKER.search(str(raw.get("note") or ""))) for raw in self.pages(f"{self.mr}/draft_notes")]
        for draft, own in drafts:
            if own:
                self.send("DELETE", f"{self.mr}/draft_notes/{draft}", missing=True)
        return sum(not own for _, own in drafts)

    def post_block(self, head, block):
        """Post one round: a draft note per comment, then one `bulk_publish` with the block's line as its note.

        A position needs the three SHAs of the MR version whose head is the round's head (its `diff_refs`),
        so a round still posts on its own head after a newer push. When a draft or the publish fails, the
        drafts are deleted, and the error makes the round incomplete.
        """
        with shaped("the versions of a merge request"):
            version = next((raw for raw in self.pages(f"{self.mr}/versions") if raw["head_commit_sha"] == head), None)
            if version is None:
                raise ForgeError("GitLab has no version of the merge request at the round's head")
            refs = {"base_sha": version["base_commit_sha"], "start_sha": version["start_commit_sha"], "head_sha": head}
            if not all(SHA.fullmatch(sha) for sha in refs.values()):
                raise ValueError
            shown = {raw["new_path"]: (raw["old_path"], hunks(raw.get("diff") or ""))
                     for raw in self.send("GET", f"{self.mr}/versions/{int(version['id'])}")["diffs"]}
        if self.clear_drafts():
            raise ForgeError("the credential's user has draft notes of its own on the merge request, and `bulk_publish` "
                             "would post them: publish or delete them, or give the bot a user of its own")
        try:
            for comment in block["comments"]:
                anchor, body = comment["anchor"], comment["body"]
                where = position(anchor, refs, shown)
                if where["position_type"] == "file":
                    body += ON_FILE.format(f"Line {anchor['line']} is" if anchor["startLine"] == anchor["line"]
                                           else f"Lines {anchor['startLine']}-{anchor['line']} are")
                self.send("POST", f"{self.mr}/draft_notes", {"note": body, "position": where})
            self.send("POST", f"{self.mr}/draft_notes/bulk_publish", {"note": block["body"]})
        except ForgeError:
            # A publish that failed in transit may have posted: then no draft is left, and the next round adopts the notes.
            with contextlib.suppress(ForgeError):
                self.clear_drafts()
            raise
        # Publishing gives the drafts new ids, so the bot's notes are found again by their markers.
        wanted, identity, ids = {comment["findingId"] for comment in block["comments"]}, self.identity(), {}
        for comment in self.comments():
            marker = FINDING_MARKER.search(comment["body"])
            if marker and marker[1] in wanted and comment["author"] == identity and comment["thread"] == comment["id"]:
                ids[marker[1]] = {"commentId": comment["id"], "threadId": comment["thread"]}
        return ids
