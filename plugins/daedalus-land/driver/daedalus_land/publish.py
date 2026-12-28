"""A round on a forge: read the PR review's state at the start, and publish the round at the end.

`read` gives a round its state: it resolves the identity, finds the state comment, refuses a state that
someone else edited, and adopts the bot's finding comments that the state does not record. `publish` posts
a dry-run directory in the write order:

    1. validate the directory          (it comes from the job that ran the model, so it is not trusted)
    2. read the state again            (compare-and-swap: a changed revision posts nothing)
    3. post the block, edit the first line of each finding that closed or reopened, and post the thread replies
    4. write the state comment, then archive the previous summary if the state moved
    5. set the status check

Both use only the forge adapter interface, so they are the same for every forge.
"""
import json
import re
from pathlib import Path

from . import gate, payload as payloads
from . import state as states
from .forge import ForgeError
from .gitio import SHA, Stop, show
from .state import CLOSED_STATES, FINDING_MARKER, OPEN_STATES, RULINGS, STATE_MARKER, brief, finding_marker

FIRST_LINE = re.compile(r"\*\*F(\d+) \((C|H|M|L)\)\*\* — (.*)")
CLOSED_LINE = re.compile(rf"({'|'.join(CLOSED_STATES)}) at [0-9a-f]{{7}}")
FILES = ("payload", "state", "gate", "round")
# All provisional: see the README.
MAX_FILE_BYTES = 4 * 1024 * 1024  # one file of a dry-run directory
MAX_BLOCK_COMMENTS = 300  # new findings in one round
MAX_COMMENT_CHARS = 10_000  # one finding comment, whatever the forge takes
MAX_PATH_CHARS = 1024
MAX_REPLY_CHARS = 1000  # the bot's reply in a thread: a fixed sentence and one reason or quote


class Rejected(Stop):
    """The dry-run directory is malformed or oversized. Nothing was sent to the forge."""


def code_at(repo, comment):
    """Return the code a comment is anchored to, from the commit it was posted on, or "" when git lacks it."""
    text = repo and comment["commit"] and comment["path"] and show(repo, comment["commit"], comment["path"])
    if not text or not comment["line"]:
        return ""
    start, _, end = comment["line"].partition("-")
    return "\n".join(text.split("\n")[int(start) - 1:int(end or start)])


def adopted(comment, number, round_number, repo):
    """Return the finding record of one of the bot's own comments, or None when it does not read as a finding.

    A comment shows less than a round knew: the record has no lens, and its code is what git has at the
    comment's anchor.
    """
    first, _, rest = comment["body"].partition("\n")
    header = FIRST_LINE.fullmatch(first.strip())
    if not header or int(header[1]) != number or not comment["path"]:
        return None
    closed = CLOSED_LINE.fullmatch(header[3])
    text = rest.partition("-->")[2]
    rule = re.search(r"^\*\*Rule:\*\* (.+)$", text, re.M)
    return {
        "id": f"F{number}", "file": comment["path"], "line": comment["line"] or "1", "lens": "",
        "rule": rule[1] if rule else None, "severity": header[2], "state": closed[1] if closed else "open",
        "code": code_at(repo, comment), "claim": re.split(r"\n\n(?:\*\*|_)", text, maxsplit=1)[0].strip(),
        "threadId": comment["thread"], "commentId": comment["id"], "firstSeen": round_number, "lastSeen": round_number,
    }


