"""One review round: decide its kind, run the code review, assign finding ids, and build what the round emits.

A round reads the state and returns the next state, the block payload, the gate, the state comment body,
and a round report. It writes nothing but the delta patch, and it reaches a model only through the runner.
"""
import copy
import re
import shlex
from pathlib import Path

from . import config, delta, gate, payload
from . import state as states
from .gitio import Stop, commit, merge_base
from .state import money

LINE = re.compile(r"\d+(-\d+)?")
SEVERITIES = ("C", "H", "M", "L")
PATCH_NAME = "delta.patch"
REASON_CHARS = 300  # provisional: the longest reason or note, which may quote a model
OVERLOAD_RETRIES = 2  # provisional: reruns of an overloaded call, on top of Claude Code's own retries


def brief(text):
    """Return a reason or a note on one line, with no marker in it, and cut to REASON_CHARS."""
    text = states.one_line(text)
    return text if len(text) <= REASON_CHARS else text[:REASON_CHARS - 1] + "…"


def reported_findings(report):
    """Return the findings of a code review report, or None when one of them is malformed."""
    found = report.get("findings")
    if not isinstance(found, list):
        return None
    for item in found:
        if not isinstance(item, dict) or item.get("severity") not in SEVERITIES:
            return None
        if not isinstance(item.get("file"), str) or not item["file"] or not LINE.fullmatch(str(item.get("line"))):
            return None
    return found


def outside(reported):
    """A finding outside the round's diff: on code that the diff under review did not add or change."""
    return reported.get("section") == "pre-existing" or reported.get("origin") == "pre-existing"


def record(reported, number, round_number):
    """Return the state record of a finding that this round posts."""
    return {
        "id": f"F{number}",
        "file": reported["file"],
        "line": str(reported["line"]),
        "lens": ", ".join(reported.get("lenses") or []),
        "rule": reported.get("rule"),
        "severity": reported["severity"],
        "state": "open",
        "code": reported.get("code") or "",
        "claim": reported.get("claim") or reported.get("title") or "",
        "threadId": None,
        "commentId": None,
        "firstSeen": round_number,
        "lastSeen": round_number,
    }


def review(runner, prompt, model, budget, path, calls):
    """Run the code review within `budget` and return its report, why the round is incomplete, and notes.

    A Workflow refused before any agent started is rerun once on the skill path. An overloaded call is
    retried OVERLOAD_RETRIES times. Every call is appended to `calls`. A round that is incomplete posts
    nothing, so its report comes back with no finding.
    """
    nothing, notes, overloads, spent = {"findings": []}, [], 0, 0.0
    while True:
        workflow = path == "workflow"
        reply = runner("review", model, budget - spent, None, prompt + (" --workflow" if workflow else ""), workflow)
        calls.append({"step": "review", "model": model, "path": path, "budgetUsd": budget - spent,
                      "costUsd": reply["cost"], "error": reply["error"], "denials": reply["denials"],
                      "prompt": prompt + (" --workflow" if workflow else "")})
        spent += reply["cost"]
        error, detail = reply["error"], reply["detail"]
        if error == "budget" or spent > budget:
            # The driver reads the cost after every call, so the budget holds even where the CLI's cap is soft.
            return nothing, [f"budget exceeded ({money(spent)} of {money(budget)})"], notes
        if error == "refused" and workflow:
            notes.append(f"Workflow path refused before any agent started ({detail}); reran on the skill path")
            path = "skill"
        elif error == "overload" and overloads < OVERLOAD_RETRIES:
            overloads += 1
        else:
            break
    if error == "usage-limit":
        return nothing, [f"usage limit, resets at {detail}" if detail else "usage limit, reset time unknown"], notes
    if error == "overload":
        return nothing, [f"model overloaded after {overloads + 1} attempts"], notes
    if error:
        return nothing, [f"review failed: {detail or error}"], notes
    report = reply["json"]
    if not isinstance(report, dict) or report.get("version") != 1 or report.get("status") not in ("reviewed", "stopped"):
        return nothing, ["review failed: the reply is not a code review report"], notes
    if report["status"] == "stopped":
        return nothing, [str(report.get("reason"))], notes
    if reported_findings(report) is None:
        return nothing, ["review failed: the report holds a malformed finding"], notes
    verification = report.get("verification") or {}
    if verification.get("status") != "COMPLETE":
        return nothing, list(verification.get("reasons") or ["the code review did not verify its findings"]), notes
    return report, [], notes


