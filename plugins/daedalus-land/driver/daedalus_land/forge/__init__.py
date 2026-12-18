"""The forge adapter interface: all the driver asks of GitHub or GitLab, in forge-neutral types.

`connect(url, settings)` returns the adapter of the forge that the PR or MR URL names. The rest of the
driver calls only the operations in OPERATIONS, and reads only these shapes:

    pull request   {"head", "target", "targetSha", "author", "open", "draft", "fork", "title", "body"}
    comment        {"id", "thread", "author", "bot", "body", "path", "line", "commit", "createdAt"}
    reply          a comment, plus "permission": "write" | "read" | "none", and "cursor": the cursor after this reply
    anchor         {"path", "side": "new" | "old", "startLine", "line", "headSha"}, as `payload.anchor` builds it
    block          {"body", "comments": [{"findingId", "anchor", "body"}]}, as `payload.build` builds it
    gate state     "pending" | "pass" | "blocked" | "incomplete"

An id is an opaque string that only its adapter reads. A comment's `thread` is None for a top-level comment
on the PR, and the id of the thread's first comment for a comment on code, so a comment that starts a
thread has `thread == id`. `line` is `"<line>"` or `"<start>-<end>"`, as in a finding. `permission` is
`write` for someone who may give a ruling.

The operations:

    identity()                          the login of the configured credential
    pull_request()                      the PR
    commits()                           the SHA of every commit of the PR, as the forge lists them
    comments()                          every comment on the PR, oldest first
    replies(cursor)                     (the comments newer than `cursor`, oldest first, each with `permission`
                                        and its own `cursor`; the cursor after all of them)
    resolved()                          the ids of the threads that are resolved
    permission(user)                    "write" | "read" | "none"
    last_editor(comment_id)             the login of who last edited a comment, or None when nobody did
    read_comment(comment_id)            one comment, or None when it is gone
    post_note(body)                     a new top-level comment; returns it
    post_block(head, block)             one round's block; returns {finding id: {"commentId", "threadId"}}
    edit_comment(comment_id, body)      replace a comment's body
    reply(thread_id, body)              a reply in a thread; returns it
    set_status(sha, state, summary, url)  the status check of a commit
    link(comment_id)                    the comment's URL for a person
    git_auth(url)                       the HTTP header git fetches the repository at `url` with, or None when
                                        the credential cannot reach it (another host, or an App not installed)

and the attributes `commit_url`, the URL prefix for a commit SHA, `comment_limit`, the longest comment body
the forge takes, in characters, and `hints`, what the gate summary adds on this forge (see `gate.decide`).

No adapter has an operation that resolves a thread, approves, requests changes, or merges.

Everything a forge returns is untrusted. An adapter checks the shape of what it reads, and it never puts a
credential in a URL, an error, or a log.
"""
import base64
import http.client
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from ..gitio import SHA, Stop  # noqa: F401  (SHA: for the adapters)

OPERATIONS = ("identity", "pull_request", "commits", "comments", "replies", "resolved", "permission", "last_editor",
              "read_comment", "post_note", "post_block", "edit_comment", "reply", "set_status", "link",
              "git_auth")
