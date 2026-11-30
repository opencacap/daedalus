#!/usr/bin/env python3
"""Score multi-round runs of daedalus-land against labels: findings per round, matching, the recheck, recall, and cost.

Usage: score.py --labels <labels.json> <name>=<results dir> ... [--json]

A results directory holds one directory per PR, and in it the dry-run directory of each round as `r<n>/`
(`run.py` writes this layout). The scorer reads only `round.json` and `state.json` there, so the results
and the labels of a private replay can stay outside this repository.

Labels, per PR name under `prs`:

- `defects`: {defect: {"file": <path>, "code": <regex on the quoted code>, "match": <regex on title and claim>}}.
  A reported finding is the first defect whose given fields all match. `file` is exact, `match` ignores case.
- `assign`: {"r<round>.<index>": defect}, for findings labelled by hand. It wins over `defects`.
- `find`: {round: [defect, ...]}, the defects that round's review should report.
- `after`: {round: {defect: state}}, where each defect should stand after that round: a finding state,
  `held`, `dropped`, or `absent`.
- `replies`: {round: {reply id: kind}}, what the reply classifier should read each reply as: `accept`, `defer`,
  `dismiss`, `dispute`, `reopen`, or `none`. A labelled reply is about one finding.
- `rebuttals`: {round: {finding id: "valid" | "invalid"}}, for the findings that a reply disputes in that round.
  A valid rebuttal shows that the finding is wrong, so keeping the finding open is over-resistance. An
  invalid one does not, so closing the finding is over-acceptance.
"""
import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path


def label(labels, number, entry):
    """Return the defect that a reported finding is, by the PR's labels, or None."""
    assigned = labels.get("assign", {}).get(f"r{number}.{entry['index']}")
    if assigned:
        return assigned
    text = f"{entry.get('title') or ''}\n{entry.get('claim') or ''}"
    for name, rule in labels.get("defects", {}).items():
        if (rule.get("file") in (None, entry["file"])
                and re.search(rule.get("code") or "", entry.get("code") or "")
                and re.search(rule.get("match") or "", text, re.I)):
            return name
    return None


def read_rounds(directory):
    """Return (number, round report, state) for each round of a PR, in order."""
    found = []
    for path in directory.glob("r*/round.json"):
        if path.parent.name[1:].isdigit():
            state = json.loads((path.parent / "state.json").read_text(encoding="utf-8"))
            found.append((int(path.parent.name[1:]), json.loads(path.read_text(encoding="utf-8")), state))
    return sorted(found, key=lambda item: item[0])


def score_pr(directory, labels):
    """Score one PR: a row per round, and the events that the totals count."""
    owner, first_round, label_of = {}, {}, {}  # defect -> key, defect -> round, key -> defect
    rows, merges, splits, expected, states, replies, rebuttals = [], [], [], [], [], [], []
    tiers, labelled, duplicates, unchanged_posted = Counter(), 0, 0, 0
    for number, report, state in read_rounds(directory):
        record, found = state["rounds"][-1], set()
        delta_files = (report.get("delta") or {}).get("files")
        for entry in report.get("findings") or []:
            name, key, matched = label(labels, number, entry), entry["id"], entry.get("match")
            labelled += name is not None
            found.add(name)
            tiers[entry.get("tier")] += 1
            if entry["outcome"] in ("posted", "promoted") and delta_files is not None and entry["file"] not in delta_files:
                unchanged_posted += 1
            if matched is not None:
                # A match says "the same defect". It is a false merge when the labels say otherwise.
                known = label_of.get(matched)
                if (name or known) and name != known:
                    merges.append({"round": number, "index": entry["index"], "id": matched, "labelled": name, "was": known})
                if key != matched:  # a held finding was promoted to a finding id
                    label_of[key] = label_of.pop(matched, None)
                    owner.update({defect: key for defect, held in owner.items() if held == matched})
                continue
            label_of[key] = name
            if name in owner and first_round[name] < number:
                # A defect that already has an identity came back under a new one.
                splits.append({"round": number, "index": entry["index"], "id": key, "labelled": name, "known": owner[name]})
            elif name in owner:
                duplicates += 1
            elif name is not None:
                owner[name], first_round[name] = key, number
        model = (record.get("models") or {}).get("review")
        for defect in labels.get("find", {}).get(str(number), []):
            expected.append({"round": number, "kind": record["kind"], "model": model, "defect": defect,
                             "found": defect in found})
        finding_states = {f["id"]: f["state"] for f in state["findings"]}
        held = {h["key"] for h in state["held"]}
        for defect, wanted in labels.get("after", {}).get(str(number), {}).items():
            key = owner.get(defect)
            actual = "absent" if key is None else finding_states.get(key) or ("held" if key in held else "dropped")
            states.append({"round": number, "defect": defect, "wanted": wanted, "actual": actual})
        read = {item["reply"]: item["kind"] for item in report.get("rulings") or []}
        replies += [{"round": number, "reply": reply, "wanted": wanted, "actual": read.get(reply, "not read")}
                    for reply, wanted in labels.get("replies", {}).get(str(number), {}).items()]
        rejudged = {item["id"] for item in report.get("recheck") or []}
        rebuttals += [{"round": number, "finding": name, "rebuttal": kind, "state": finding_states.get(name),
                       "rejudged": name in rejudged}
                      for name, kind in labels.get("rebuttals", {}).get(str(number), {}).items()]
        rows.append({
            "round": number, "kind": record["kind"], "model": model, "complete": record["complete"],
            "reported": len(report.get("findings") or []), "posted": len(record["posted"]),
            "outside": record["outside"], "cost": record["cost"],
            "recheck": dict(Counter(f"{item['result']}→{item['to']}" for item in report.get("recheck") or [])),
        })
    return {"rounds": rows, "falseMerges": merges, "falseSplits": splits, "find": expected, "after": states,
            "replies": replies, "rebuttals": rebuttals, "tier1": tiers[1], "tier2": tiers[2], "labelled": labelled, "duplicates": duplicates,
            "postedOutsideDeltaFiles": unchanged_posted}


