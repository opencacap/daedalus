"""One review round: decide its kind, run the code review, assign finding ids, and build what the round emits.

A round reads the state and returns the next state, the block payload, the gate, the state comment body,
and a round report. It writes nothing but the delta patch, and it reaches a model only through the runner.
"""
import copy
import itertools
import json
import shlex
from pathlib import Path

from . import config, delta, gate, matching, payload, recheck, rulings, spec
from . import state as states
from .gitio import Stop, commit, fetch, merge_base
from .state import brief, money

PATCH_NAME = "delta.patch"
OVERLOAD_RETRIES = 2  # provisional: reruns of an overloaded call, on top of Claude Code's own retries
NO_SPEC_STOP = "Review stopped: no spec found"  # how the code review stops when it is given no spec and finds none


def reported_findings(report):
    """Return the findings of a code review report, or None when one of them is malformed."""
    found = report.get("findings")
    if not isinstance(found, list):
        return None
    for item in found:
        if not isinstance(item, dict) or item.get("severity") not in states.SEVERITIES:
            return None
        if not isinstance(item.get("file"), str) or not item["file"] or not states.LINE.fullmatch(str(item.get("line"))):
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
        "title": states.brief(reported.get("title") or ""),
        "threadId": None,
        "commentId": None,
        "firstSeen": round_number,
        "lastSeen": round_number,
    }


def review(runner, prompt, model, budget, path, calls):
    """Run the code review within what `calls` left of `budget`, and return its report, why the round is
    incomplete, and notes.

    A Workflow refused before any agent started is rerun once on the skill path. A review that names no
    spec and stops because the review config leads to none is rerun once with `--spec none`. An overloaded
    call is retried OVERLOAD_RETRIES times. Every call is appended to `calls`. A round that is incomplete
    posts nothing, so its report comes back with no finding.
    """
    # The classifier ran before the review, and what it spent is gone from the round's budget.
    nothing, notes, overloads, spent = {"findings": []}, [], 0, sum(call["costUsd"] for call in calls)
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
            return nothing, [f"{gate.BUDGET_REASON} ({money(spent)} of {money(budget)})"], notes
        if error == "refused" and workflow:
            notes.append(f"Workflow path refused before any agent started ({detail}); reran on the skill path")
            path = "skill"
        elif error == "overload" and overloads < OVERLOAD_RETRIES:
            overloads += 1
        elif not error and " --spec " not in prompt and isinstance(reply["json"], dict) and str(
                reply["json"].get("reason")).startswith(NO_SPEC_STOP):
            notes.append("the review config leads to no spec: reran with --spec none, so the spec lens did not run")
            prompt += " --spec none"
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


def over(calls, budget):
    """Return why the round is over its budget, or None."""
    spent = sum(call["costUsd"] for call in calls)
    return f"{gate.BUDGET_REASON} ({money(spent)} of {money(budget)})" if spent > budget else None


def judge(runner, model, budget, calls, reasons, step="judge", schema=matching.JUDGE_SCHEMA, name="matcher judge"):
    """Return the function that asks the matcher judge, within what is left of the round's budget.

    It returns the judge's reply, or None after it has added to `reasons` why the round is incomplete.
    The reply classifier is asked the same way, as step `classify` with its own schema.
    """
    def ask(prompt):
        for _ in range(OVERLOAD_RETRIES + 1):
            left = budget - sum(call["costUsd"] for call in calls)
            reply = runner(step, model, left, schema, prompt)
            calls.append({"step": step, "model": model, "path": None, "budgetUsd": left, "costUsd": reply["cost"],
                          "error": reply["error"], "denials": reply["denials"], "prompt": prompt})
            if reply["error"] != "overload":
                break
        if reply["error"]:
            reasons.append(over(calls, budget) or f"{name} failed: {reply['detail'] or reply['error']}")
            return None
        return reply["json"]
    return ask