def read(adapter, repo=None, identity=None):
    """Return the PR, identity, state, comment id, reasons, notes and readable summaries for publishing.

    `comment` is the id of the state comment, or None. `reasons` says why the round must be incomplete.
    State and markers are read only from comments by `identity`, which is the credential's own unless the
    caller names the identity that posts. `repo` lets an adopted finding get its code back from git.
    """
    identity = identity or adapter.identity()
    pr = adapter.pull_request()
    comments = adapter.comments()
    own = [comment for comment in comments if comment["author"] == identity]
    holders = [comment for comment in own if comment["thread"] is None and STATE_MARKER in comment["body"]]
    readable = [(states.decode(comment["body"]), comment) for comment in holders]
    readable = [(state, comment) for state, comment in readable if state]
    # A failed write can leave more than one state comment: the latest revision is the state.
    state, holder = max(readable, key=lambda pair: pair[0]["revision"]) if readable else (None, holders[-1] if holders else None)

    if state and state.get("identity") not in (None, identity):
        raise Stop(f"forge identity changed: {states.one_line(state['identity'])} -> {identity}")
    for comment in comments if not holder else ():
        # A state comment of an identity that could post for the project means the credential was replaced.
        # Anyone can write a marker in a comment, so one from a person without write access counts as nothing.
        other = states.decode(comment["body"]) if comment["thread"] is None and comment["author"] != identity else None
        if other and other.get("identity") == comment["author"] and (
                comment["bot"] or adapter.permission(comment["author"]) == "write"):
            raise Stop(f"forge identity changed: {states.one_line(comment['author'])} -> {identity}")

    reasons, notes = [], []
    editor = holder and adapter.last_editor(holder["id"])
    if editor and editor != identity:
        # Nothing of an edited state is used, and nothing is written over it: a person has to look at it.
        fresh = {**states.new_state(), "identity": identity}
        return {"identity": identity, "pr": pr, "state": fresh, "comment": holder["id"],
                "reasons": [f"state edited by {states.one_line(editor)}"], "notes": notes}
    marked = {}
    for comment in own:
        # A finding's comment starts a thread, or is on the PR and names the file it is about.
        on_pr = comment["thread"] is None and comment["path"]
        marker = FINDING_MARKER.search(comment["body"]) if comment["thread"] == comment["id"] or on_pr else None
        if marker:
            marked.setdefault(int(marker[2]), comment)
    if holder and not state:
        notes.append("the state comment was unreadable: this is a full round, and finding numbers continue")
    elif not holder and marked:
        notes.append("the state comment was deleted: this is a full round, and finding numbers continue")
    state = state or states.new_state()
    state["identity"] = identity

    known = {finding["id"]: finding for finding in state["findings"]}
    adoptions = []
    for number, comment in sorted(marked.items()):
        finding = known.get(f"F{number}")
        if finding and not finding["commentId"]:
            finding.update({"commentId": comment["id"], "threadId": comment["thread"]})
        elif not finding:
            record = adopted(comment, number, states.next_round(state), repo)
            if record:
                state["findings"].append(record)
                adoptions.append(record["id"])
    state["findings"].sort(key=lambda finding: int(finding["id"][1:]))
    state["nextFindingNumber"] = max([state["nextFindingNumber"], *(number + 1 for number in marked)])
    if adoptions:
        notes.append(f"adopted {', '.join(adoptions)} from the bot's comments, which the state did not record")
    previous = next((note for old, note in readable if old["revision"] == state["revision"] - 1
                     and old.get("identity") == identity), None)
    return {"identity": identity, "pr": pr, "state": state, "comment": holder and holder["id"],
            "summary": holder if readable else None, "previous": previous,
            "reasons": reasons, "notes": notes}


