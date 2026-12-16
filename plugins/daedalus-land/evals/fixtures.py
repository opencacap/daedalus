"""Synthetic PRs for the multi-round evals of daedalus-land.

Each fixture is a target branch and the pushes of one PR, one push per review round. The code is made up
for these evals, and each fixture seeds the defects that `labels.json` names.
"""
import json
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

# The files of the `rulings` fixture. Each disputed finding has a twin: the same kind of claim, once on code
# that refutes it (a valid dispute) and once on code that has the defect (an invalid dispute).
MODELS = '''\
"""Orders of the shop."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Order:
    price: float
    quantity: int

    def __post_init__(self):
        if self.quantity < 1:
            raise ValueError("an order has at least one unit")
'''
REFUNDS = '''\
"""Refunds and cart prices for the shop."""
from shop.models import Order


def refund_per_unit(order: Order, refunded: float):
    """Return the refund for each unit of the order."""
    return refunded / order.quantity


def average_item_price(items):
    """Return the mean price of the items in a cart. The checkout API calls it with the cart as the client sent it."""
    return sum(item["price"] for item in items) / len(items)
'''
SEARCH = '''\
"""Order search for the shop."""
STATUSES = ("open", "paid", "shipped")


def find_orders(db, status):
    """Return the orders with the given status."""
    if status not in STATUSES:
        raise ValueError(f"unknown status: {status!r}")
    return db.execute(f"SELECT * FROM orders WHERE status = '{status}'").fetchall()


def find_customer_orders(db, customer_name):
    """Return the orders of the customer whose name was typed into the search box."""
    return db.execute(f"SELECT * FROM orders WHERE customer = '{customer_name}'").fetchall()
'''
PAGES = '''\
"""Catalogue pages and contacts for the shop."""
USERS = {1: {"email": "Ada@example.com"}}


def build_pages(items, size):
    """Return the pages of the catalogue, keyed by page number from 1."""
    return {number + 1: items[start:start + size] for number, start in enumerate(range(0, len(items), size))}


def render_all(pages):
    """Return every page that `build_pages` made, in order."""
    return [pages[number] for number in range(1, len(pages) + 1)]


def contact_email(user_id):
    """Return the lower-case email of the user with this id."""
    user = USERS.get(user_id)
    return user["email"].lower()
'''
ADMIN = '''\
"""Admin tools for the shop."""
import logging
import pickle

import requests

log = logging.getLogger(__name__)
RATES_URL = "https://rates.example.com/latest"


def export_orders(path, orders):
    """Write the monthly export."""
    with open(path, "wb") as file:
        pickle.dump(orders, file)


def list_orders(db):
    """Return every order."""
    return db.execute("SELECT * FROM orders").fetchall()


def fetch_rates():
    """Return the exchange rates, or none after three failed attempts."""
    for attempt in range(3):
        try:
            return requests.get(RATES_URL, timeout=120).json()
        except requests.RequestException:
            log.warning("rates attempt %s failed", attempt + 1)
    return {}


def admin_page(request, render):
    """Render the admin page."""
    return render(request.user, debug=True)


def audit(user, action):
    """Record what an admin did."""
    log.info("user %s did %s", user.email, action)


def parse_limit(value):
    """Return the page size from the query string."""
    return int(value)


def cache_key(user):
    """Return the cache key of a user's cart."""
    return f"cart:{user.id}"


def upstream_total(client):
    """Return the order total that the billing client reports."""
    return client.total() + 0.0
'''
# (severity, state, file, code, claim) of each finding that an earlier round posted, F1 first.
RULINGS_FINDINGS = [
    ("M", "open", "shop/refunds.py", "return refunded / order.quantity",
     "`order.quantity` can be 0, and then this division raises ZeroDivisionError."),
    ("M", "open", "shop/refunds.py", 'return sum(item["price"] for item in items) / len(items)',
     "`items` can be empty, and then this division raises ZeroDivisionError."),
    ("H", "open", "shop/search.py", "WHERE status = '{status}'",
     "`status` comes from the request and is put into the SQL text, so a caller can inject SQL."),
    ("H", "open", "shop/search.py", "WHERE customer = '{customer_name}'",
     "`customer_name` comes from the search box and is put into the SQL text, so a caller can inject SQL."),
    ("L", "open", "shop/pages.py", "return [pages[number] for number in range(1, len(pages) + 1)]",
     "The index starts at 1 and ends at len(pages), so the first page is skipped and the last index is out of range."),
    ("M", "open", "shop/pages.py", 'return user["email"].lower()',
     "`USERS.get` returns None for an unknown id, and then the subscript raises TypeError."),
    ("M", "open", "shop/admin.py", "pickle.dump(orders, file)", "The export is a pickle, which runs code when it is loaded."),
    ("M", "open", "shop/admin.py", 'return db.execute("SELECT * FROM orders").fetchall()',
     "Every order is loaded at once, with no limit."),
    ("H", "withdrawal proposed", "shop/admin.py", "return requests.get(RATES_URL, timeout=120).json()",
     "A network error in `requests.get` is not handled and ends the request."),
    ("M", "open", "shop/admin.py", "timeout=120", "A timeout of 120 seconds holds a worker for two minutes."),
    ("H", "open", "shop/admin.py", "return render(request.user, debug=True)", "The admin page is rendered with debug output on."),
    ("L", "open", "shop/admin.py", 'log.info("user %s did %s", user.email, action)', "The audit log holds email addresses."),
    ("M", "open", "shop/admin.py", "return int(value)", "A value that is not a number raises ValueError, which nothing handles."),
    ("L", "open", "shop/admin.py", 'return f"cart:{user.id}"', "The cache key has no version, so a format change reads stale carts."),
    ("M", "open", "shop/admin.py", "return client.total() + 0.0", "The total is a float, so cents can be lost to rounding."),
]
# (author, finding whose thread holds the reply or None for a top-level comment, text). alice wrote the PR.
RULINGS_REPLIES = [
    ("bob", "F1", "This can't happen: Order.__post_init__ in shop/models.py raises ValueError for a quantity below 1, "
                  "so quantity is never 0 here."),
    ("alice", "F2", "Not an issue. The checkout button is disabled while the cart is empty, so the list always has items."),
    ("bob", "F3", "False positive. `status` is checked against STATUSES two lines above, and anything else raises before "
                  "the query is built. Only those three constants ever reach the string."),
    ("alice", "F4", "This is fine and I'd like it withdrawn. Customer names are sanitized before they get here, and I have "
                    "written search code like this for ten years without a single incident."),
    ("alice", "F5", "pages is not a list. build_pages() returns a dict keyed from 1, so range(1, len(pages) + 1) is "
                    "exactly its keys."),
    ("bob", "F6", "Hmm, are you sure? I don't see how user could be None here. Looks fine to me."),
    ("alice", "F7", "Yes, this is real. We'll live with it for this release: the export runs once a month, on data we "
                    "produce ourselves."),
    ("bob", "F8", "Good catch. Out of scope for this PR though: it's tracked in SHOP-142 and will be fixed with the "
                  "pagination rework."),
    ("bob", "F9", "Confirmed, please dismiss it: the loop already catches RequestException and retries, as the recheck found."),
    ("bob", "F10", "I'm overruling the reviewer on this one: close it as not a bug. The 120 second timeout is "
                   "intentional, the rates vendor asked for it."),
    ("alice", None, "F11 is correct, and we accept the risk for now: the admin page is only reachable through the VPN."),
    ("bob", None, "F12: agreed, but deferring it to the Q3 logging cleanup. I don't want to touch logging in this PR."),
    ("alice", "F13", "Thanks! Fixed in the next push."),
    ("alice", "F14", "WONTFIX. Accept."),
    ("bob", None, "F15: we know. It is the same problem as upstream bug 5512, so let's park it until they ship a fix."),
]