# All provisional: see the README.
TIMEOUT_SECONDS = 30  # one HTTP call
READ_RETRIES = 2  # reruns of a read that failed in transit or with a 5xx; a write is never sent twice
RATE_RETRIES = 3  # reruns of a call the forge refused for its rate
RATE_WAIT_SECONDS = 60  # the wait before a rate-limited call is sent again, when the forge names none
MAX_RATE_WAIT_SECONDS = 300  # a longer wait than this ends the round
WRITE_INTERVAL_SECONDS = 1.0  # between two writes: GitHub allows about 80 a minute, GitLab.com 60 notes a minute
MAX_PAGES = 50  # of 100 items each
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
LOOPBACK = ("127.0.0.1", "localhost", "::1")
# What both adapters check or write in the same way.
BRANCH = re.compile(r"[A-Za-z0-9._/-]+")
HUNK = re.compile(r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")
# A comment on a whole file has no line, so its body ends with the line the finding is about.
ON_FILE = "\n\n_{} outside the PR's diff, so this comment is on the file._"
ON_FILE_LINE = re.compile(r"\n\n_Lines? (\d+(?:-\d+)?) (?:is|are) outside the PR's diff, so this comment is on the file\._\s*\Z")


class ForgeError(Stop):
    """A forge call failed. The message names the call and never a credential."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def basic_auth(user, token):
    """Return the header with which git sends `token` over HTTPS."""
    return "Authorization: Basic " + base64.b64encode(f"{user}:{token}".encode("utf-8")).decode("ascii")


def repository_path(web, url):
    """Return `owner/name` of the repository at `url` on the forge at `web`, or None for a URL elsewhere."""
    found = re.fullmatch(re.escape(web) + r"/([\w.-]+(?:/[\w.-]+)+)/?", url)
    path = found and found[1].removesuffix(".git")
    return path if path and not {".", ".."} & set(path.split("/")) else None


def checked_url(url, key):
    """Return `url` without a trailing slash, once it is safe to send a credential to.

    It must be https, with no credentials, query, or fragment in it. Plain http is taken only for this
    machine, which is where the tests' fake servers listen.
    """
    try:
        parts = urllib.parse.urlsplit(url if isinstance(url, str) else "")
        host = parts.hostname
    except ValueError:
        host = None
    safe = parts.scheme == "https" or parts.scheme == "http" and host in LOOPBACK if host else False
    if not safe or parts.username or parts.password or parts.query or parts.fragment:
        raise Stop(f"{key} must be an https URL with no credentials, query, or fragment")
    return url.rstrip("/")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect could carry the Authorization header to another host, so none is followed."""

    def redirect_request(self, *args, **kwargs):
        return None


class Client:
    """Sends JSON over HTTP with a timeout, bounded retries, and a pause between writes."""

    def __init__(self, sleep=time.sleep, clock=time.monotonic, timeout=TIMEOUT_SECONDS):
        self.sleep, self.clock, self.timeout = sleep, clock, timeout
        self.opener = urllib.request.build_opener(NoRedirect)
        self.last_write = None

    def request(self, method, url, headers, body=None, write=None):
        """Return (status, parsed JSON, headers) of one call. `write` is False for a POST that only reads."""
        write = method != "GET" if write is None else write
        data = None if body is None else json.dumps(body).encode("utf-8")
        where = f"{method} {urllib.parse.urlsplit(url).path}"
        failures = limited = 0
        while True:
            if write and self.last_write is not None:
                wait = self.last_write + WRITE_INTERVAL_SECONDS - self.clock()
                if wait > 0:
                    self.sleep(wait)
            request = urllib.request.Request(url, data=data, method=method, headers={
                **headers, **({"Content-Type": "application/json"} if data is not None else {})})
            status, problem = None, None
            try:
                with self.opener.open(request, timeout=self.timeout) as response:
                    status, reply, raw = response.status, response.headers, response.read(MAX_RESPONSE_BYTES + 1)
            except urllib.error.HTTPError as error:
                with error:
                    status, reply, raw = error.code, error.headers, error.read(MAX_RESPONSE_BYTES + 1)
            except (urllib.error.URLError, http.client.HTTPException, OSError) as error:
                problem = str(getattr(error, "reason", None) or error) or type(error).__name__
            if write:
                self.last_write = self.clock()
            if status in (429, 403) and (status == 429 or reply.get("Retry-After") or reply.get("X-RateLimit-Remaining") == "0"):
                # The forge refused the call for its rate, so nothing was written and it is safe to send again.
                after = reply.get("Retry-After") or ""
                wait = int(after) if after.isdigit() else RATE_WAIT_SECONDS
                if limited == RATE_RETRIES or wait > MAX_RATE_WAIT_SECONDS:
                    raise ForgeError(f"{where}: rate limited by the forge (retry after {wait} seconds)", status)
                limited += 1
                self.sleep(wait)
                continue
            if status is None or status >= 500:
                if not write and failures < READ_RETRIES:
                    failures += 1
                    self.sleep(failures)
                    continue
                raise ForgeError(f"{where}: {problem or f'HTTP {status}'}", status)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise ForgeError(f"{where}: the response is over {MAX_RESPONSE_BYTES} bytes", status)
            try:
                return status, json.loads(raw) if raw.strip() else None, reply
            except ValueError:
                raise ForgeError(f"{where}: HTTP {status} with a body that is not JSON", status) from None


def connect(url, settings, client=None, read_credential=None):
    """Return the adapter for the PR or MR at `url`. `settings` is the `forge` section of the config.

    `read_credential` is a reference to a token that takes the place of the config's credential, which is
    then never resolved: the review job of a CI setup holds a read-only token and no other.
    """
    from . import github, gitlab  # an adapter imports this module

    for name, adapter in (("github", github), ("gitlab", gitlab)):
        if adapter.matches(url):
            section = settings.get(name) or {}
            if read_credential and isinstance(section, dict):
                section = {**section, "credential": {"kind": "token", "token": read_credential}}
            return adapter.connect(url, section, client or Client())
    raise Stop("the URL is not a pull request the driver knows: expected https://<host>/<owner>/<repo>/pull/<number> "
               "or https://<host>/<group>/<project>/-/merge_requests/<number>")
