"""The block payload of a round: what a forge adapter posts, with forge-neutral anchors.

An anchor is a path, a side, a line range, and the head SHA. A forge adapter maps it to its own position
type, with a file-level comment as the fallback. Nothing here knows a forge.
"""
VERSION = 1


def anchor(finding, head):
    """Return the neutral anchor of a finding on the code at `head`."""
    start, _, end = finding["line"].partition("-")
    return {"path": finding["file"], "side": "new", "startLine": int(start), "line": int(end or start), "headSha": head}


def comment_body(record, reported):
    """Return a finding's comment. Its first line is the state line, which the bot edits when the finding closes."""
    parts = [
        f"**{record['id']} ({record['severity']})** — {reported.get('title') or record['claim']}",
        f"<!-- daedalus-land:{record['id']} -->",
        "",
        record["claim"],
    ]
    for label, key in (("Failure", "failure"), ("Fix", "fix"), ("Rule", "rule")):
        if reported.get(key):
            parts += ["", f"**{label}:** {reported[key]}"]
    return "\n".join(parts)


def build(number, head, new):
    """Return the payload of round `number`. `new` pairs each new finding record with the finding as reported."""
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
    return {"version": VERSION, "round": number, "head": head, "block": block}
