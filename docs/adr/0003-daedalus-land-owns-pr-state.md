---
status: accepted
---

# Code review stays stateless, and daedalus-land owns all PR state

`daedalus-core:code-review` reviews one diff and forgets it. A pull request needs more than that: later rounds that review only what changed, finding ids that stay the same from round to round, rulings from the author, a gate that says when the review is done, and a place to keep all of it between rounds. #38 puts every one of those in a separate plugin, `daedalus-land`, and leaves code review as it was. This is hard to reverse, and it looks odd without the reasons, so they are recorded here.

The other design was a code review that knows about PRs: a `--pr` mode that reads its earlier report, matches findings itself, and posts to the forge. It was rejected for three reasons.

- **Code review has other callers.** A developer runs it on a branch before any PR exists, an agent runs it on work in progress, and Codex runs it too. PR state would be dead weight for all of them, and every PR rule (which findings get an id, which block, what a ruling clears) would become a condition inside prompts that those callers also read.
- **PR rules must be code, not prompts.** The write order, compare-and-swap on the state, the delta, the first matching tier, and the gate have to give the same answer every time. Code review is a skill that a model follows. `daedalus-land`'s driver is a Python program, and it reaches a model only through a runner interface.
- **The two change at different speeds.** Lenses, verifiers, and the report format change with what the review finds. Forge APIs, state, and CI change with where it runs. One plugin for both would tie every forge fix to a review release.

## Decision

- `daedalus-core:code-review` knows nothing about PRs, rounds, finding ids, rulings, or forges. It gained four generic options that any caller can use (#39): `--json`, `--diff <patch>`, `--recheck <findings>`, and `--no-checks`. None of them carries state from one run to the next.
- An entry of `--recheck` may carry a `dispute`: any caller's unverified claim about that finding, which the verifier weighs against the code. `daedalus-land` puts a reply that argues against a finding there. Code review still knows nothing of rulings, rounds, or ids.
- `daedalus-land` owns everything that belongs to a PR: the round kind, the interdiff and the delta patch, `F<n>` ids, the state and the state comment, the block payload, and the gate. It calls code review as a black box through those options and reads only the `--json` report.
- The gate is computed from `daedalus-land`'s own finding states and the round's verification status. The verdict line of the code review is not read: it judges one diff, and the gate judges a PR.
- The state lives in the PR itself, in one hidden marker of a bot-owned state comment. There is no database, no local file, no CI artifact, and no git ref. A dry run reads the state from a file instead.
- In CI, the review job cannot write to the forge, so it hands the publish job a copy of the new state inside the dry-run artifact. That copy lasts one run and is never read as state. The publish job reads the state comment again and posts only when its revision is still the one the round started from, so the state comment stays the only source of truth.
- `daedalus-land` depends on `daedalus-core`, never the other way round.

## Consequences

- A finding has two names. Code review tags it for one run (`H1`), and the tag restarts with every run. `daedalus-land` gives it an id when it posts it (`F7`), and the id never changes. Run tags never appear in posted text.
- `daedalus-land` cannot ask code review for anything PR-shaped. Whatever a round needs must be expressible as a patch, a findings file, and flags. That is why a delta round builds its own patch and passes it through `--diff`, and why core's skip reason for the spec lens (`no spec available`) is replaced by `daedalus-land`'s own (`delta round`).
- A change to the `--json` report is a breaking change for `daedalus-land`. The report carries a `version`, and the driver refuses a `daedalus-core` older than the first one that has the options.
- Each round pays for a fresh code review session, even for a small delta. On a one-file synthetic PR, a delta round cost about as much as the full round, because a small review is mostly fixed cost.
- Core's two orchestrations from ADR 0001 stay in step for free: every option works on the skill path and on the Workflow path, and `daedalus-land` falls back from the second to the first when the Workflow tool is refused before any agent starts.
- The PR head is untrusted, and core cannot know that. `daedalus-land` is the one that reads its own config at the merge base, keeps the checkout's settings out of the review session, and limits the session's tools.
