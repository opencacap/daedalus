"""Synthetic PRs for the multi-round evals of daedalus-land.

Each fixture is a target branch and the pushes of one PR, one push per review round. The code is made up
for these evals, and each fixture seeds the defects that `labels.json` names.
"""
import os
import subprocess
from pathlib import Path

CONFIG = """\
path: {path}
models:
  review:
    full: {model}
    delta: {model}
  judge: {judge}
"""
BASE = {"README.md": "# Shop\n\nA small shop backend, made up for review evals.\n", "shop/__init__.py": ""}

# The texts below are files of the fixture repositories. Nothing here runs them. Their defects are seeded
# on purpose: the off-by-one, and `eval` on customer input with a division on the same line.
ORDERS = '''\
"""Order totals for the shop."""


def order_total(prices, quantities):
    """Return the total price of an order: each price times its quantity."""
    total = 0
    for i in range(len(prices) - 1):
        total += prices[i] * quantities[i]
    return total


def average_discount(formula, items):
    """Return the average discount per item.

    `formula` is the discount expression the customer typed at checkout, such as "5 + 2". It gives the
    discount for the whole order.
    """
    return eval(formula) / len(items)
'''
# The same code under three new lines, so every finding of round 1 moves down.
ORDERS_MOVED = ORDERS.replace(
    '"""Order totals for the shop."""\n', '"""Order totals for the shop."""\nimport logging\n\nlog = logging.getLogger(__name__)\n')

COUPONS = '''\
"""Coupons for the shop."""

COUPONS = {"WELCOME": 10, "VIP": 25}


def coupon_percent(code):
    """Return the discount percent of a coupon code, or None for an unknown code."""
    return COUPONS.get(code)


def apply_coupon(price, code):
    """Return the price after the coupon's discount."""
    percent = coupon_percent(code)
    return price - price * percent / 100


def split_bill(total, people):
    """Return what each person pays when `people` share the bill equally."""
    return total / (people - 1)
'''
# A guard above the flagged line fixes apply_coupon() without touching it. split_bill() is as it was.
# best_coupon() is new, and it picks the lowest discount.
COUPONS_GUARDED = COUPONS.replace(
    "    percent = coupon_percent(code)\n",
    "    percent = coupon_percent(code)\n    if percent is None:\n        return price\n",
) + '''

def best_coupon(codes):
    """Return the code with the highest discount percent among `codes`. `codes` is never empty."""
    return min(codes, key=lambda code: COUPONS.get(code, 0))
'''

INVENTORY = '''\
"""Stock levels for the shop."""

STOCK = {"apple": 12, "pear": 0}


def in_stock(item):
    """Return True when at least one unit of the item is in stock."""
    return STOCK.get(item, 0) >= 0
'''
INVENTORY_PR = INVENTORY + '''

def can_order(item, count):
    """Return True when the item is in stock and `count` units of it can be ordered."""
    return in_stock(item) and STOCK.get(item, 0) >= count
'''
# The PR now edits the line of the target's defect, and keeps the defect.
INVENTORY_REACHED = INVENTORY_PR.replace("STOCK.get(item, 0) >= 0", "STOCK.get(item.strip(), 0) >= 0")

# Per fixture: the target branch's files, then one entry per round with the push before it and the driver's flags.
FIXTURES = {
    # Round 2 is a full round after a push that only moves the code: every finding of round 1 comes back.
    "repeats": {
        "main": {},
        "rounds": [
            {"files": {"shop/orders.py": ORDERS}},
            {"files": {"shop/orders.py": ORDERS_MOVED}, "args": ["--full"]},
        ],
    },
    # Round 2 is a delta round after a fix outside the anchor of one finding. The other finding is untouched.
    "recheck": {
        "main": {},
        "rounds": [
            {"files": {"shop/coupons.py": COUPONS}},
            {"files": {"shop/coupons.py": COUPONS_GUARDED}},
        ],
    },
    # The defect is on the target's code. Round 2 reviews the same head again, and round 3 follows a push that edits the defect's line.
    "held": {
        "main": {"shop/inventory.py": INVENTORY},
        "rounds": [
            {"files": {"shop/inventory.py": INVENTORY_PR}},
            {"args": ["--full"]},
            {"files": {"shop/inventory.py": INVENTORY_REACHED}},
        ],
    },
}

# Fixed names and dates, so a fixture always has the same commits, and no config of the person who runs it.
GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "Eval", "GIT_AUTHOR_EMAIL": "eval@example.com", "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
    "GIT_COMMITTER_NAME": "Eval", "GIT_COMMITTER_EMAIL": "eval@example.com", "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
}


def git(repo, *args):
    done = subprocess.run(["git", *args], cwd=repo, env=GIT_ENV, capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"git {' '.join(args)} failed in {repo}: {done.stderr.strip()}")
    return done.stdout.strip()


def commit(repo, files, message):
    for path, text in files.items():
        target = Path(repo) / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def build(name, repo, model, judge, path):
    """Create the fixture's repository in the empty directory `repo`, and return its plan: the target and each round's commit.

    The review models come from the config on the target branch, which is where a round reads it.
    """
    fixture = FIXTURES[name]
    Path(repo).mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    config = CONFIG.format(model=model, judge=judge, path=path)
    commit(repo, {**BASE, "docs/agents/pr-review.yml": config, **fixture["main"]}, "Initial commit")
    git(repo, "switch", "-q", "-c", "pr")
    rounds, head = [], None
    for number, entry in enumerate(fixture["rounds"], 1):
        if entry.get("files"):
            head = commit(repo, entry["files"], f"Push before round {number}")
        rounds.append({"commit": head, "args": entry.get("args", [])})
    return {"repo": str(repo), "target": "main", "rounds": rounds}
