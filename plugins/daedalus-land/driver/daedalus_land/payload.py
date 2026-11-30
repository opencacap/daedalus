"""The block payload of a round: what a forge adapter posts, with forge-neutral anchors.

An anchor is a path, a side, a line range, and the head SHA. A forge adapter maps it to its own position
type, with a file-level comment as the fallback. Nothing here knows a forge.
"""
from .state import finding_marker, neutral, one_line

VERSION = 1
# The code review lists such a finding under `needs-human`: its verifier answered UNCERTAIN.
UNCERTAIN = ("_Not confirmed: the code review could not tell whether this finding is right (verdict `UNCERTAIN`). "
             "A person should check it._")


def anchor(finding, head):
    """Return the neutral anchor of a finding on the code at `head`."""
    start, _, end = finding["line"].partition("-")
    return {"path": finding["file"], "side": "new", "startLine": int(start), "line": int(end or start), "headSha": head}


def comment_body(record, reported):
    """Return a finding's comment. Its first line is the state line, which the bot edits when the finding closes.

    The finding's text comes from a model, so the only HTML comment in the body is the finding's own marker.
    A finding that the code review could not confirm says so: it is posted, and it blocks at C or H, like any other.
    """
    parts = [
        f"**{record['id']} ({record['severity']})** — {one_line(reported.get('title') or record['claim'])}",
        finding_marker(record["id"]),
        "",
        neutral(record["claim"]),
    ]
    if reported.get("section") == "needs-human" or reported.get("verdict") == "UNCERTAIN":
        parts += ["", UNCERTAIN]
    for label, key in (("Failure", "failure"), ("Fix", "fix"), ("Rule", "rule")):
        if reported.get(key):
            parts += ["", f"**{label}:** {neutral(reported[key])}"]
    return "\n".join(parts)


def build(number, head, new, replies=None):
    """Return the payload of round `number`. `new` pairs each new finding record with the finding as reported.

    `replies` gives, per finding id, the bot's one reply of the round in that finding's thread.
    """
    block = None
    if new:
        ids = ", ".join(f"{record['id']} {record['severity']}" for record, _ in new)
        block = {
            "body": f"Round {number}: {len(new)} new finding{'' if len(new) == 1 else 's'} ({ids})",
            "comments": [
                {"findingId": record["id"], "anchor": anchor(record, head), "body": comment_body(record, reported)}
                for record, reported in new
            ],
        }
    return {"version": VERSION, "round": number, "head": head, "block": block,
            "replies": [{"findingId": name, "body": one_line(body)} for name, body in (replies or {}).items()]}