def validated(directory, limit, hints=None):
    """Return the payload, the state, the gate, and the notes of a dry-run directory, or raise Rejected.

    `hints` are the forge adapter's, with which the round decided its gate.

    The directory may come from a job in which a model read untrusted code, so its schema and its size are
    checked before anything is sent: every finding comment holds its own marker and no other HTML comment,
    every anchor is on the round's head, and the gate is the one the state gives.
    """
    def check(condition, why):
        if not condition:
            raise Rejected(f"payload rejected: {why}")

    def only(value, where, *names):
        """An unknown key is rejected: no adapter may come to post a field that nothing here checked."""
        check(isinstance(value, dict) and sorted(value) == sorted(names), f"{where} must have exactly the keys {', '.join(names)}")

    files = {}
    for name in FILES:
        path = Path(directory) / f"{name}.json"
        try:
            check(path.stat().st_size <= MAX_FILE_BYTES, f"{name}.json is over {MAX_FILE_BYTES} bytes")
            files[name] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            check(False, f"{name}.json is missing or is not JSON")
        check(isinstance(files[name], dict), f"{name}.json is not an object")
    payload, state, decided, report = (files[name] for name in FILES)

    only(payload, "payload.json", "version", "round", "head", "block", "replies")
    head, number, block = payload.get("head"), payload.get("round"), payload.get("block")
    check(payload.get("version") == payloads.VERSION and type(number) is int and number > 0, "payload.json has no version 1 round")
    check(isinstance(head, str) and SHA.fullmatch(head), "the head is not a commit SHA")
    ids = []
    if block is not None:
        only(block, "the block", "body", "comments")
        check(isinstance(block, dict) and isinstance(block.get("body"), str) and isinstance(block.get("comments"), list),
              "the block has no body and comments")
        check(block["body"] == states.one_line(block["body"]) and 0 < len(block["body"]) <= states.REASON_CHARS,
              "the block's body is not one short line")
        check(0 < len(block["comments"]) <= MAX_BLOCK_COMMENTS, f"the block has no comment, or over {MAX_BLOCK_COMMENTS}")
        for comment in block["comments"]:
            only(comment, "a comment", "findingId", "anchor", "body")
            only(comment["anchor"], "an anchor", "path", "side", "startLine", "line", "headSha")
            finding_id, anchor, body = comment.get("findingId"), comment["anchor"], comment.get("body")
            check(isinstance(finding_id, str) and re.fullmatch(r"F[1-9]\d*", finding_id) and finding_id not in ids,
                  "a comment has no finding id of its own")
            ids.append(finding_id)
            path = anchor.get("path")
            check(isinstance(path, str) and 0 < len(path) <= MAX_PATH_CHARS and not path.startswith("/")
                  and ".." not in path.split("/") and not re.search(r"[\x00-\x1f\x7f]", path), f"{finding_id} has a bad path")
            check(anchor.get("side") in ("new", "old") and anchor.get("headSha") == head
                  and type(anchor.get("startLine")) is int and type(anchor.get("line")) is int
                  and 0 < anchor["startLine"] <= anchor["line"], f"{finding_id} has a bad anchor")
            check(isinstance(body, str) and len(body) <= min(MAX_COMMENT_CHARS, limit - states.ID_ROOM_CHARS),
                  f"the comment of {finding_id} is too long")
            check(body.count("<!--") == 1 and body.count("-->") == 1 and finding_marker(finding_id) in body,
                  f"the comment of {finding_id} must hold its own marker and no other HTML comment")

    check(state.get("version") == states.VERSION and type(state.get("revision")) is int and state["revision"] > 0
          and type(state.get("nextFindingNumber")) is int and isinstance(state.get("identity"), str),
          "state.json is not a state of version 1")
    findings, history = state.get("findings"), state.get("rounds")
    check(isinstance(findings, list) and isinstance(history, list) and history and isinstance(history[-1], dict),
          "state.json has no findings and rounds")
    for finding in findings:
        check(isinstance(finding, dict) and isinstance(finding.get("id"), str) and re.fullmatch(r"F[1-9]\d*", finding["id"])
              and finding.get("state") in OPEN_STATES + CLOSED_STATES and finding.get("severity") in states.SEVERITIES
              and all(key in finding for key in ("commentId", "threadId")), "state.json holds a malformed finding")
    last = history[-1]
    check(last.get("n") == number and last.get("head") == head and last.get("posted") == ids,
          "the state's last round is not the payload's round")
    check(set(ids) <= {finding["id"] for finding in findings if not finding["commentId"]},
          "the block holds a finding that the state does not have, or that is posted already")

    reasons = decided.get("reasons")
    check(isinstance(reasons, list) and len(reasons) <= states.MAX_NOTES and all(
        isinstance(reason, str) and reason == brief(reason) for reason in reasons), "gate.json has malformed reasons")
    ruled = state.get("rulings")
    check(isinstance(ruled, list) and all(
        isinstance(ruling, dict) and ruling.get("kind") in (*RULINGS, "reopen") and all(
            isinstance(ruling.get(key), str) and ruling[key] == brief(ruling[key]) for key in ("findingId", "reason", "user"))
        for ruling in ruled), "state.json holds a malformed ruling")
    check(decided == gate.decide(findings, reasons, head, ruled, hints) and state.get("gate") == {"state": decided["state"], "head": head}
          and last.get("complete") is (not reasons), "the gate is not the one the state gives")
    check(block is None or not reasons, "an incomplete round holds a block")
    replies, answered = payload["replies"], []
    check(isinstance(replies, list) and not (replies and reasons), "the replies are no list, or an incomplete round holds one")
    for reply in replies:
        # A reply is one line with no HTML comment in it, in the thread of a finding that an earlier round posted.
        only(reply, "a reply", "findingId", "body")
        check(reply["findingId"] in {finding["id"] for finding in findings if finding["commentId"]}
              and reply["findingId"] not in answered, "a reply is not the only one of a posted finding")
        answered.append(reply["findingId"])
        body = reply.get("body")
        check(isinstance(body, str) and 0 < len(body) <= MAX_REPLY_CHARS and body == states.one_line(body),
              f"the reply to {reply['findingId']} is not one short line")
    notes = report.get("notes")
    check(isinstance(notes, list) and len(notes) <= states.MAX_NOTES and all(isinstance(note, str) for note in notes),
          "round.json has malformed notes")
    return payload, state, decided, [brief(note) for note in notes]