def absorb(state, reported, matches, number):
    """Give each reported finding its place in `state`: an old id, a new id, or a held record.

    Returns the findings to post, each with the finding as reported; the count of findings outside the
    round; the ids of open findings that the review reported again inside the round; the lines for the
    round report; and one entry per reported finding, which says what became of it.
    """
    known = dict(matching.known(state))
    new, lines, again, seen = [], [], set(), []
    count = {"known": 0, "held": 0, "new": 0}
    held_number = itertools.count(1)  # a round may post one held finding and hold another: no key is given twice

    def post(found):
        item = record(found, state["nextFindingNumber"], number)
        state["nextFindingNumber"] += 1
        state["findings"].append(item)
        new.append((item, found))
        return item["id"]

    for index, found in enumerate(reported):
        key, tier = matches.get(index, (None, None))
        inside, old, severity, matched = not outside(found), known.get(key), found["severity"], key
        if old is None and inside:
            key, outcome = post(found), "posted"
        elif old is None:
            key, outcome = f"h{number}.{next(held_number)}", "held"
            state["held"].append(matching.held(found, key, number))
            count["new"] += 1
            if severity in gate.BLOCKING_SEVERITIES:
                lines.append(f"new {severity} finding outside this round at {found['file']}:{found['line']}: "
                             "consider a full round")
        elif "id" not in old and inside:
            # A delta reached a held finding: it is posted now, under a new id.
            state["held"].remove(old)
            key, outcome = post(found), "promoted"
            lines.append(f"{key}: first seen outside the delta in round {old['firstRound']}")
        elif "id" not in old:
            # A held finding takes the severity of its latest report.
            old.update(line=str(found["line"]), severity=severity)
            count["known"], count["held"], outcome = count["known"] + 1, count["held"] + 1, "known"
        else:
            outcome = "known"
            old.update(line=str(found["line"]), code=found.get("code") or old["code"], lastSeen=number)
            if old["state"] not in states.OPEN_STATES:
                ruled = "withdrawn" if old["state"] == "withdrawn" else f"ruled ({old['state']})"
                lines.append(f"{key} reported again: known, {ruled}")
            elif inside:
                again.add(key)
            if not inside:
                count["known"] += 1
            if severity != old["severity"] and inside:
                # Only a report inside the round, or a recheck, changes a finding's severity.
                lines.append(f"{key} {old['severity']}→{severity}")
                old["severity"] = severity
            elif severity != old["severity"]:
                lines.append(f"{key} reported as {severity} outside the delta")
        seen.append({
            "index": index, "file": found["file"], "line": str(found["line"]), "severity": severity,
            "lenses": found.get("lenses") or [], "title": found.get("title"), "code": found.get("code"),
            "claim": found.get("claim"), "inside": inside, "match": matched, "tier": tier, "outcome": outcome,
            "id": key,
        })
    return new, count, again, lines, seen


def seen_head(state, finding):
    """Return the head of the last round that saw `finding`, or None once that round has left the history."""
    return next((r["head"] for r in state["rounds"] if r["n"] == finding.get("lastSeen")), None)


def since(repo, target, seen, base, head):
    """Return the regions of the PR diff that changed since the head `seen`, or None when `seen` cannot be read."""
    seen_base = merge_base(repo, target, seen) if seen and (commit(repo, seen) or fetch(repo, seen)) else None
    return delta.interdiff(repo, seen_base, seen, base, head)["regions"] if seen_base else None


def plan(repo, target, state, base, head, full, disputed, resolved=()):
    """Decide the round's kind and say why. Returns the interdiff too, and the last reviewed head when it can be read.

    `full` says who or what asked for a full round, if anything did. `resolved` names the findings whose
    thread a person resolved since a verifier last saw them: like a dispute, that is reason enough for a
    delta round that only rechecks. With no baseline, everything the PR
    changes is new to the review, so the whole PR diff is the delta. A last reviewed head that the checkout
    lacks, as in a clone made after a rebase, is asked of the remote once.
    """
    old = state["lastReviewedSha"]
    old_base = merge_base(repo, target, old) if old and (commit(repo, old) or fetch(repo, old)) else None
    changed = delta.interdiff(repo, old_base or base, old if old_base else base, base, head)
    last = state["rounds"][-1] if state["rounds"] else None
    if full:
        return "full", f"requested {full}", changed, old_base and old
    if not old:
        return "full", "no baseline: no round has completed on this PR", changed, None
    if not old_base:
        return "full", f"no baseline: last reviewed head {old[:7]} cannot be fetched", changed, None
    if last and last["kind"] == "full" and not last["complete"] and last["head"] == head:
        # Nothing else remembers that a full round was asked for, and a skip here would pass the gate.
        return "full", f"the full round on {head[:7]} was incomplete", changed, old
    if not changed["files"] and not disputed and not resolved:
        return "skipped", f"no new changes since {old[:7]}", changed, old
    why = f"changes since {old[:7]}" if changed["files"] else "a new dispute" if disputed else "a resolved thread"
    return "delta", why, changed, old


