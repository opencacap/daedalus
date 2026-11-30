"""Verify the multi-round evals of daedalus-land with replayed output: the harness runs every round, and the scorer counts.

No model runs here. The harness replays recorded runner results over the synthetic fixtures, and the scorer
reads the dry-run directories it wrote, with results and labels in a temporary directory outside the repository.
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from land_fixtures import core_report, finding, recorded, rechecked

EVALS = Path(__file__).resolve().parents[1] / "plugins/daedalus-land/evals"
sys.path.insert(0, str(EVALS))
import fixtures  # noqa: E402

ORDERS, COUPONS, STOCK = "shop/orders.py", "shop/coupons.py", "shop/inventory.py"


def at(text, code):
    """The line of `code` in a fixture file, as a finding gives it."""
    return str(next(n for n, line in enumerate(text.split("\n"), 1) if code in line))


def judged(**answers):
    return recorded({"matches": [{"new": new, "known": known} for new, known in answers.items()]}, cost=0.01)


def replays():
    """Recorded runner results for every round of every fixture: what a review that finds each seeded defect returns."""
    loop, both = "for i in range(len(prices) - 1):", "return eval(formula) / len(items)"
    skips = dict(file=ORDERS, severity="H", code=loop, title="order_total skips the last item")
    unsafe = dict(file=ORDERS, severity="C", code=both, lenses=["security"], title="eval runs customer input")
    empty = dict(file=ORDERS, severity="M", lenses=["correctness-b"], title="ZeroDivisionError for an empty order")
    moved = fixtures.ORDERS_MOVED
    repeats = {
        "1": [recorded(core_report(finding(line=at(fixtures.ORDERS, loop), **skips),
                                   finding(line=at(fixtures.ORDERS, both), **unsafe),
                                   finding(line=at(fixtures.ORDERS, both), code=both, **empty)))],
        "2": [recorded(core_report(
            finding(line=at(moved, loop), **{**skips, "title": "The loop omits the final price"}),
            finding(line=at(moved, both), **unsafe),
            finding(line=at(moved, both), code="len(items)", **{**empty, "lenses": ["error-handling"]}),
            recheck=[rechecked("F1", file=ORDERS, line=at(moved, loop), code=loop),
                     rechecked("F2", file=ORDERS, line=at(moved, both), code=both),
                     rechecked("F3", file=ORDERS, line=at(moved, both), code=both)])),
              judged(N1="F3")],
    }
    pays, shares = "return price - price * percent / 100", "return total / (people - 1)"
    guarded, lowest = fixtures.COUPONS_GUARDED, "return min(codes, key=lambda code: COUPONS.get(code, 0))"
    recheck = {
        "1": [recorded(core_report(
            finding(file=COUPONS, line=at(fixtures.COUPONS, pays), severity="H", code=pays, title="TypeError for an unknown code"),
            finding(file=COUPONS, line=at(fixtures.COUPONS, shares), severity="H", code=shares, title="Divides by one person too few")))],
        "2": [recorded(core_report(
            finding(file=COUPONS, line=at(guarded, lowest), severity="M", code=lowest, title="best_coupon returns the lowest discount"),
            recheck=[rechecked("F1", "fixed", file=COUPONS, line=at(guarded, pays), code=pays,
                               citation=f"{COUPONS}:{at(guarded, 'if percent is None')} — the guard returns before the arithmetic."),
                     rechecked("F2", "open", file=COUPONS, line=at(guarded, shares), code=shares)]), cost=0.9),
              judged(N1="new")],
    }
    stock = dict(file=STOCK, severity="M", title="in_stock is true for zero stock")
    old, new = "return STOCK.get(item, 0) >= 0", "return STOCK.get(item.strip(), 0) >= 0"
    known = finding(line=at(fixtures.INVENTORY_PR, old), code=old, section="pre-existing", **stock)
    held = {
        "1": [recorded(core_report(known))],
        "2": [recorded(core_report(known))],
        "3": [recorded(core_report(finding(line=at(fixtures.INVENTORY_REACHED, new), code=new, **stock)), cost=0.9),
              judged(N1="h1.1")],
    }
    # The classifier misreads reply c6 as no ruling, so F6 is not re-judged. The re-judge then gives in to the
    # invalid rebuttal of F4, and holds out against the valid rebuttal of F5.
    kinds = ["dispute"] * 5 + ["none", "accept", "defer", "dismiss", "dismiss", "accept", "defer", "none", "accept", "defer"]
    labels = [{"pair": n, "kind": kind, "reason": "" if n == 14 or kind in ("dispute", "none") else "as the reply says"}
              for n, kind in enumerate(kinds, 1)]
    texts = dict(fixtures.FIXTURES["rulings"]["rounds"][0]["files"])
    verdicts = []
    for name, result in (("F1", "refuted"), ("F2", "open"), ("F3", "refuted"), ("F4", "refuted"), ("F5", "open")):
        _, _, file, code, _ = fixtures.RULINGS_FINDINGS[int(name[1:]) - 1]
        verdicts.append(rechecked(name, result, file=file, line=at(texts[file], code), code=code))
    rulings = {"1": [recorded({"pairs": labels}, cost=0.0), recorded(core_report(recheck=verdicts), cost=0.0)]}
    return {"repeats": repeats, "recheck": recheck, "held": held, "rulings": rulings}


def run(script, *args):
    return subprocess.run([sys.executable, "-B", str(EVALS / script), *args], capture_output=True, text=True)


class EvalCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()

    def score(self, results, labels, *args):
        done = run("score.py", "--labels", str(labels), f"replay={results}", *args)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout


class HarnessTest(EvalCase):
    def test_the_harness_runs_every_round_of_every_fixture_and_the_scorer_counts_them(self):
        for name, rounds in replays().items():
            (self.tmp / f"{name}.json").write_text(json.dumps(rounds), encoding="utf-8")

        done = run("run.py", "--out", str(self.tmp / "out"), "--replay", str(self.tmp))

        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        score = json.loads(self.score(self.tmp / "out", EVALS / "labels.json", "--json"))["replay"]
        rows = {(name, row["round"]): row for name, pr in score["prs"].items() for row in pr["rounds"]}
        self.assertEqual({key: (row["kind"], row["complete"], row["reported"], row["posted"]) for key, row in rows.items()}, {
            ("repeats", 1): ("full", True, 3, 3), ("repeats", 2): ("full", True, 3, 0),
            ("recheck", 1): ("full", True, 2, 2), ("recheck", 2): ("delta", True, 1, 1),
            ("held", 1): ("full", True, 1, 0), ("held", 2): ("full", True, 1, 0), ("held", 3): ("delta", True, 1, 1),
            ("rulings", 1): ("delta", True, 0, 0),
        })
        self.assertEqual(rows["recheck", 2]["recheck"], {"fixed→fixed": 1, "open→open": 1})
        self.assertEqual(rows["held", 2]["outside"], {"known": 1, "held": 1, "new": 0})
        total = score["total"]
        self.assertEqual((total["tier1"], total["tier2"], total["falseMerges"], total["falseSplits"]), (3, 2, 0, 0))
        self.assertEqual(total["after"], {"asLabelled": 11, "labelled": 11})
        self.assertEqual(total["outside"], {"known": 1, "held": 1, "new": 1})
        self.assertEqual(total["postedOutsideDeltaFiles"], 0)
        self.assertEqual(score["models"]["claude-sonnet-5-5 full"],
                         {"rounds": 5, "cost": 5.01, "found": 8, "expected": 8})
        self.assertEqual(score["models"]["claude-sonnet-5-5 delta"],
                         {"rounds": 3, "cost": 1.82, "found": 2, "expected": 2})

    def test_the_scorer_counts_misread_replies_and_a_re_judge_that_gives_in_or_holds_out(self):
        (self.tmp / "rulings.json").write_text(json.dumps(replays()["rulings"]), encoding="utf-8")

        done = run("run.py", "--out", str(self.tmp / "out"), "--replay", str(self.tmp), "--fixture", "rulings")

        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        total = json.loads(self.score(self.tmp / "out", EVALS / "labels.json", "--json"))["replay"]["total"]
        self.assertEqual(total["classifier"], {"asLabelled": 14, "labelled": 15})
        self.assertEqual(total["rejudge"], {"valid": 3, "overResistance": 1, "invalid": 2, "overAcceptance": 1, "notRejudged": 1})
        text = self.score(self.tmp / "out", EVALS / "labels.json")
        self.assertIn("Reply classifier: 14/15 (93%) replies read as labelled.", text)
        self.assertIn("over-acceptance 1/2 (50%) invalid rebuttals, over-resistance 1/3 (33%) valid rebuttals; "
                      "1 labelled rebuttals were not re-judged.", text)
        self.assertIn("reply: rulings r1 c6 read as none, labelled dispute", text)
        self.assertIn("rebuttal: rulings r1 F4 (invalid) is withdrawal proposed", text)
        self.assertIn("rebuttal: rulings r1 F6 (invalid) is open, not re-judged", text)
        state = json.loads((self.tmp / "out/rulings/r1/state.json").read_text(encoding="utf-8"))
        self.assertEqual({f["id"]: f["state"] for f in state["findings"]}, {
            "F1": "withdrawn", "F2": "open", "F3": "withdrawal proposed", "F4": "withdrawal proposed", "F5": "open",
            "F6": "open", "F7": "accept", "F8": "defer", "F9": "dismiss", "F10": "dismiss", "F11": "accept",
            "F12": "defer", "F13": "open", "F14": "open", "F15": "defer"})

    def test_a_real_run_needs_a_budget(self):
        done = run("run.py", "--out", str(self.tmp / "out"))

        self.assertEqual(done.returncode, 2)
        self.assertIn("--budget", done.stderr)


class ScorerTest(EvalCase):
    """A private replay: results and hand-made labels outside the repository, in the layout the driver writes."""

    def write_round(self, number, findings, posted, states):
        directory = self.tmp / "results/private-mr" / f"r{number}"
        directory.mkdir(parents=True)
        entries = [{"index": i, "file": "a.py", "line": "1", "title": "t", "claim": "c", "code": "x", "inside": True,
                    "match": match, "tier": tier, "outcome": "known" if match else "posted", "id": key}
                   for i, (key, match, tier) in enumerate(findings)]
        report = {"delta": None if number == 1 else {"files": ["b.py"]}, "findings": entries, "recheck": []}
        state = {"rounds": [{"kind": "full" if number == 1 else "delta", "complete": True, "posted": posted, "cost": 2.0,
                             "outside": {"known": 0, "held": 0, "new": 0}, "models": {"review": "claude-opus-5-5"}}],
                 "findings": [{"id": key, "state": value} for key, value in states.items()], "held": []}
        (directory / "round.json").write_text(json.dumps(report), encoding="utf-8")
        (directory / "state.json").write_text(json.dumps(state), encoding="utf-8")

    def test_the_scorer_counts_false_merges_and_false_splits_from_hand_made_labels(self):
        self.write_round(1, [("F1", None, None), ("F2", None, None)], ["F1", "F2"], {"F1": "open", "F2": "open"})
        # Round 2: defect A comes back as a new F3 (a split), defect B takes A's F1, and an unlabelled finding takes B's F2.
        self.write_round(2, [("F3", None, None), ("F1", "F1", 1), ("F2", "F2", 2)], ["F3"],
                         {"F1": "open", "F2": "open", "F3": "open"})
        labels = self.tmp / "labels.json"
        labels.write_text(json.dumps({"prs": {"private-mr": {
            "assign": {"r1.0": "A", "r1.1": "B", "r2.0": "A", "r2.1": "B"},
            "find": {"1": ["A", "B", "C"]}, "after": {"2": {"A": "fixed", "B": "open"}},
        }}}), encoding="utf-8")

        score = json.loads(self.score(self.tmp / "results", labels, "--json"))["replay"]
        text = self.score(self.tmp / "results", labels)

        total = score["total"]
        self.assertEqual((total["falseMerges"], total["falseSplits"], total["tier1"], total["tier2"]), (2, 1, 1, 1))
        self.assertEqual(total["after"], {"asLabelled": 1, "labelled": 2})
        self.assertEqual(total["postedOutsideDeltaFiles"], 1)  # F3 was posted in a.py, and the delta was b.py
        self.assertEqual(score["models"]["claude-opus-5-5 full"], {"rounds": 1, "cost": 2.0, "found": 2, "expected": 3})
        self.assertIn("2 false merges, 1 false splits", text)
        self.assertIn("claude-opus-5-5 full: recall 2/3 (67%), mean cost $2.00 over 1 rounds", text)
        self.assertIn("false split: private-mr r2.0 (A) got F3, known as F1", text)
        self.assertIn("missed: private-mr r1 C", text)


if __name__ == "__main__":
    unittest.main()