def state_comment(adapter, state, decided, notes, post=None):
    """Return the state comment's body, with each finding id linked to its thread and each verified head to its
    commit, where the forge has room."""
    plain = states.comment_body(state, decided, notes, post)
    links = {finding["id"]: adapter.link(finding["commentId"]) for finding in state["findings"] if finding["commentId"]}
    visible, marker = states.comment_body(state, decided, notes, post, adapter.commit_url).rsplit(STATE_MARKER, 1)
    # The first alternatives take the line of the icon and the badge, and a link already made, whole, so nothing
    # in a URL becomes a link.
    visible = re.sub(r"^(?:<img |!\[\]\().*$|\[[^\]\n]*\]\([^)\s]*\)|\bF\d+\b",
                     lambda found: f"[{found[0]}]({links[found[0]]})" if found[0] in links else found[0], visible, flags=re.M)
    linked = visible + STATE_MARKER + marker
    return linked if len(linked) <= adapter.comment_limit else plain


def archived_summary(body, successor, commit_url, limit):
    """Keep the posted text and thread links, but retire the marker and bring each old row's Status and
    Resolution up to `successor`, the state that replaces it.

    A summary from before the Status column keeps its table as it was.
    """
    visible = body.rsplit(STATE_MARKER, 1)[0]
    intro, table, rest = visible.partition(states.ISSUE_TABLE + "\n")
    if not table:
        return visible
    rows, after = [], rest.split("\n")
    while after and after[0].startswith("|"):
        rows.append(after.pop(0))
    known = {finding["id"]: finding for finding in successor["findings"]}
    for url in (commit_url, None):
        lines = []
        for row in rows:
            # A title escapes its pipes, so only an unescaped pipe splits the cells.
            cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", row)[1:-1]]
            issue = re.match(r"\[?(F\d+)\b", cells[0]) if len(cells) == 5 else None
            finding = issue and known.get(issue[1])
            if finding:
                cells[2], cells[4] = states.STATUS_NAMES[finding["state"]], states.resolution(successor, finding, url)
            lines.append(f"| {' | '.join(cells)} |" if finding else row)
        archive = intro + table + "".join(line + "\n" for line in lines) + "\n".join(after)
        if len(archive) <= limit:
            return archive
    return visible


def archive_summary(adapter, summary, successor):
    body = archived_summary(summary["body"], successor, adapter.commit_url, adapter.comment_limit)
    adapter.edit_comment(summary["id"], body)


def close_comments(adapter, identity, before, state, head):
    """Edit the first line of the comment of each finding that this round closed, ruled on, or reopened.

    No thread is resolved.
    """
    was = {finding["id"]: finding["state"] for finding in before["findings"]}
    for finding in state["findings"]:
        old, new = was.get(finding["id"]), finding["state"]
        if old and old != new and CLOSED_STATES.count(old) + CLOSED_STATES.count(new) and finding["commentId"]:
            comment = adapter.read_comment(finding["commentId"])
            # The id comes from the state: only the bot's own comment with this finding's marker is edited.
            if comment and comment["author"] == identity and finding_marker(finding["id"]) in comment["body"]:
                rest = comment["body"].partition("\n")[2]
                adapter.edit_comment(comment["id"], f"**{finding['id']} ({finding['severity']})** — "
                                                    f"{new if new in CLOSED_STATES else 'reopened'} at {head[:7]}\n{rest}")


