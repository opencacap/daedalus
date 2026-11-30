# daedalus-land

`daedalus-land` ("land a change") runs a PR review on a pull request or merge request, in rounds. It gets its findings from `daedalus-core:code-review` and keeps everything that belongs to the PR: the review rounds, finding ids that last across rounds, the state between rounds, and the gate.

- Round 1 reviews the whole PR.
- Each later round reviews only what changed since the last reviewed head. Findings on code that the push did not touch are counted and not posted.
- Each posted finding gets a PR-scoped id such as `F7`.
- One gate says `pass`, `blocked`, or `incomplete` for the PR's head.

**This version posts to GitHub from a developer's machine.** A round reads the pull request, posts its new findings, keeps its state in one comment on the PR, and sets a status check. `--dry-run` writes what the round would post to a directory instead. GitLab, rulings, and the CI jobs come in later versions.

## Install

```text
/plugin marketplace add anthropics/claude-plugins-official
/plugin marketplace add opencacap/daedalus
/plugin install daedalus-land@daedalus
```

`daedalus-land` depends on `daedalus-core` 0.8.0 or later, which Claude Code installs with it. The driver needs Python 3 (standard library only), `git`, and the `claude` CLI on `PATH`, signed in. A review runs its shell commands in Claude Code's sandbox, so Linux also needs `bubblewrap` and `socat`; macOS needs nothing more. It was built and run on Claude Code 2.1.326, on macOS.

## Run a round

From a clean checkout of the PR's head, in Claude Code:

```text
/daedalus-land:review https://github.com/acme/widgets/pull/42
```