def run_round(repo, target, state, options, runner, workdir):
    """Run one round on the checkout's HEAD against `target`.

    `options` has `full`, `budget`, `path`, `spec`, `replies` (what `rulings.read` takes as its source),
    `disputes` (for each disputed finding id, the reply that argues against it, on top of those the replies
    hold), `stateLimit` (the longest state comment the forge takes, in characters), and from a forge
    `notes`, `reasons`, and `hints` (what its gate summary adds: see `gate.decide`).
    """
    head = commit(repo, "HEAD")
    base = merge_base(repo, target, head) if head and commit(repo, target) else None
    if not base:
        raise Stop(f"target '{target}' and HEAD share no history, or one of them does not resolve to a commit")
    settings, config_path, notes = config.load(repo, base, head)
    notes = notes + list(options.get("notes") or [])  # what the forge adapter found when the round started
    before, state = state, copy.deepcopy(state)
    number = states.next_round(state)
    # `reasons` in the options say why the round cannot run at all, such as a state that someone else edited.
    calls, reasons = [], list(options.get("reasons") or [])
    # The classifier runs before the round has a kind, so it gets the smaller of the two budgets.
    classifier = judge(runner, settings["models"]["judge"], options.get("budget") or settings["budget"]["deltaUsd"],
                       calls, reasons, "classify", rulings.SCHEMA, "reply classifier")
    ruled = rulings.read(state, None if reasons else options.get("replies"), classifier, number, reasons)
    asked = {**(options.get("disputes") or {}), **ruled["disputes"]}
    disputes = {f["id"]: asked[f["id"]] for f in state["findings"] if f["state"] in states.OPEN_STATES and f["id"] in asked}
    # A resolve is no ruling, but it says someone thinks the finding is done: a verifier looks once per head.
    threads = set((options.get("replies") or {}).get("resolved") or []) if not reasons else set()
    resolved = {f["id"] for f in state["findings"]
                if f["state"] in states.OPEN_STATES and f["threadId"] in threads and seen_head(state, f) != head}
    full = "with --full" if options.get("full") else ruled["full"] and f"by {ruled['full']}"
    kind, why, changed, old = plan(repo, target, state, base, head, full, disputes, resolved)
    path = options.get("path") or settings["path"]
    model = settings["models"]["review"]["full" if kind == "full" else "delta"]
    budget = options.get("budget") or settings["budget"]["fullUsd" if kind == "full" else "deltaUsd"]

    lines, edited = matching.follow(repo, state, old, head, changed, base)
    lines = ruled["lines"] + lines
    due = recheck.due(state["findings"], changed["files"], disputes, resolved)
    # Read before `absorb` moves `lastSeen` of a finding reported again to this round, which has no head yet.
    looked = {item["id"]: seen_head(state, item) for item in due}

    prompt = None
    patch, known = Path(workdir) / PATCH_NAME, Path(workdir) / recheck.FILE_NAME
    for stale in (patch, known):
        stale.unlink(missing_ok=True)  # the directory may hold an earlier round
    if kind == "full":
        # A --spec of the command line wins. Otherwise the spec is the PR description and the spec repositories
        # of the config; with neither, the code review looks for the spec through the review config.
        named = options.get("spec")
        if not named and options.get("specDir") and not reasons:
            built, more, failed = spec.build(repo, head, settings["spec"]["repos"], options.get("pr"),
                                             options.get("gitAuth"), options["specDir"])
            notes, named = notes + more, built and shlex.quote(str(built))
            reasons.extend(failed)
        prompt = f"/daedalus-core:code-review {target} --json" + (f" --spec {named}" if named else "")
    elif kind == "delta" and (changed["patch"] or due):
        # With an empty patch the code review starts no finder and only rechecks.
        patch.write_text(changed["patch"], encoding="utf-8")
        prompt = f"/daedalus-core:code-review {target} --json --spec none --diff {shlex.quote(str(patch))}"
    if kind == "delta" and changed["files"] and not changed["patch"]:
        notes = notes + ["this push only removed lines the PR had added: no finder ran"]
    if prompt and due:
        known.write_text(json.dumps(recheck.entries(due, disputes), indent=2) + "\n", encoding="utf-8")
        prompt += f" --recheck {shlex.quote(str(known))}"
    if prompt:
        # The session may run git commands only (runner.REVIEW_TOOLS), and the sandbox hides the home
        # directory, so the project's checks cannot run here. They belong to its own hooks or CI.
        prompt += " --no-checks"

    report = {"findings": []}
    if prompt and not reasons:
        report, reasons, fallback = review(runner, prompt, model, budget, path, calls)
        notes = notes + fallback
    rechecked, missing = recheck.results(report, due) if not reasons else ({}, None)
    if missing:
        reasons.append(f"review failed: the report has no recheck result for {missing}")

    matches = None
    if not reasons:
        matches = matching.match(report["findings"], matching.known(state),
                                 judge(runner, settings["models"]["judge"], budget, calls, reasons))
        if matches is None and not reasons:
            reasons.append("matcher judge failed: the reply names no match")
        if not reasons and over(calls, budget):
            reasons.append(over(calls, budget))

    new, outside_count, seen, checked = [], {"known": 0, "held": 0, "new": 0}, [], []
    if not reasons:
        new, outside_count, again, more, seen = absorb(state, report["findings"], matches, number)
        lines += more
        windows = {}
        for item in due:
            entry, was = rechecked[item["id"]], item["state"]
            # A fix counts when it is in code that changed since a verifier or a review last saw the finding.
            # A finding outside earlier deltas was not looked at there, so their changes count too.
            seen_at = looked[item["id"]]
            if seen_at not in windows:
                window = since(repo, target, seen_at, base, head) if seen_at not in (old, head) else None
                windows[seen_at] = recheck.merged(changed["regions"], window or {})
            line = recheck.settle(item, entry, disputes.get(item["id"]), item["id"] not in edited,
                                  windows[seen_at], item["id"] in again, head)
            if line is None and item["id"] in resolved:
                line = f"{item['id']}: rechecked after its thread was resolved, {rulings.REJUDGED[item['state']]}"
            lines += [line] if line else []
            item["lastSeen"] = number
            checked.append({"id": item["id"], "result": entry["result"], "from": was, "to": item["state"]})
            rulings.rejudged(ruled, item, entry, head)
            if item["id"] in resolved and item["id"] not in disputes:
                rulings.resolved_reply(ruled, item, entry, head)
    lenses = report.get("lenses") or {}
    skipped = [
        {**lens, "reason": "delta round"} if kind == "delta" and lens.get("id") == "spec" else lens
        for lens in lenses.get("skipped") or []
    ]
    cost = sum(call["costUsd"] for call in calls)
    limit = options.get("stateLimit") or states.STATE_LIMIT

    def close(state, reasons, lines, new, outside_count, replies=None):
        """Add the round to `state`, decide the gate, and return what the round emits and whether its state fits."""
        # Reasons and notes can quote a model or a runner, and they go into the state comment. The publish
        # step takes MAX_NOTES of each, so the round cuts its own lists to that.
        reasons = states.capped([brief(reason) for reason in reasons])
        # One place stays free for the line on held findings that were dropped.
        said = states.capped([brief(note) for note in notes + lines], states.MAX_NOTES - 1)
        complete, n, spent = not reasons, number, cost
        last = state["rounds"][-1] if state["rounds"] else {}
        if (kind == "skipped" and complete and last.get("kind") == "skipped" and last["complete"] and last["head"] == head
                and all(state[key] == before[key] for key in ("findings", "held", "rulings"))):
            # The same head was skipped before and nothing happened since: a watch loop adds no record.
            n, spent = last["n"], last["cost"] + cost
            state["rounds"].pop()
        state["rounds"].append({
            "n": n, "head": head, "kind": kind, "complete": complete, "posted": [item["id"] for item, _ in new],
            "outside": outside_count, "cost": spent,
            "models": {"review": model} if any(call["step"] == "review" for call in calls) else {},
        })
        if complete:
            state["lastReviewedSha"] = head
        state["revision"] += 1
        decided = gate.decide(state["findings"], reasons, head, state["rulings"], options.get("hints"))
        state["gate"] = {"state": decided["state"], "head": head}
        # The comment is measured with the line that reports the drop, so it still fits with that line in it.
        # Posting writes the comment ids of each new finding into the state, so the comment keeps room for them.
        drop = "{} held finding{} dropped for state size".format
        dropped, fits = states.fit(
            state, lambda state: states.comment_body(state, decided, said + [drop(len(state["held"]), "s")], settings["post"]),
            limit - states.ID_ROOM_CHARS * len(new))
        said += [drop(dropped, "" if dropped == 1 else "s")] if dropped else []
        return fits, {
            "state": state,
            "payload": payload.build(n, head, new, replies),
            "gate": decided,
            "comment": states.comment_body(state, decided, said, settings["post"]),
            "report": {
                "round": n, "kind": kind, "reason": why, "target": target, "mergeBase": base, "head": head,
                "complete": complete, "reasons": reasons, "notes": said, "config": config_path, "path": path,
                "delta": kind != "full" and {"files": changed["files"], "lines": changed["lines"],
                                             "patch": PATCH_NAME if patch.exists() else None} or None,
                "lensesRun": lenses.get("run") or [], "lensesSkipped": skipped,
                "budgetUsd": budget, "costUsd": cost, "calls": calls,
                "matching": {f"tier{tier}": sum(1 for item in seen if item["tier"] == tier) for tier in (1, 2)},
                "findings": seen, "recheck": checked, "rulings": labels,
            },
        }

    labels = ruled["labels"]
    fits, result = close(state, reasons, lines, new, outside_count, ruled["replies"]) if not reasons else (False, None)
    if not fits:
        # An incomplete round posts nothing and leaves every finding and every ruling as it was.
        if not reasons:
            size = len(result["comment"]) + states.ID_ROOM_CHARS * len(new)
            reasons = [f"state over budget ({size} of {limit} characters)"]
        seen, checked, labels = [], [], []
        _, result = close(copy.deepcopy(before), reasons, [], [], {"known": 0, "held": 0, "new": 0})
    return result