def publish(adapter, directory, post=None):
    """Post the round in a dry-run directory. Return {"posted", "gate", "reasons", "comment"}.

    `post` is the `post` section of the config, for the icon and the badge of the state comment.

    `comment` is None when the round is incomplete and no state comment exists yet: only the status is set.

    `posted` is False when the round did not reach the forge: the state was edited by someone else, it
    changed during the round, or it does not fit in a comment. The gate is then `incomplete`. A directory
    that is malformed raises Rejected before any request, and a forge failure partway raises ForgeError.
    A directory for a commit that is not one of this PR's raises Rejected before any write.
    """
    payload, state, decided, notes = validated(directory, adapter.comment_limit, adapter.hints)
    # The block, the state, and the status check all go to `head`, the one commit that `validated` checked.
    head, block = payload["head"], payload["block"]
    current = read(adapter)
    # The directory is untrusted, and so is the commit it names: without this, a round could put a passing
    # status on a commit of another branch. An earlier head of the PR counts, since a round may end after a push.
    if head != current["pr"]["head"] and head not in adapter.commits():
        raise Rejected("payload rejected: its head is not a commit of this pull request")
    before, reasons = current["state"], list(current["reasons"])
    if not reasons and state["identity"] != current["identity"]:
        raise Stop(f"forge identity changed: {states.one_line(state['identity'])} -> {current['identity']}")
    taken = block and min(int(comment["findingId"][1:]) for comment in block["comments"]) < before["nextFindingNumber"]
    if not reasons and (before["revision"] != state["revision"] - 1 or taken):
        reasons.append(f"the state changed during the round (revision {before['revision']} found, "
                       f"{state['revision'] - 1} expected)")
        if before["gate"]["head"] == head:
            # The round that won reviewed this same head, so its status check stands.
            return {"posted": False, "gate": None, "reasons": reasons, "comment": current["comment"]}
    if not reasons:
        # The round sized its state for this limit. The directory is not trusted, so it is measured again
        # here, and a state that would still have to lose a held finding or a round is refused.
        room = states.ID_ROOM_CHARS * len(block["comments"]) if block else 0
        if len(states.comment_body(state, decided, notes, post)) > adapter.comment_limit - room:
            reasons.append(f"the state does not fit in a comment of {adapter.comment_limit} characters")
    link = current["comment"] and adapter.link(current["comment"])
    if reasons:
        failed = {"state": "incomplete", "head": head, "summary": f"incomplete: {'; '.join(reasons)}",
                  "blocking": [], "reasons": reasons}
        adapter.set_status(head, "incomplete", failed["summary"], link)
        return {"posted": False, "gate": failed, "reasons": reasons, "comment": current["comment"]}
    if decided["state"] == "incomplete" and not current["comment"]:
        # No round has completed and an incomplete round holds no finding: the status check alone says why,
        # and the PR gets no state comment until there is something to keep.
        adapter.set_status(head, "incomplete", decided["summary"])
        return {"posted": True, "gate": decided, "reasons": [], "comment": None}

    comment = current["comment"]
    try:
        # An interrupted handoff leaves two markers. Repair it using the head that actually verified the fixes.
        previous = current["previous"]
        if previous and adapter.last_editor(previous["id"]) in (None, current["identity"]):
            archive_summary(adapter, previous, before)
        posted = adapter.post_block(head, block) if block else {}
        for finding in state["findings"]:
            finding.update(posted.get(finding["id"], {}))
        close_comments(adapter, current["identity"], before, state, head)
        threads = {finding["id"]: finding["threadId"] for finding in before["findings"]}
        for reply in payload["replies"]:
            # The thread comes from the state on the forge, never from the directory.
            if threads.get(reply["findingId"]):
                adapter.reply(threads[reply["findingId"]], reply["body"])
        body = state_comment(adapter, state, decided, notes, post)
        last = state["rounds"][-1]
        if current["summary"] and last["complete"] and last["kind"] != "skipped":
            # Never retire the only copy of the state before its successor exists.
            comment = adapter.post_note(body)["id"]
            archive_summary(adapter, current["summary"], state)
        elif comment:
            adapter.edit_comment(comment, body)
        else:
            comment = adapter.post_note(body)["id"]
    except ForgeError as error:
        # What was posted stays, and the next round adopts it. The head must not look reviewed.
        try:
            adapter.set_status(head, "incomplete", "incomplete: the round could not be posted", link)
        except ForgeError:
            pass
        raise ForgeError(f"the round was not posted in full, and the next round adopts what was: {error}", error.status) from None
    adapter.set_status(head, decided["state"], decided["summary"], adapter.link(comment))
    return {"posted": True, "gate": decided, "reasons": [], "comment": comment}
