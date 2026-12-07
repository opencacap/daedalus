# Code review

Install just the reviewer in Claude Code with `/plugin install daedalus-core --marketplace opencacap/daedalus`, or follow the [Codex install guide](../../README.md#install) and select `daedalus-core@daedalus`. Core does not install session rules. Run `/daedalus-core:setup` only if you want to configure repo checks or spec sources.

`/daedalus-core:code-review` reviews a branch and reports; it never edits files, posts comments, or merges. Read-only sub-agents look for defects through separate lenses: correctness (two passes), security, error handling, standards, spec, tests, types, comments, and stack (the `*-patterns` and `*-coding-standards` skills of the installed `daedalus-*` stack plugins). A fresh sub-agent re-derives each finding from the code. The report ranks confirmed findings C/H/M/L, gives a blocking verdict and a separate verification status (incomplete when a check failed or did not run, or a finder or verifier returned no result), and lists the lenses that ran, the lenses that were skipped and why, and any gap in scope.

```text
/daedalus-core:code-review                         # the merge-base with the default branch to HEAD
/daedalus-core:code-review develop                 # the merge-base with develop to HEAD
/daedalus-core:code-review --uncommitted           # also staged, unstaged, and untracked changes
/daedalus-core:code-review --spec #12              # the spec: a file path, an issue, or none
/daedalus-core:code-review --workflow              # Claude Code: run the agents through the Workflow script
/daedalus-core:code-review --json                  # reply with one JSON object
/daedalus-core:code-review --diff delta.patch      # review this patch, not the whole branch diff
/daedalus-core:code-review --recheck known.json    # also re-verify the known findings in this file
/daedalus-core:code-review --no-checks             # skip the review config's check commands
```

Without `--spec`, the review takes the spec from issue references in the commit messages, then from the review config, then from a file in `docs/`, `specs/`, `spec/`, or `.scratch/` named after the branch. If it finds none, it asks you.

## Options for scripts

Four options let a script or another tool drive the review. Each works the same with and without `--workflow`.

- **`--json`**: the whole reply is one JSON object with the verdict, the verification status, the findings, and the rest of the report. A review that stops replies `{"version": 1, "status": "stopped", "reason": "Review stopped: ..."}`. The review never asks for a spec: where it would ask, it stops and says to pass `--spec`. See [the JSON format](skills/code-review/references/json-report.md).
- **`--diff <patch-file>`**: reviews this patch in place of the diff from the merge-base to HEAD. The patch's `+` and context lines must match HEAD. Only its `+` and `-` lines are the change, so a finding on any other code, a context line included, is pre-existing. The review config is still read at the merge-base. It cannot be combined with `--uncommitted`.
- **`--recheck <findings-file>`**: re-verifies known findings beside the review, each with a fresh sub-agent. The file is a JSON array of findings with the fields of the JSON report's findings (`id`, `file`, `line`, `code`, `claim`, `rule`). An entry may carry a `dispute`, an argument against the finding, which the sub-agent checks against the code as an unverified claim. Each result is `fixed`, `open`, `refuted`, or `cannot tell`, with the current location, the current code, and a citation. The results are in the report's "Recheck" section, or in `recheck` with `--json`. When there are no changes to review, only the recheck runs.
- **`--no-checks`**: skips the review config's check commands, for a caller that runs them elsewhere. The report says `Checks skipped by caller.`, which is neither a scope gap nor an incomplete verification.

## Review config

A project can tune the review with an optional Markdown file, usually `docs/agents/code-review.md`, which the agent-skills section of its `AGENTS.md` or `CLAUDE.md` points to. It lists spec sources and how to read their latest version, check commands (lint, type check, tests) whose results the finders and verifiers use as evidence, lenses to turn off, and findings not to report. The review reads a committed config from the base branch, so a branch cannot turn off its own review; a config that git does not track is read from the working tree. Allow the check commands in the project's permissions, or the report marks them as not run. See [the config format](skills/code-review/references/review-config.md).

## Workflow path

In Claude Code, add `--workflow`. The skill still resolves the scope and finds the spec, then the plugin's `code-review-workflow` Workflow script starts the finders and verifiers and writes the report. Both paths use the same lenses and report format. In the ADR 0001 experiment, the Workflow path ran about 28% faster and cost about 22% less per review: about $0.58 and 68 seconds on a small synthetic diff, against $0.75 and 95 seconds. Its C/H recall was slightly lower, 0.97 against 1.00. [ADR 0001](../../docs/adr/0001-workflow-orchestration-for-code-review.md) records the numbers and the decision.

The Workflow path works in Claude Code only, and Claude Code asks for permission each time it runs. Pro users must first turn on dynamic workflows in `/config`, and an organization can turn workflows off. When the Workflow tool is not available, the review stops and says to rerun without `--workflow`.

## Codex

Select the installed code-review skill in a normal Codex session with sub-agents available; omit `--workflow`. On Codex CLI 0.174.0, two fixture branches with the same divisor bug both produced a verified blocking finding. Only the branch whose repo standards required an integration test produced the additional missing-test finding. These two smoke cases are not a full Codex eval suite. Ephemeral CLI sessions on that version logged failed agent forks; use a normal session for verification.

The eval suite and how to run it are in [`plugins/daedalus-core/evals/`](evals/README.md).