The round posts with the credential that the config names ([GitHub setup](#github-setup)) and sets the status check. Add `--dry-run <dir>` to preview it: the round still reads the PR and its state, and it writes nothing to GitHub.

The skill only starts the driver. You can call the driver yourself, and CI will:

```sh
python3 plugins/daedalus-land/driver/land.py https://github.com/acme/widgets/pull/42
```

A round takes the head SHA and the target branch from the PR. It stops when the checkout is not at that head, or has uncommitted changes, so it never reviews stale or unpushed code. It reads the target as `origin/<branch>`: run `git fetch origin` first, or name another ref with `--target`.

Without a forge, a round runs from a state file, for evals and tests:

```sh
python3 plugins/daedalus-land/driver/land.py --target main \
  --state-file /tmp/pr-42/round-1/state.json --dry-run /tmp/pr-42/round-2
```

The first round has no state yet: name a state file that does not exist. For every later round, the state file is `state.json` (or `state-comment.md`) from the round before.

| Flag | Meaning |
| --- | --- |
| `<PR URL>` | The pull request, `https://<host>/<owner>/<repo>/pull/<number>`. Without it, pass `--state-file`. |
| `--dry-run <dir>` | Write the round to this directory and write nothing to the forge. Required with `--state-file`. |
| `--state-file <path>` | Read the state from this file instead of a forge. Needs `--target` and `--dry-run`. |
| `--target <ref>` | The target ref. With a PR URL the default is `origin/<the PR's target branch>`, and the forge settings are first read at `origin/HEAD`: pass `--target` where the remote has another name or no default branch, as in most CI checkouts. |
| `--full` | Run a full round. |
| `--budget <usd>` | Replace the config's budget for this round. |
| `--path workflow\|skill` | Replace the config's review path. |
| `--spec <path \| issue \| none>` | The spec of a full round. The default is `none`. A delta round always passes `none`. |
| `--core-plugin-dir <dir>` | The `daedalus-core` plugin directory. The default is the one next to this plugin, in a checkout or in the plugin cache. `DAEDALUS_LAND_CORE_PLUGIN_DIR` sets it too. |
| `--replay <file>` | Replay recorded runner results instead of calling `claude`. For tests and evals. |

Exit status, with the message after `land.py:` on stderr:

| Status | Meaning |
| --- | --- |
| `0` | The round ran, and it was posted or its dry-run directory was written, whatever the gate says. |
| `1` | The round ran and was not posted, or not in full: the state was edited by someone else, it changed during the round, it does not fit in a comment, or a forge call failed partway. |
| `2` | The round could not start: a usage error, a broken config, no credential, a checkout that is not the PR head, a changed forge identity, a forge that cannot be read, an unreadable state file, no common history with the target. |

### Watch a PR

```text
/loop 15m /daedalus-land:review https://github.com/acme/widgets/pull/42
```

A round with no new changes is skipped with no model call, so the loop costs nothing while the PR does not move. Pull the new head into the checkout before a round: the loop stops on a checkout that is behind.

## GitHub setup

The bot posts under the identity of one credential, which the config names. The driver uses that credential and nothing else: it never reads `gh`, `GH_TOKEN`, `GITHUB_TOKEN`, or a git credential helper. With no credential in the config, only a dry run from a state file runs.

**A GitHub App is the recommended identity.** Its comments show as `<app>[bot]`, its token lasts one hour, and it belongs to nobody's account.

1. Create a GitHub App (Settings → Developer settings → GitHub Apps) with no webhook and these repository permissions: **Pull requests** read and write, **Issues** read and write (the state comment is an issue comment), **Commit statuses** read and write, **Metadata** read.
2. Generate a private key for it, and install the App on the repository.
3. Name the App in the config on the base branch:

   ```yaml
   forge:
     github:
       credential:
         kind: github-app
         appId: 123456
         privateKey: env:DAEDALUS_LAND_GH_APP_KEY   # or file:<path> | keychain:<name>
   ```

4. Give the driver the key where the config points: the PEM text in the environment variable, a PEM file, or a macOS keychain item (`security add-generic-password -s <name> -a daedalus-land -w "$(cat key.pem)"`). `keychain:` works on macOS only.

The driver signs the App's token request with `openssl`, which must be on `PATH`, and asks for a token for this repository only.

**A token works too**, with the same permissions (a fine-grained personal access token, or a machine user's):

```yaml
forge:
  github:
    credential:
      kind: token
      token: env:DAEDALUS_LAND_GH_TOKEN             # or file:<path> | keychain:<name>
```

The bot then posts as the token's user. A config value is always a reference. A secret written in the config itself is refused, and it is never shown in the message.

For GitHub Enterprise Server, name the host. The API URL is then `https://<host>/api/v3`, or `apiUrl` when it is elsewhere:

```yaml
forge:
  github:
    host: github.example.com
```

The driver sends the credential only to that API URL, which must be `https`, and it follows no redirect. A PR URL on another host stops the round before any request.

**Make the gate required.** In the branch protection of the target branch, require the status check `daedalus-land`. It is a commit status: `pending` when a round starts on a new head, success for `pass`, failure for `blocked` and `incomplete`. It is never neutral.

## What a round posts

- **The state comment.** One comment on the PR, created in round 1 and edited every round. It shows the gate summary, the round's short report, and a collapsed round history, with each `F<n>` linked to its thread. Its last line is a hidden marker, `<!-- daedalus-land:state v1 ... -->`, that holds the state as gzipped, base64 JSON. There is no other store.
- **One block per round.** New findings go in one review with `event: COMMENT`, whose body is one line (`Round 3: 2 new findings (F8 H, F9 M)`). Each finding is a comment on its lines with a `<!-- daedalus-land:F<n> -->` marker. A round with no new finding posts no review.
- **A finding outside the PR's diff** is posted on its file. GitHub takes a line comment only on a line that the diff shows, and its reviews endpoint documents no comment on a whole file, so each such finding is one more call (`subject_type: file`) right after the review, and its body ends with the line it is about. When GitHub refuses a review (HTTP 422), the driver posts the review's one line again and puts every comment on its file.
- **A finding that closes** gets the first line of its comment edited: `F7 (H) — fixed at abc1234`.
- **The status check**, as above.

The bot never approves, requests changes, resolves or unresolves a thread, dismisses a review, or merges. The adapter has no code that builds such a request.

**Write order.** A round reads the state at revision r, reviews, and assigns ids. Then it reads the state comment again. If the revision is no longer r, it posts nothing, and the round is `incomplete`. Otherwise it posts the block, edits closed findings, writes the state at revision r+1, and sets the status check. GitHub has no conditional write, so two rounds that both pass the second read can still collide: run one round at a time on a PR.

**When something goes wrong:**

| What happened | What the next round does |
| --- | --- |
| The block was posted and the state write failed. | It adopts the bot's finding comments that the state does not record, so their ids are never used again. An adopted finding has what its comment shows and the code that git has at its anchor; it has no lens. Until the matcher lands, a review that reports the same defect again posts it again under a new id. |
| The state comment was deleted, or its marker cannot be read. | A full round. Finding numbers continue after the highest marker among the bot's comments, and those findings are adopted. The round counter starts again at 1. |
| Someone other than the bot edited the state comment. | The round is `incomplete` with `state edited by <user>`: no model runs, nothing is posted, and the status check fails. Delete the state comment to start from a full round. |
| The state changed during the round. | `incomplete`, and nothing is posted. When the round that won reviewed the same head, its status check stands. |
| The state does not fit in a comment (65,536 characters on GitHub). | `incomplete`, and nothing is posted. |
| The credential's identity is not the one in the state. | The round stops with `forge identity changed: <old> -> <new>`. |

**Trust.** The state and the finding markers are read only from comments by the configured identity. A state marker in anyone else's comment counts as nothing, with one exception: a state comment by a bot, or by someone with write access, that records its own author as the identity means the credential was replaced, and the round stops with `forge identity changed`. Everything read from GitHub is checked for its shape before it is used, and the target branch name is refused when it has characters outside `A-Z a-z 0-9 . _ / -`.

**Throttling.** Writes go one at a time, at least one second apart. A call that GitHub refuses for its rate is sent again after the `Retry-After` it names, up to 3 times. A write that fails any other way is never sent twice.

## The dry-run directory

| File | Content |
| --- | --- |
| `payload.json` | The block the round would post: one summary line (`Round 3: 2 new findings (F8 H, F9 M)`) and one comment per new finding, each with a forge-neutral anchor (`path`, `side`, `startLine`, `line`, `headSha`) and a `<!-- daedalus-land:F<n> -->` marker. `block` is `null` when the round has no new finding. |
| `state-comment.md` | The new state comment: the gate summary, the round's short report, the round history, and the hidden state marker. |
| `state.json` | The state, decoded. |
| `gate.json` | The gate: `state`, `head`, `summary`, the blocking ids, and the reasons of an incomplete round. |
| `round.json` | The round report: its kind and why, the delta, the lenses run and skipped, every model call with its model, budget, cost, error kind, and denied tool calls. |
| `delta.patch` | In a delta round, the patch the code review got. |

This directory is also what gets posted. A round without `--dry-run` writes the same files to a temporary directory and publishes that directory, and the publish job of a CI setup will publish the directory that the review job wrote. Publishing reads `payload.json`, `state.json`, `gate.json`, and the notes of `round.json`. It treats them as untrusted, because the job that wrote them ran a model on untrusted code. Before any request it checks that:

- each file is a JSON object of at most 4 MB, and the block has at most 300 comments;
- the head is a commit SHA, and every anchor is on it, with a relative path and a line range;
- every finding comment holds its own `F<n>` marker and no other HTML comment, and fits in a forge comment;
- the block's body is one short line;
- the block's findings are the ones the state's last round lists as posted, and none has a comment yet;
- the gate is the one the state's findings give.

A directory that fails a check is rejected, and nothing is sent. `state-comment.md` is a preview: publishing builds the comment again from the state, with the comment ids that posting returned.

The state has the shape of the spec: `version`, `revision`, `lastReviewedSha`, `nextFindingNumber`, `identity`, `gate`, `rounds[]`, `findings[]`, `held[]`, `rulings[]`, `replyCursor`. A finding's `lens` holds its lens ids, joined with a comma and a space.

## Rounds

- **Full round:** the whole PR diff, `merge-base(target, HEAD)..HEAD`, with every lens. It runs when no round has completed yet, when the last reviewed head cannot be found in the repository (a force-push, a shallow clone), and with `--full`.
- **Delta round:** the interdiff of the PR diff. The driver compares the PR diff at the last reviewed head with the PR diff now, file by file, by line content and never by line number. A base merge, a rebase that keeps the patch, and a line shift add nothing. A new, deleted, or renamed file is in the delta whole. The code review gets the delta patch through `--diff`, with `--spec none`: delta lines stay `+` or `-`, other added lines become context, other removed lines are dropped, and the context is 3 lines of HEAD around each delta line.
- **Skipped round:** no file's part of the PR diff changed. No model is called, the last result stands, and the gate moves to the new head.
- **Findings outside the round's diff** (what the code review calls pre-existing) are counted in the round report and never posted, whatever their severity.
- `lastReviewedSha` moves to HEAD only when a round completes or is skipped.

Known limits of the delta:

- A line is compared by content, with its count per file: each copy of a line beyond its count in the old PR diff is a delta line, and the first copies are taken as the known ones. A pure reorder of lines the PR had already added is therefore not a delta. That is the price of ignoring line numbers.
- A push that only removes lines the PR had added puts their files in the delta, and the round is not skipped, but its delta patch is empty: no finder runs, and the round completes. The round report says so. Rechecking the open findings in those files, and closing a finding whose code is gone, comes with the recheck.
- A file renamed since the last round is reviewed whole under its new path, with its old path listed in the delta.

## The gate

Decided in this order, from `daedalus-land`'s own finding states. The verdict line of the code review is never read.

1. `blocked`: a posted finding is open at C or H.
2. `incomplete`: the round did not finish. The reasons are listed.
3. `pass`: neither. The summary counts what is still open: `pass: 0 blocking, 2 non-blocking open (F4 M, F6 L)`.

An incomplete round posts nothing, assigns no id, and leaves `lastReviewedSha` where it was, so the next round reviews the same range again. It never carries an earlier `pass` forward.

| Reason | When |
| --- | --- |
| `budget exceeded ($X of $Y)` | The round's calls cost more than its budget, or the CLI's cap stopped a call. Rerun with `--budget`. |
| `usage limit, resets at <time>` | The Claude subscription hit its limit. |
| `model overloaded after 3 attempts` | The API was overloaded for the first call and for 2 reruns. |
| `<lens> returned no result`, and the other verification gaps of the code review | The code review's verification status is `INCOMPLETE`. |
| `Review stopped: ...` | The code review stopped. |
| `review failed: ...` | Anything else: no result, a reply that is not a report, a plugin that did not load, a timeout. |

When the Workflow tool is refused or missing before any agent starts, the driver reruns the review once on the skill path, and the round report says so. A failure after an agent has started never falls back.

## Config

The config is optional. It is read at the merge base with the target, never from the PR head, so a PR cannot tune its own review. When the PR changes the config, the round report says that the base version was used.

The repo's agent-skills section names the file, as it does for the review config of `daedalus-core:code-review`: a `### PR review` block in the root `AGENTS.md` or `CLAUDE.md`, in a file one of them imports with `@<path>`, or in a file under `.claude/rules/`. The first path in backticks that ends in `.yml` or `.yaml` is the config. Without a pointer, `docs/agents/pr-review.yml` is read.

```markdown
### PR review

Config for `daedalus-land`. See `docs/agents/pr-review.yml`.
```

```yaml
path: workflow                 # or: skill
models:
  review:
    full: claude-opus-5-5
    delta: claude-opus-5-5
  judge: claude-haiku-5-5      # not used yet
budget:
  fullUsd: 20
  deltaUsd: 15
forge:                         # see "GitHub setup"
  github:
    credential:
      kind: github-app
      appId: 123456
      privateKey: env:DAEDALUS_LAND_GH_APP_KEY
post:                          # not used yet
  language: en
  badgeUrl: null
  iconUrl: null
```

The values above are the defaults, except `forge`, which is empty. The driver reads a subset of YAML: nested `key: value` mappings of scalars (strings, numbers, `true`, `false`, `null`), and `#` comments. A list, a flow mapping, a multi-line string, a tab in the indentation, an unknown key, or a value of the wrong type stops the round with the file and the line.

One model reviews a round: the round's review model is the session model, and the finders and verifiers of the Workflow run on it too.

## Cost

- The driver passes what is left of the round's budget to each call as `--max-budget-usd`, and it adds up `total_cost_usd` after each call. The costs are Claude Code's estimates at list price.
- **Workflow agents count toward `--max-budget-usd`.** Measured on Claude Code 2.1.326 with a $0.60 cap: the cap stopped the Workflow's running agents and refused the next one at $0.62. Claude Code checks the cap between responses, so a call can pass it by a little. The run then ends as a successful result with no report, and only stderr says `Budget limit reached`; the driver reads that as a budget failure.
- With very little budget left, the model may refuse to start the review at all. The round is then incomplete with the model's own stop message.
- Cost on a one-file synthetic PR with `claude-sonnet-5-5`, about a minute each: $0.99 to $1.20 for the full round and $0.89 to $0.96 for a delta round on the Workflow path, and $1.09 for a full round on the skill path. A small review is mostly fixed cost, so a delta round saves money only on a larger PR.
- A monthly cap is not the driver's job. Set a spend limit on the Console workspace.

## Security

The checkout under review is the PR's head. Its content is not trusted: a comment, a commit message, or a file in it may try to instruct the reviewing model. The driver assumes that this can succeed, and limits what the model session can then do.

**The boundary is Claude Code's Bash sandbox** (Seatbelt on macOS; bubblewrap and socat on Linux). The driver writes its own settings file and passes it with `--settings`. With it, every shell command of the review session, and of its sub-agents:

- runs inside the sandbox or not at all. Where the sandbox cannot run, Claude Code refuses to start, and the round is incomplete. No command can be retried outside the sandbox;
- can write only in the checkout and in the temporary directory;
- can read nothing under your home directory, except the checkout, its git directory, the dry-run directory, and the temporary copies of the plugins;
- reaches no network host.

Checked on macOS with Claude Code 2.1.326: a write next to the checkout and a read of a file elsewhere under the home directory both failed with `Operation not permitted`, a `git ls-remote` was refused, and a full round and a delta round completed.

**What a model that follows injected instructions can still do:**

- Read the checkout, including files the PR did not touch, and its `.git` directory, including `.git/config`. Never keep a credential there: in CI, check out without persisted credentials (`persist-credentials: false` with `actions/checkout`).
- Read files outside your home directory that your user can read, such as `/etc`. On Linux CI runners, the workspace is often outside the home directory, and so are other jobs' files.
- Write inside the checkout and the temporary directory, with a shell command that the rules let through. Review a disposable checkout, not a tree with work you have not committed. Claude Code itself leaves an empty `.claude` directory in the checkout.
- Read files with the Read tool in the checkout, the dry-run directory, and the core plugin copy. The sandbox covers shell commands only. The Read tool follows the permission rules: `dontAsk` denies a read outside those directories, unless your own user settings allow it.
- Put text into its findings. The driver neutralizes markers in that text, and a later version validates the payload before anything is posted.

So the review job must hold no write credential for the forge and no secret it does not need. A later version posts from a separate job.

**The forge credential stays out of the model session.** On a developer's machine, one process runs the model and posts, so the driver keeps the two apart:

- It reads the secret, then removes the environment variable that the config names from its own environment before any model call. The model session also never gets `GH_TOKEN`, `GITHUB_TOKEN`, `GH_ENTERPRISE_TOKEN`, `GITHUB_ENTERPRISE_TOKEN`, `GITLAB_TOKEN`, `GITLAB_ACCESS_TOKEN`, or `CI_JOB_TOKEN`, whatever your shell has.
- The secret and the installation token live only in the driver's memory. They are never written to the dry-run directory, to a log, or into an error message. A GitHub App's key is in a file only while `openssl` signs with it, in a temporary directory that only your user can read.
- A `file:` key is as safe as its path. Keep it outside the checkout and under your home directory, which the sandbox hides from the session's shell commands. The Read tool is held by the permission rules, not by the sandbox, so do not allow reads of that path in your user settings.
- The model's words reach GitHub only through the dry-run directory, which is validated before it is posted ([The dry-run directory](#the-dry-run-directory)).

**Defense in depth, inside the boundary:**

- **Settings.** Every `claude` call loads user settings only (`--setting-sources user`) and no MCP configuration (`--strict-mcp-config`). The project and local settings of the checkout, their hooks, and its `.mcp.json` are not loaded. One consequence: a stack plugin that only the project's settings enable is not loaded either, so the `stack` lens of the code review is skipped unless the plugin is enabled in your user settings.
- **Tools.** The session has only the built-in tools a code review uses (`--tools`): Bash, Read, Glob, Grep, Agent, Skill, and Workflow on the Workflow path. It has no Write, Edit, web, or scheduling tool. On a real run with every tool at hand, the model scheduled a wakeup while it waited for the Workflow, which kept `claude -p` open after the report, with a second review due 20 minutes later. The review runs with `--permission-mode dontAsk`, which denies everything that would ask. Allowed: `Bash(git diff *)`, `Bash(git log *)`, `Bash(git show *)`, `Bash(git rev-parse *)`, and `Workflow` on the Workflow path. The other git commands the code review uses (`merge-base`, `status`, `ls-files`, `branch --show-current`) are in Claude Code's built-in read-only set. `git rev-parse` was added after the first real run: the read-only set refuses `git rev-parse --verify --quiet "<base>^{commit}"`. The sandbox does not approve commands by itself (`autoAllowBashIfSandboxed` is off).
- **Deny rules.** Denied, whatever else is allowed: an option before the git subcommand (`Bash(git -*)`: `git -c diff.external=<program> diff` runs a program), `git config`, and on `git diff`, `git log`, and `git show` the options `--output`, `--no-index`, `--ext-diff`, and `--textconv`, with the abbreviations git accepts. Claude Code 2.1.326 also matched these rules on a quoted spelling (`--o"u"tput`), and it did not match the allow rules on a compound command, a pipe, a redirection, or a command substitution. These rules are patterns, not a boundary: the sandbox is what holds if one is bypassed. There is no rule against quotes or backslashes, because the code review's own git commands use quotes.
- **Git environment.** In the session, git reads no user or system config (`GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`), no global attributes or ignore file, and `GIT_EXTERNAL_DIFF` is unset, so `--ext-diff` and `--textconv` have no program to run. One consequence: a `safe.directory` entry in your global config does not apply, so the checkout must belong to the user who runs the round.
- **Your own allow rules still apply.** User settings are loaded so that your login and your plugins work. An allow rule there, such as `Bash(git *)`, adds to the list above for the review session. The deny rules and the sandbox still apply to what it allows.
- **Plugins.** Claude Code does not load a plugin whose dependencies are not installed. The review therefore runs from temporary copies of `daedalus-core` and `daedalus-land` without their `dependencies`, as core's evals do. The copies are removed when the round ends.
- **Markers.** Text from a model or a runner (titles, claims, reasons, notes) has its HTML comments neutralized before it goes into a comment body, so it can never pass for a `daedalus-land` marker. The state marker counts only as the last content of the state comment, and a comment with more than one state marker is unreadable state.
- The driver never passes `--bare`, which would ignore an OAuth login, and never `--fallback-model`.

## Provisional choices

These are defaults the spec left open. They may change with evidence.

| Choice | Value |
| --- | --- |
| Budgets | `fullUsd` 20 and `deltaUsd` 15, for the Opus defaults. |
| Reruns of an overloaded call | 2, on top of Claude Code's own retries. |
| Timeout of one model call | 3,600 seconds. |
| Longest reason or note | 300 characters. |
| What the sandbox hides from shell commands | The home directory, except the checkout, its git directory, the dry-run directory, and the plugin copies. |
| Config pointer and default path | `### PR review`, `docs/agents/pr-review.yml`. |
| Config format | The YAML subset above, read by the driver itself. |
| A config that git does not track | Not read. Only the merge base counts. |
| A round that ends over budget with a report | Incomplete. The report is not used. |
| A finding with `origin: pre-existing` | Outside the round, also under "Needs a human". |
| GitHub gate | A commit status with the context `daedalus-land`, for a GitHub App and a token alike. A check run needs an App. |
| GitHub host and API URL | `forge.github.host` (default `github.com`) and `forge.github.apiUrl`. The spec's config has no key for them. |
| Where the forge settings are first read | The merge base with `--target`, or with `origin/HEAD`. They must be the same at the PR's real target, or the round stops. |
| The target ref of a PR round | `origin/<the PR's target branch>`, then the base SHA that GitHub reports. |
| A checkout with uncommitted changes to tracked files | Stops the round, like a checkout at another commit. |
| A closed PR | Stops the round. A draft or fork PR is not stopped here: skipping those is the CI jobs' part. |
| One HTTP call | 30 seconds. A read that fails in transit or with a 5xx is sent again twice. A write is never sent twice. |
| Pause between two writes | 1 second. |
| A rate-limited call | Sent again up to 3 times, after `Retry-After`, or after 60 seconds when GitHub names no wait. A wait over 300 seconds ends the round. |
| Longest read | 50 pages of 100 comments or files, and 16 MB for one response. |
| Size checks before publishing | 4 MB for one file, 300 comments in a block, and room of 160 characters in the state comment for the ids of each new finding. |
| State too large for a comment | The round is `incomplete`. Dropping held findings first comes with the state budget. |
| A lost race on the same head | No status check is set: the round that won owns it. |
| A foreign state comment that stops a round | One by a bot, or by someone with write access, that records its own author as the identity. |
| First line of a closed finding's comment | `**F7 (H)** — <state> at <short head SHA>`. The title it replaces is not kept. |
| An installation token | Minted again after 50 minutes, since a round can run longer than the hour the token lasts. |

## Sandbox checklist

No automated test talks to a real forge. Run this once on a sandbox repository before a release, with a GitHub App, and tick each item with what you saw. **None of it has been run yet.**

- [ ] A round with the GitHub App credential posts one `COMMENT` review, creates the state comment, and sets the `daedalus-land` status on the PR head.
- [ ] The same with `kind: token`.
- [ ] A round started on a new head sets the status to `pending` first.
- [ ] A finding on a line that the diff shows is a line comment, and a range inside one hunk is a multi-line comment.
- [ ] A finding outside every hunk is a comment on its file (`subject_type: file` through the single-comment endpoint). Note whether the reviews endpoint also takes `subject_type` in `comments[]`.
- [ ] What GitHub answers for a review with one line outside the diff: the status, the message, and whether it refuses the whole review. The driver expects a 422 for the whole review.
- [ ] Whether a review has a cap on its number of comments.
- [ ] Whether `PUT /repos/{owner}/{repo}/pulls/{number}/reviews/{review_id}` can edit the body of a submitted review as the App. The driver never edits a review body; the spec asks for this fact.
- [ ] `PATCH` of a finding's comment changes its first line, and the thread stays unresolved.
- [ ] The login that GraphQL `editor` reports for the App: `<slug>` or `<slug>[bot]`. The driver accepts both for a `Bot` actor.
- [ ] After a person edits the state comment, the next round is `incomplete` with `state edited by <user>`.
- [ ] After the state comment is deleted, the next round is a full round and its first new finding continues the numbering.
- [ ] What `GET /repos/{owner}/{repo}/collaborators/{user}/permission` answers for someone who is not a collaborator, and whether the App's Metadata permission is enough to call it. The driver reads a 404 as no access.
- [ ] What `GET /user` answers for an installation token. The driver never calls it for an App.
- [ ] A state comment near 65,536 characters: the limit GitHub enforces, and its error.
- [ ] The description of a commit status over 140 characters. The driver cuts it at 140.
- [ ] A run with `GH_TOKEN` set to a valid personal token and no credential in the config stops and posts nothing.
- [ ] With the status check required in branch protection, `blocked` and `incomplete` block the merge, and `pass` allows it.

## Tests

```sh
python3 -B -m unittest discover -s tests -p 'test_land_*.py'
```

The tests run the driver on synthetic git repositories. A replay runner returns recorded code review reports, and a fake `claude` executable (named by `DAEDALUS_LAND_CLAUDE`) stands in for the CLI. They need no model and no network beyond localhost.

The forge tests (`test_land_forge.py`) run against a fake GitHub server on localhost (`tests/land_forge_fakes.py`), which speaks the REST and GraphQL calls the adapter makes and refuses a review the way GitHub does. Each suite runs once per fake in `FAKES`, so an adapter for another forge passes the same tests once its fake is in that table. Every test ends by checking that no resolve, approve, request-changes, or merge request was sent. `test_land_github.py` holds what only GitHub has, and its GitHub App tests need `openssl`.