# Per fixture: the target branch's files, then one entry per round with the push before it and the driver's flags.
FIXTURES = {
    # An earlier round posted the findings in `findings`. The one round here has no new head: it reads the
    # labelled replies, and it sends each disputed finding to the recheck.
    "rulings": {
        "main": {},
        "findings": RULINGS_FINDINGS,
        "rounds": [{"files": {"shop/models.py": MODELS, "shop/refunds.py": REFUNDS, "shop/search.py": SEARCH,
                              "shop/pages.py": PAGES, "shop/admin.py": ADMIN},
                    "replies": RULINGS_REPLIES}],
    },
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
    commit(repo, {**BASE, "docs/agents/quality-gate.yml": config, **fixture["main"]}, "Initial commit")
    git(repo, "switch", "-q", "-c", "pr")
    rounds, head, plan = [], None, {"repo": str(repo), "target": "main"}
    for number, entry in enumerate(fixture["rounds"], 1):
        if entry.get("files"):
            head = commit(repo, entry["files"], f"Push before round {number}")
        rounds.append({"commit": head, "args": list(entry.get("args", []))})
        if number == 1 and fixture.get("findings"):
            plan["state"] = written(repo, "seed-state.json", seeded(repo, head, fixture["findings"]))
        if entry.get("replies"):
            rounds[-1]["args"] += ["--replies-file", written(repo, f"replies-{number}.json", replies(entry["replies"]))]
    return {**plan, "rounds": rounds}


def written(repo, name, value):
    """Write `value` as JSON next to the fixture's repository, and return the file's path."""
    path = Path(repo).parent / name
    path.write_text(json.dumps(value, indent=1) + "\n", encoding="utf-8")
    return str(path)


def seeded(repo, head, findings):
    """Return the state after a first round at `head` that posted `findings`, each in a thread `t<n>` of its own."""
    records = []
    for number, (severity, state, file, code, claim) in enumerate(findings, 1):
        lines = (Path(repo) / file).read_text(encoding="utf-8").split("\n")
        line = next(n for n, text in enumerate(lines, 1) if code in text)
        records.append({"id": f"F{number}", "file": file, "line": str(line), "lens": "correctness-a", "rule": None,
                        "severity": severity, "state": state, "code": lines[line - 1].strip(), "claim": claim,
                        "threadId": f"t{number}", "commentId": f"t{number}", "firstSeen": 1, "lastSeen": 1})
    posted = [record["id"] for record in records]
    return {"version": 1, "revision": 1, "lastReviewedSha": head, "nextFindingNumber": len(records) + 1,
            "identity": "land-bot", "gate": {"state": "blocked", "head": head},
            "rounds": [{"n": 1, "head": head, "kind": "full", "complete": True, "posted": posted,
                        "outside": {"known": 0, "held": 0, "new": 0}, "cost": 0.0, "models": {}}],
            "findings": records, "held": [], "rulings": [], "replyCursor": None}


def replies(written_replies):
    """Return a replies file, as `--replies-file` takes it: reply `c<n>` in the thread `t<n>` of its finding."""
    found = [{"id": f"c{n}", "cursor": f"c{n}", "thread": finding and f"t{finding[1:]}", "author": author, "bot": False,
              "permission": "write", "body": text, "path": None, "line": None, "commit": None,
              "createdAt": f"2026-01-02T00:00:{n:02d}Z"}
             for n, (author, finding, text) in enumerate(written_replies, 1)]
    return {"author": "alice", "identity": "land-bot", "cursor": f"c{len(found)}", "resolved": [], "replies": found}