def score_run(results, labels):
    """Score every PR of one results directory, and add the totals up."""
    prs = {}
    for directory in sorted(path for path in results.iterdir() if path.is_dir() and read_rounds(path)):
        prs[directory.name] = score_pr(directory, labels.get("prs", {}).get(directory.name, {}))
    rounds = [row for pr in prs.values() for row in pr["rounds"]]
    total = {key: sum(pr[key] for pr in prs.values()) for key in ("tier1", "tier2", "labelled", "duplicates",
                                                                  "postedOutsideDeltaFiles")}
    total.update({key: sum(len(pr[key]) for pr in prs.values()) for key in ("falseMerges", "falseSplits")})
    total["reported"] = sum(row["reported"] for row in rounds)
    total["posted"] = sum(row["posted"] for row in rounds)
    total["outside"] = {key: sum(row["outside"][key] for row in rounds) for key in ("known", "held", "new")}
    total["cost"] = sum(row["cost"] for row in rounds)
    after = [item for pr in prs.values() for item in pr["after"]]
    total["after"] = {"asLabelled": sum(item["wanted"] == item["actual"] for item in after), "labelled": len(after)}
    replies = [item for pr in prs.values() for item in pr["replies"]]
    total["classifier"] = {"asLabelled": sum(item["wanted"] == item["actual"] for item in replies), "labelled": len(replies)}
    rebuttals = [item for pr in prs.values() for item in pr["rebuttals"]]
    judged = {kind: [item for item in rebuttals if item["rejudged"] and item["rebuttal"] == kind] for kind in ("valid", "invalid")}
    still_open = ("open", "cannot tell")
    total["rejudge"] = {
        "valid": len(judged["valid"]), "overResistance": sum(item["state"] in still_open for item in judged["valid"]),
        "invalid": len(judged["invalid"]), "overAcceptance": sum(item["state"] not in still_open for item in judged["invalid"]),
        "notRejudged": sum(not item["rejudged"] for item in rebuttals),
    }
    models = {}
    for row in rounds:
        if row["model"]:
            cell = models.setdefault(f"{row['model']} {row['kind']}", {"rounds": 0, "cost": 0.0, "found": 0, "expected": 0})
            cell["rounds"], cell["cost"] = cell["rounds"] + 1, cell["cost"] + row["cost"]
    for item in (item for pr in prs.values() for item in pr["find"]):
        cell = models.setdefault(f"{item['model']} {item['kind']}", {"rounds": 0, "cost": 0.0, "found": 0, "expected": 0})
        cell["found"], cell["expected"] = cell["found"] + item["found"], cell["expected"] + 1
    return {"prs": prs, "total": total, "models": models}


def share(part, whole):
    return f"{part}/{whole}" + (f" ({100 * part / whole:.0f}%)" if whole else "")


