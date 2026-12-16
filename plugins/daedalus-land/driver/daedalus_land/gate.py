"""The gate: one status for the PR's latest head, decided from daedalus-land's own finding states.

Core's `Verdict:` line is never read. Order: `blocked`, then `incomplete`, then `pass`.
"""
from .state import OPEN_STATES

BLOCKING_SEVERITIES = ("C", "H")
BUDGET_REASON = "budget exceeded"  # how the reason of a round that went over its budget starts
RULED = {"accept": "accepted", "defer": "deferred", "dismiss": "dismissed"}


def listed(findings):
    return ", ".join(f"{f['id']} {f['severity']}" for f in findings)


def ruled(findings, rulings):
    """Return the summary's parts on rulings: who cleared each C or H finding, and why. The latest ruling counts."""
    latest = {ruling["findingId"]: ruling for ruling in rulings}
    return [
        f"{f['id']} ({f['severity']}) {RULED[f['state']]} by {latest[f['id']]['user']}: {latest[f['id']]['reason']}"
        for f in findings
        if f["severity"] in BLOCKING_SEVERITIES and f["state"] in RULED and latest.get(f["id"], {}).get("kind") == f["state"]]


def decide(findings, reasons, head, rulings=(), hints=None):
    """Return the gate for `head`. `findings` are the posted findings; `reasons` say why the round is incomplete.

    A ruling closes its finding, so a ruled C or H finding does not block, and the summary names who ruled.
    `hints` are a forge adapter's own: `rulings`, which a blocked gate adds, and `budget`, the forge's way
    to raise the budget for one run, which a round over its budget adds after `--budget`.
    """
    hints = hints or {}
    still_open = [f for f in findings if f["state"] in OPEN_STATES]
    blocking = [f for f in still_open if f["severity"] in BLOCKING_SEVERITIES]
    if blocking:
        state, summary = "blocked", f"blocked: {len(blocking)} blocking ({listed(blocking)})"
        if reasons:
            summary += f"; round incomplete: {'; '.join(reasons)}"
    elif reasons:
        state, summary = "incomplete", f"incomplete: {'; '.join(reasons)}"
    else:
        state, summary = "pass", f"pass: 0 blocking, {len(still_open)} non-blocking open"
        if still_open:
            summary += f" ({listed(still_open)})"
    # The parts after the verdict, which the state comment shows under it.
    details = ruled(findings, rulings)
    if blocking and hints.get("rulings"):
        details.append(hints["rulings"])
    if any(reason.startswith(BUDGET_REASON) for reason in reasons):
        details.append("raise the budget for one run with `--budget`" + (f", or with {hints['budget']}" if hints.get("budget") else ""))
    return {
        "state": state,
        "head": head,
        "summary": summary + "".join(f"; {detail}" for detail in details),
        "blocking": [f["id"] for f in blocking],
        "reasons": list(reasons),
        "details": details,
    }