def plan(repo, target, state, base, head, full):
    """Decide the round's kind and say why. A delta round also gets its interdiff."""
    old = state["lastReviewedSha"]
    if full:
        return "full", "requested with --full", None
    if not old:
        return "full", "no baseline: no round has completed on this PR", None
    old_base = merge_base(repo, target, old) if commit(repo, old) else None
    if not old_base:
        return "full", f"no baseline: last reviewed head {old[:7]} cannot be fetched", None
    changed = delta.interdiff(repo, old_base, old, base, head)
    if not changed["files"]:
        return "skipped", f"no new changes since {old[:7]}", changed
    return "delta", f"changes since {old[:7]}", changed


def run_round(repo, target, state, options, runner, workdir):
    """Run one round on the checkout's HEAD against `target`.

    `options` has `full`, `budget`, `path`, `spec`, and from a forge `notes` and `reasons`.
    """
    head = commit(repo, "HEAD")
    base = merge_base(repo, target, head) if head and commit(repo, target) else None
    if not base:
        raise Stop(f"target '{target}' and HEAD share no history, or one of them does not resolve to a commit")
    settings, config_path, notes = config.load(repo, base, head)
    notes = notes + list(options.get("notes") or [])  # what the forge adapter found when the round started
    state = copy.deepcopy(state)
    number = len(state["rounds"]) + 1
    kind, why, changed = plan(repo, target, state, base, head, options.get("full"))
    path = options.get("path") or settings["path"]
    model = settings["models"]["review"]["full" if kind == "full" else "delta"]
    budget = options.get("budget") or settings["budget"]["fullUsd" if kind == "full" else "deltaUsd"]

    prompt = None
    patch = Path(workdir) / PATCH_NAME
    patch.unlink(missing_ok=True)  # the directory may hold an earlier round
    if kind == "full":
        prompt = f"/daedalus-core:code-review {target} --json --spec {options.get('spec') or 'none'}"
    elif kind == "delta" and changed["patch"]:
        patch.write_text(changed["patch"], encoding="utf-8")
        prompt = f"/daedalus-core:code-review {target} --json --spec none --diff {shlex.quote(str(patch))}"
    elif kind == "delta":
        # shortcut: no finder runs and nothing is rechecked, upgrade when the recheck of open findings lands
        notes = notes + ["this push only removed lines the PR had added: no finder ran, and no open finding was rechecked"]

    # `reasons` in the options say why the round cannot run at all, such as a state that someone else edited.
    calls, reasons, report = [], list(options.get("reasons") or []), {"findings": []}
    if prompt and not reasons:
        report, reasons, fallback = review(runner, prompt, model, budget, path, calls)
        notes = notes + fallback
    cost = sum(call["costUsd"] for call in calls)
    # Reasons and notes can quote a model or a runner, and they go into the state comment.
    reasons, notes = [brief(reason) for reason in reasons], [brief(note) for note in notes]

    new, outside_count = [], 0
    for reported in report["findings"]:
        if outside(reported):
            outside_count += 1
            continue
        new.append((record(reported, state["nextFindingNumber"], number), reported))
        state["nextFindingNumber"] += 1
    state["findings"] += [item for item, _ in new]
    lenses = report.get("lenses") or {}
    skipped = [
        {**lens, "reason": "delta round"} if kind == "delta" and lens.get("id") == "spec" else lens
        for lens in lenses.get("skipped") or []
    ]

    complete = not reasons
    state["rounds"].append({
        "n": number, "head": head, "kind": kind, "complete": complete, "posted": [item["id"] for item, _ in new],
        "outside": {"known": 0, "held": 0, "new": outside_count}, "cost": cost,
        "models": {"review": model} if calls else {},
    })
    if complete:
        state["lastReviewedSha"] = head
    state["revision"] += 1
    decided = gate.decide(state["findings"], reasons, head)
    state["gate"] = {"state": decided["state"], "head": head}
    return {
        "state": state,
        "payload": payload.build(number, head, new),
        "gate": decided,
        "comment": states.comment_body(state, decided, notes),
        "report": {
            "round": number, "kind": kind, "reason": why, "target": target, "mergeBase": base, "head": head,
            "complete": complete, "reasons": reasons, "notes": notes, "config": config_path, "path": path,
            "delta": changed and {"files": changed["files"], "lines": changed["lines"],
                                  "patch": PATCH_NAME if changed["patch"] else None},
            "lensesRun": lenses.get("run") or [], "lensesSkipped": skipped,
            "budgetUsd": budget, "costUsd": cost, "calls": calls,
        },
    }