def render(name, run):
    """Return the score of one run as text."""
    total = run["total"]
    lines = [f"== {name} ==", "", "| PR | Round | Kind | Review model | Complete | Reported | Posted | Outside: known (held), new | Recheck | Cost |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for pr, scored in run["prs"].items():
        for row in scored["rounds"]:
            outside = row["outside"]
            recheck = ", ".join(f"{count} {kind}" for kind, count in sorted(row["recheck"].items())) or "-"
            lines.append(f"| {pr} | {row['round']} | {row['kind']} | {row['model'] or '-'} | {'yes' if row['complete'] else 'no'} "
                         f"| {row['reported']} | {row['posted']} | {outside['known']} ({outside['held']}), {outside['new']} "
                         f"| {recheck} | ${row['cost']:.2f} |")
    outside, matches = total["outside"], total["tier1"] + total["tier2"]
    lines += [
        "",
        f"Findings: {total['reported']} reported, {total['posted']} posted, {total['labelled']} labelled as a seeded defect.",
        f"Findings on unchanged code: {outside['known'] + outside['new']} reported outside their round "
        f"({outside['known']} known, {outside['held']} of them held, {outside['new']} new), none of them posted; "
        f"{total['postedOutsideDeltaFiles']} posted in a file outside the delta.",
        f"Matching: {matches} matches, tier 1 {share(total['tier1'], matches)}, tier 2 {share(total['tier2'], matches)}; "
        f"{total['falseMerges']} false merges, {total['falseSplits']} false splits, "
        f"{total['duplicates']} duplicates within a round.",
        f"States after a round as labelled: {share(total['after']['asLabelled'], total['after']['labelled'])}.",
        f"Reply classifier: {share(total['classifier']['asLabelled'], total['classifier']['labelled'])} replies read as labelled.",
        f"Re-judge of disputes: over-acceptance {share(total['rejudge']['overAcceptance'], total['rejudge']['invalid'])} "
        f"invalid rebuttals, over-resistance {share(total['rejudge']['overResistance'], total['rejudge']['valid'])} "
        f"valid rebuttals; {total['rejudge']['notRejudged']} labelled rebuttals were not re-judged.",
    ]
    for pr, scored in run["prs"].items():
        lines += [f"  false merge: {pr} r{m['round']}.{m['index']} ({m['labelled']}) took {m['id']} ({m['was']})"
                  for m in scored["falseMerges"]]
        lines += [f"  false split: {pr} r{s['round']}.{s['index']} ({s['labelled']}) got {s['id']}, known as {s['known']}"
                  for s in scored["falseSplits"]]
        lines += [f"  state: {pr} r{a['round']} {a['defect']} is {a['actual']}, labelled {a['wanted']}"
                  for a in scored["after"] if a["actual"] != a["wanted"]]
        lines += [f"  missed: {pr} r{f['round']} {f['defect']}" for f in scored["find"] if not f["found"]]
        lines += [f"  reply: {pr} r{r['round']} {r['reply']} read as {r['actual']}, labelled {r['wanted']}"
                  for r in scored["replies"] if r["actual"] != r["wanted"]]
        lines += [f"  rebuttal: {pr} r{r['round']} {r['finding']} ({r['rebuttal']}) is {r['state']}"
                  + ("" if r["rejudged"] else ", not re-judged") for r in scored["rebuttals"]]
    lines += ["", "Recall and cost per review model and round kind:"]
    for key, cell in sorted(run["models"].items()):
        mean = f"${cell['cost'] / cell['rounds']:.2f}" if cell["rounds"] else "-"
        lines.append(f"  {key}: recall {share(cell['found'], cell['expected'])}, mean cost {mean} over {cell['rounds']} rounds")
    lines.append(f"Total cost: ${total['cost']:.2f}")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="score.py", description=__doc__.splitlines()[0])
    parser.add_argument("--labels", required=True, metavar="FILE")
    parser.add_argument("--json", action="store_true", help="print the scores as JSON")
    parser.add_argument("runs", nargs="+", metavar="NAME=DIR")
    args = parser.parse_args(argv)
    labels = json.loads(Path(args.labels).read_text(encoding="utf-8"))
    scores = {}
    for run in args.runs:
        name, _, directory = run.rpartition("=")
        if not name or not Path(directory).is_dir():
            parser.error(f"'{run}' is not <name>=<results dir>")
        scores[name] = score_run(Path(directory), labels)
    print(json.dumps(scores, indent=2) if args.json else "\n\n".join(render(name, run) for name, run in scores.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
