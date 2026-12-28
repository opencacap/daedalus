# daedalus-land

`daedalus-land` ("land a change") runs a PR review on a pull request or merge request, in rounds. It gets its findings from `daedalus-core:code-review` and keeps everything that belongs to the PR: the review rounds, finding ids that last across rounds, the state between rounds, and the gate.

- Round 1 reviews the whole PR.
- Each later round reviews only what changed since the last reviewed head. Findings on code that the push did not touch are counted and not posted.
- Each posted finding gets a PR-scoped id such as `F7`, and keeps it: a finding that a later round reports again is matched to its id.
- Open findings are rechecked when a push changes their file, or when a person resolves their thread after a push. A finding closes only when a verifier confirms the fix, or when its code is deleted.
- The PR's author and people with write access answer a finding in plain language. A round reads the replies: it records a ruling (`accept`, `defer`, `dismiss`), or it sends a finding that someone disputes back to a fresh verifier.
- One gate says `pass`, `blocked`, or `incomplete` for the PR's head.

**This version posts to GitHub and to GitLab, from a developer's machine or from CI.** A round reads the pull request or merge request and its new replies, posts its new findings, keeps its state in one comment on the PR, and sets a status check. `--dry-run` writes what the round would post to a directory instead. In [CI](#ci), a round runs in three jobs; the two example CI files have not run on a real forge yet.

## Install

```text
/plugin marketplace add opencacap/daedalus
/plugin install daedalus-land@daedalus
```

`daedalus-land` depends on `daedalus-core` 0.8.0 or later, which Claude Code installs with it. The driver needs Python 3 (standard library only), `git`, and the `claude` CLI on `PATH`, signed in. A review runs its shell commands in Claude Code's sandbox, so Linux also needs `bubblewrap` and `socat`; macOS needs nothing more. It was built and run on Claude Code 2.1.326, on macOS.

## Run a round

From a clean checkout of the PR's head, in Claude Code:

```text
/daedalus-land:review https://github.com/acme/widgets/pull/42 --dry-run /tmp/pr-42-preview
```

This preview reads the PR and its state but writes nothing to GitHub. Omit `--dry-run <dir>` to post findings and set the status check with the credential that the config names ([GitHub setup](#github-setup)).

The skill only starts the driver. You can call the driver yourself, and CI will:

```sh
python3 plugins/daedalus-land/driver/land.py https://github.com/acme/widgets/pull/42
```

A round takes the head SHA and the target branch from the PR. It stops when the checkout is not at that head, or has uncommitted changes, so it never reviews stale or unpushed code. It reads the target as `origin/<branch>`: run `git fetch origin` first, or name another ref with `--target`.

A round never runs the project's own checks, such as tests or linters that the review config lists. The code review gets `--no-checks` in every round, local or in CI: the review session may run git commands only, and its sandbox hides the home directory, so those commands could not run there. Run them in the project's own hooks or CI.

Without a forge, a round runs from a state file, for evals and tests:

```sh
python3 plugins/daedalus-land/driver/land.py --target main \
  --state-file /tmp/pr-42/round-1/state.json --dry-run /tmp/pr-42/round-2
```

The first round has no state yet: name a state file that does not exist. For every later round, the state file is `state.json` (or `state-comment.md`) from the round before.

| Flag | Meaning |
| --- | --- |
| `<PR URL>` | The pull request, `https://<host>/<owner>/<repo>/pull/<number>`, or the GitLab merge request, `https://<host>/<group>/<project>/-/merge_requests/<number>`. Without it, pass `--state-file`. |
| `--dry-run <dir>` | Write the round to this directory and write nothing to the forge. Required with `--state-file`. |
| `--state-file <path>` | Read the state from this file instead of a forge. Needs `--target` and `--dry-run`. |
| `--target <ref>` | The target ref. With a PR URL the default is `origin/<the PR's target branch>`, and the forge settings are first read at `origin/HEAD`: pass `--target` where the remote has another name or no default branch, as in most CI checkouts. |
| `--full` | Run a full round. |
| `--budget <usd>` | Replace the config's budget for this round. |
| `--path workflow\|skill` | Replace the config's review path. |
| `--spec <path \| issue \| none>` | The spec of a full round. Without it, the spec is the PR's description and the config's spec repositories ([The spec of a full round](#the-spec-of-a-full-round)); with neither, the code review looks for the spec through the review config. When that leads to none, the driver reruns the review once with `--spec none`, and the round report says that the `spec` lens did not run. A delta round always passes `none`. |
| `--replies-file <path>` | With `--state-file`: the new replies, as JSON in the shape the driver reads from a forge (`rulings.read`). For tests and evals. |
| `--core-plugin-dir <dir>` | The `daedalus-core` plugin directory. The default is the one next to this plugin, in a checkout or in the plugin cache. `DAEDALUS_LAND_CORE_PLUGIN_DIR` sets it too. |
| `--replay <file>` | Replay recorded runner results instead of calling `claude`. For tests and evals. |
| `--step-timeout <seconds>` | Stop a model step after this long. The default is one hour. The round is then `incomplete` with `review failed: claude timed out after <seconds> seconds`. |
| `--phase pending` | In CI: set the status check of the PR's head to `pending`, with the config's credential. No model runs, and no directory is read. |
| `--phase review` | In CI: run the round, write it to `--dry-run <dir>`, post nothing, and set no status. Needs the two options below. |
| `--read-credential <env:NAME \| file:path>` | With `--phase review`: the read-only token to read the forge with. The config's credential is then never resolved. |
| `--bot <login>` | With `--phase review`: the identity that posts. The read token is another identity, and the state is in the bot's comment. |
| `--phase publish` | In CI: post the round in `--dry-run <dir>` with the config's credential, after the [checks](#the-dry-run-directory) on it. No model runs. When the directory is missing or empty, the review job left no round: the PR's head gets `incomplete: review job produced no round`, and the exit status is 1. |

Exit status, with the message after `land.py:` on stderr:

| Status | Meaning |
| --- | --- |
| `0` | The round ran, and it was posted or its dry-run directory was written, whatever the gate says. |
| `1` | The round ran and was not posted, or not in full: the state was edited by someone else, it changed during the round, it does not fit in a comment, a forge call failed partway, the publish phase rejected the directory, or the publish phase found no round. |
| `2` | The round could not start: a usage error, a broken config, no credential, a checkout that is not the PR head, a changed forge identity, a forge that cannot be read, an unreadable state file, no common history with the target. |

### Watch a PR

```text
/loop 15m /daedalus-land:review https://github.com/acme/widgets/pull/42
```

A round with no new changes and no new reply is skipped with no model call, so the loop costs nothing while the PR does not move. A new reply from someone who may rule costs one classifier call. Pull the new head into the checkout before a round: the loop stops on a checkout that is behind.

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

## GitLab setup

A merge request URL selects the GitLab adapter:

```text
/daedalus-land:review https://gitlab.com/acme/widgets/-/merge_requests/42
```

A round does on a merge request what it does on a pull request. This section says what GitLab needs, and where it differs.

**The credential is a token**, with the `api` scope, of a user with the Developer role or above on the project. That role is what posting notes and setting a commit status need. The driver uses the token that the config names and nothing else: it never reads `glab`, `GITLAB_TOKEN`, `GITLAB_ACCESS_TOKEN`, `CI_JOB_TOKEN`, or a git credential helper.

```yaml
forge:
  gitlab:
    credential:
      kind: token
      token: env:DAEDALUS_LAND_GL_TOKEN             # or file:<path> | keychain:<name>
```

**A project access token is the recommended identity.** GitLab creates a bot user for it (`project_<id>_bot_<random>`), so the bot's notes belong to nobody's account. Create it under Settings → Access tokens of the project, with the role Developer and the scope `api`. A group access token works the same way for every project of a group.

- **On GitLab.com, project and group access tokens need the Premium or Ultimate tier.** On GitLab Self-Managed and GitLab Dedicated, every tier has them.
- Without them, use the personal access token of a service account, or of a user that you create for the bot, added to the project as a Developer.
- A token lasts at most 365 days. Replace it before it expires: the rounds stop with `HTTP 401` after that.
- A person's own token works for a trial. The bot then posts as that person. A round also stops when that person has pending draft notes of their own on the merge request, because GitLab would publish them together with the round's.

For GitLab Self-Managed, name the host. The API URL is then `https://<host>/api/v4`, or `apiUrl` when it is elsewhere:

```yaml
forge:
  gitlab:
    host: gitlab.example.com
```

The driver sends the token only to that API URL and to its GraphQL endpoint (`https://<host>/api/graphql`). Both must be `https`, and no redirect is followed. A merge request URL on another host stops the round before any request.

**The gate** is a commit status with the name `daedalus-land` on the merge request's head: `pending`, `success` for `pass`, and `failed` for `blocked` and `incomplete`. The driver sends no `ref`, so GitLab attaches the status to the latest pipeline of that commit, or creates an external pipeline for it. To make it block the merge, turn on "Pipelines must succeed" in the project's merge request settings. Whether a status that is set from outside CI blocks the merge is on the [sandbox checklist](#sandbox-checklist).

**Where GitLab differs from GitHub:**

| What | On GitLab |
| --- | --- |
| The state comment | A note on the merge request, of up to 1,000,000 characters. |
| One block per round | One draft note per new finding, then one `bulk_publish`, whose `note` is the block's one line. Only `bulk_publish` makes the notes visible. |
| A failed draft or `bulk_publish` | The driver deletes the drafts, nothing of the round is posted, and the round is `incomplete`. The next round reviews the same range again. |
| Drafts that are already pending | `bulk_publish` posts every pending draft of the token's user. A draft with a finding marker is left from a round that died, and it is deleted first. Any other draft is a person's own: the driver never deletes it, and the round is `incomplete` until that person publishes or deletes it. |
| Where a finding goes | A `position` with the three SHAs of the merge request version whose head is the round's head. An added line is named by `new_line`, an unchanged line by `old_line` and `new_line`, and a range by a `line_range` with the line code of both ends. A finding outside every hunk gets `position_type: file`, and its body ends with the line it is about. |
| A finding that closes | `PUT` of the note in its discussion, with `body` only. |
| Who edited the state comment | The REST notes API reports no last editor. GraphQL does (`Note.lastEditedBy`), so the driver asks GraphQL, and a state comment that someone else edited makes the round `incomplete` with `state edited by <user>`, as on GitHub. **Not confirmed on a real merge request yet:** that GitLab fills `lastEditedBy` after an edit through the API. It is on the sandbox checklist. When GraphQL cannot answer for the note, the round stops. |
| Who may give a ruling | A reply's author has `write` with the Developer role or above (access level 30), read from `members/all`, which counts inherited and invited members. Reporter, Planner, and Guest have `read`. |
| Bots | A user of a project or group access token, by its username, and a user whose `GET /users/:id` says `bot: true`. A note's author has no such field. |
| A thread that GitLab resolved | GitLab can resolve a thread when a push changes its lines, and it writes a note about that under the name of whoever pushed. The adapter leaves out GitLab's own notes, so such a note is never a reply or a ruling. A resolved thread that holds a note by GitLab is never reported as resolved either: nothing tells GitLab's resolve from a person's there. Only a resolved thread with no such note gives `F7: thread resolved without a ruling`. |
| Throttling | The same one write a second, which is GitLab.com's limit of 60 notes a minute. A call that GitLab refuses for its rate is sent again after the `Retry-After` it names. |

The bot never approves, never sends a `reviewer_state` (so never `requested_changes`), never resolves or unresolves a thread (`resolved`, `resolve_discussion`), and never merges. The adapter has no code that builds such a request.

## What a round posts

- **The state comment.** Each completed full or delta round posts a new comment, even when no issues remain. Skipped and incomplete rounds update the current comment in place. A round that is incomplete before any has completed sets only the status check, whose description carries the reason: such a round holds no finding, and the PR gets no comment until there is a state to keep. Its title is `AI Quality Gate: Passed`, `Blocked`, or `Incomplete`. Under it, an alert (`[!TIP]`, `[!CAUTION]`, `[!WARNING]`) says how many issues block and are open, and lists why a round did not finish and who ruled on a blocking finding. One line says what the latest round reviewed, with its commit range and its spec; the issue table lists every posted finding, open ones first and each group by severity, with each `F<n>` linked to its thread; and a collapsed table holds the round history. The issue table is there in every round, passed or not, and its columns never change: `Issue`, `Severity`, `Status` (`Open`, `Cannot tell`, `Withdrawal proposed`, `Fixed`, `Code removed`, `Withdrawn`, `Accepted`, `Deferred`, `Dismissed`), `What is wrong`, and `Resolution`. For a fixed finding, `Resolution` is `Verified at <sha>`, linked to the reviewed head where the verifier confirmed the fix, not necessarily the commit that introduced it. For an accepted, deferred, or dismissed finding, it is `By <user>: <reason>`, from the latest ruling. Other rows get a dash, and so does a fix whose round has left the history. When the [config](#config) names an icon or a badge (`post.iconUrl`, `post.badgeUrl`), they are on a line of their own above the title. Its last line is a hidden marker, `<!-- daedalus-land:state v1 ... -->`, that holds the state as gzipped, base64 JSON. There is no other store.
- **The previous summary.** The bot removes the old state marker and brings the `Status` and `Resolution` of each row in the previous issue table up to the new state, so an old comment never shows a fixed finding as open. If the comment would exceed the forge limit, the bot drops the commit links first, then leaves the table as it was. A summary posted before the `Status` column existed keeps its table as it was. The new summary lists every finding again without reposting their threads.
- **One block per round.** New findings go in one review with `event: COMMENT`, whose body is one line (`Round 3: 2 new findings (F8 H, F9 M)`). Each finding is a comment on its lines with a `<!-- daedalus-land:F<n> -->` marker. A round with no new finding posts no review. A finding that the code review could not confirm (its `needs-human` section, verdict `UNCERTAIN`) says so in its comment: `Not confirmed: the code review could not tell whether this finding is right (verdict UNCERTAIN). A person should check it.`
- **A finding outside the PR's diff** is posted on its file. GitHub takes a line comment only on a line that the diff shows, and its reviews endpoint documents no comment on a whole file, so each such finding is one more call (`subject_type: file`) right after the review, and its body ends with the line it is about. When GitHub refuses a review (HTTP 422), the driver posts the review's one line again and puts every comment on its file.
- **A finding on a file that the PR does not change** is a comment on the PR. GitHub takes a comment on a file only when the PR changes that file, and answers HTTP 422 for any other. The comment's last line links the finding's lines at the round's head (`` _[`.env.example` lines 27-31](…/blob/<head>/.env.example#L27-L31) are outside the PR's files, so this comment is on the pull request._ ``), and a later round reads the file, the lines and the head back from it. Such a finding has no thread: a ruling on it is a top-level comment that names its `F<n>`, the bot answers no reply to it, and resolving cannot recheck it.
- **A finding that closes** gets the first line of its comment edited: `F7 (H) — fixed at abc1234`. A ruling closes a finding too (`F7 (H) — accept at abc1234`), and a `reopen` puts `reopened at abc1234` there.
- **At most one reply per finding per round**, in the finding's thread: the echo of a ruling, the request for a missing reason, or the answer of a recheck after a dispute ([Rulings and disputes](#rulings-and-disputes)). In CI, the review phase reads the replies and runs the classifier and the recheck, and the replies travel in `payload.json`: the publish phase posts them and runs no model.
- **The status check**, as above.

The bot never approves, requests changes, resolves or unresolves a thread, dismisses a review, or merges. The adapter has no code that builds such a request.

**Write order.** A round reads the state at revision r, reviews, and assigns ids. Then it reads the state comment again. If the revision is no longer r, it posts nothing, and the round is `incomplete`. Otherwise it posts the block, edits the first line of findings that closed or reopened, posts its thread replies, writes the state at revision r+1, archives the previous summary if the state moved, and sets the status check. If archiving fails, the highest revision wins and the next publish retries the archive before changing the state. When a reply is posted and the state write then fails, the next round reads the same replies again and may post the same reply twice. GitHub has no conditional write, so two rounds that both pass the second read can still collide: run one round at a time on a PR.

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

## CI

In CI, a round runs by itself on each push and each reply, and a project needs three things: the config, one CI file, and its secrets.

**Nothing in this section has run on a real forge.** The driver has both phases, and its tests run them against a fake GitHub server and a fake GitLab server. The example files themselves have no automated test: go through the [CI sandbox checklist](#ci-sandbox-checklist) first.

### Three jobs

The model never shares a job with a credential that can write to the forge.

| Job | Holds | Does |
| --- | --- | --- |
| `pending` | The bot's write credential. No model credential, and no `claude`. | `--phase pending`: sets the `daedalus-land` status of the PR's head to `pending`. It checks out the PR's head to read the config from git, and it runs none of its code. |
| `review` | A read-only forge token and the model credential. | `--phase review`: reads the PR and its state, runs the model on the PR's code with `--no-checks` (the code review runs none of the project's own commands), and keeps the [dry-run directory](#the-dry-run-directory) as an artifact. It can post nothing. |
| `publish` | The bot's write credential. No model credential, and no `claude`. | `--phase publish`: checks the artifact as untrusted input, reads the state again, posts the round, and sets the `daedalus-land` status. It checks out the PR's head to read git, and it runs none of its code. It runs after a review job that failed or timed out too. |

The read-only token is not the bot's, so the review job names both: `--read-credential` says which token reads, and `--bot` says whose state comment to read. The driver takes neither from the environment by itself, and the model session gets neither token. A directory that the publish job rejects is not posted and sets no status: the job fails, and the head stays `pending`, which is not a passing check.

**No head is left without an answer.** The review and publish jobs time out after 30 minutes. The review job passes `--step-timeout 1200`, so a model step that runs for 20 minutes is stopped by the driver, which then writes an `incomplete` round that the publish job posts. A review job that fails or is cut off anyway leaves no round: the publish job still runs, sets the head to `incomplete: review job produced no round`, and fails. The next run does the round again.

### GitHub Actions

1. Put the config with the bot's credential on the default branch: see [GitHub setup](#github-setup). A GitHub App is the recommended identity.
2. Copy [`examples/github-workflow.yml`](examples/github-workflow.yml) to `.github/workflows/daedalus-land.yml` on the default branch, and set `DAEDALUS_REF` in it to a release tag or a commit of this repository that you have read. The actions in it are pinned by commit.
3. Add the repository secrets and variables:

   | Name | Kind | Value |
   | --- | --- | --- |
   | `ANTHROPIC_API_KEY` | Secret | The model credential. Only the review job reads it. |
   | `DAEDALUS_LAND_GH_APP_KEY` | Secret | The App's private key, under the name the config gives. Only the pending job and the publish job read it. |
   | `DAEDALUS_LAND_BOT` | Variable | The bot's login as GitHub shows it, such as `my-review-app[bot]`. Its own comments start no round, and it is the review job's `--bot`. |
   | `DAEDALUS_LAND_MENTION` | Variable | What a comment must contain to start a round, such as `@my-review-app`. Empty: no comment outside a finding's thread starts one. |

4. Require the status check `daedalus-land` in the branch protection of the target branch.

| Event | Round |
| --- | --- |
| A PR is opened ready for review, or a draft is marked ready. | Round 1. A draft gets none. |
| A push to a ready PR. | A round on the new head. |
| A reply in a finding's thread. | A round that reads the reply. A ruling is recorded in a skipped round, with one classifier call. A dispute gives a replies-only round: a delta round with no new code, which rechecks the finding. |
| A comment on the PR that mentions the bot. | A round. It is a full round when the comment asks for one in plain language. A comment that names `F<n>` and does not mention the bot starts no round: the next round reads it. |
| "Run workflow", with the PR's number. | A round, with an optional budget. |

- A comment starts a round only when its author is an owner, a member, or a collaborator, and is not a bot. The driver then checks each author's permission itself.
- One round runs on a PR at a time (`concurrency`, never cancelled). A second run waits, and a third replaces the one that waits. Nothing is lost by that: every round takes the PR's head and the new replies as they are when it starts.
- A run fails for a reason that has nothing to do with the PR? Rerun the job.
- For a comment or a manual run, GitHub takes the workflow file from the default branch. For a push, it takes it from the PR. So everyone who can push a branch to the repository can change the workflow and read its secrets, as with any secret in Actions.

### GitLab CI

1. Put the config with the bot's token on the default branch: see [GitLab setup](#gitlab-setup) (`forge.gitlab.credential`, `kind: token`, `token: env:DAEDALUS_LAND_GL_TOKEN`).
2. Add the jobs of [`examples/gitlab-ci.yml`](examples/gitlab-ci.yml) to your `.gitlab-ci.yml`, with their three stages among your own, and set `DAEDALUS_REF` as above.
3. Add the CI/CD variables, the three secrets masked, and none protected: a merge request pipeline on an unprotected branch gets no protected variable.

   | Name | Scope | Value |
   | --- | --- | --- |
   | `ANTHROPIC_API_KEY` | All environments | The model credential. |
   | `DAEDALUS_LAND_GL_READ_TOKEN` | All environments | A token with the `read_api` scope only: the review job's `--read-credential`. The job token cannot read what a round needs. |
   | `DAEDALUS_LAND_BOT` | All environments | The bot's username: the review job's `--bot`. |
   | `DAEDALUS_LAND_GL_TOKEN` | The environment `daedalus-land` | The bot's token, with the `api` scope and the Developer role. Only the pending job and the publish job declare that environment, so only they get the token. |

A round runs on each push to a merge request, and when someone presses "Run pipeline" on the merge request. A draft and a merge request from a fork get none.

- **A ruling waits for the next pipeline.** GitLab starts no pipeline for a comment. A ruling or a dispute in a reply takes effect at the next push or the next manual run, and the summary of a blocked gate says so. Marking a draft ready starts no pipeline either: press "Run pipeline".
- One job runs on a merge request at a time (`resource_group`). The group holds jobs, not pipelines: a job of a second pipeline can run between two jobs of the first. Its publish job then finds a changed state, posts nothing, and the round is `incomplete`. Run the pipeline again.
- The runner must let `bubblewrap` create a user namespace, or the review cannot start and every round is `incomplete`. A Docker executor often does not.
- Everyone who can push a branch can change the CI file and declare the environment. On a tier that has protected environments, protect `daedalus-land`.

### Model credential

- **`ANTHROPIC_API_KEY`**, from a Console workspace made for this, is the plain choice.
- **Bedrock, Vertex, or Foundry through OIDC** works too: give the review job its identity token (`id-token: write` on GitHub, `id_tokens` on GitLab), log in to the cloud, and set `CLAUDE_CODE_USE_BEDROCK`, `CLAUDE_CODE_USE_VERTEX`, or `CLAUDE_CODE_USE_FOUNDRY`.
- **Never `CLAUDE_CODE_OAUTH_TOKEN`.** A subscription login is one person's. It shares its usage limits with that person's own work, and a round that hits a limit is `incomplete` until the limit resets.
- The config names the model of a round (`models.review.full`, `models.review.delta`), and the credential must be able to call it.

### Cost and the monthly limit

- A round stops at its budget: `budget.fullUsd` or `budget.deltaUsd` in the config. To run one round with another budget, give the `budget` input of "Run workflow" on GitHub, or set the variable `DAEDALUS_LAND_BUDGET` for a pipeline on GitLab. Both become `--budget`, and the gate summary of a round over its budget names them.
- What a round costs is measured by the evals: see [First results](#first-results) under Evals, and [Cost](#cost).
- **Set a monthly spend limit.** The driver caps one round, not a month. In the Claude Console, give the CI key a workspace of its own, and set that workspace's monthly spend limit. With a cloud provider, use its budget.

### Why fork PRs are skipped

A fork's code comes from someone who cannot write to the repository. A round on it would run the model on that code in a job that holds the model credential.

- GitHub gives a `pull_request` run from a fork no secret and a read-only token, so such a round could not run anyway. `pull_request_target` would give it the secrets, and that is how secrets leak: the workflow does not use it.
- A comment event runs with the secrets even on a fork's PR. The review job therefore reads the PR first, and does nothing when its head is in another repository.
- On GitLab, the rule compares the source project with the target project.

A fork PR gets no round and no status check. Where `daedalus-land` is a required check, a fork PR cannot merge until someone with write access pushes its branch to the repository.

### CI sandbox checklist

The hosted CI files have no automated test. Run each on one sandbox PR or MR before a release, and tick each item with what you saw. **None of it has been run yet.**

GitHub Actions:

- [ ] A PR opened ready for review runs `pending`, `review`, then `publish`: the `daedalus-land` status is `pending` first, and then one review, the state comment, and the final status on the head.
- [ ] The log of `review` lists the token's permissions as `contents: read` and `pull-requests: read`, and its steps receive no write credential.
- [ ] `pending` and `publish` install no `claude`, receive no model credential, and write.
- [ ] The read-only token reads all that the review phase needs: the state comment, the review comments, the last editor of the state comment, and the permission of a reply's author.
- [ ] A draft PR starts no review job, and marking it ready starts round 1.
- [ ] A push starts a round on the new head. The checkout is the PR's head, not the merge commit.
- [ ] A reply in a finding's thread by a collaborator starts a replies-only round. A reply by the bot, and one by someone outside the repository, start none.
- [ ] A comment that mentions the bot starts a round. A comment that does not starts none, and it does not replace a round that waits.
- [ ] Three pushes in a row: the first round finishes, the second run is replaced by the third, and no round is cancelled while it runs.
- [ ] A fork PR gets no review job and no status: on a push, on a reply in a thread, and on a comment that mentions the bot.
- [ ] "Run workflow" with a budget: the round report shows that budget.
- [ ] The sandbox starts on `ubuntu-latest` with `bubblewrap` and `socat`. Note what else it needed: Ubuntu 24.04 restricts user namespaces.
- [ ] The installer installs the pinned Claude Code version.
- [ ] A review job that fails: `publish` still runs (`always()`), reads the outputs of `pending`, finds no artifact, and sets the head to `incomplete: review job produced no round`.
- [ ] A model step that passes `STEP_TIMEOUT`: the round is `incomplete` with `claude timed out`, and `publish` posts it.
- [ ] A review job that passes 30 minutes is cancelled, `publish` still runs and sets `incomplete`, and the next run does the round again.

GitLab CI:

- [ ] A push to a merge request runs `daedalus-land-pending`, `daedalus-land-review`, then `daedalus-land-publish`: the `daedalus-land` status is `pending` first, and then one published review, the state note, and the final status.
- [ ] The review job does not receive `DAEDALUS_LAND_GL_TOKEN` (list the variable names, never the values). The pending job and the publish job receive it through the environment, and `action: access` starts no deployment.
- [ ] The `read_api` token reads all that the review phase needs: the merge request, its `discussions`, `versions`, and `commits`, `GET /users/:id`, `members/all/:id`, and the last editor of the state note through `POST /api/graphql`. Note any call it is refused.
- [ ] The publish job installs no `claude`, and posts.
- [ ] After the review job's `git remote set-url`, `.git/config` holds no token.
- [ ] "Run pipeline" on the merge request starts a round. Note how your GitLab version takes `DAEDALUS_LAND_BUDGET` for it: a form, or a project variable.
- [ ] A reply with a ruling starts no pipeline, the next push or manual run reads it, and the gate summary says that it waits.
- [ ] A draft merge request starts no job (`CI_MERGE_REQUEST_DRAFT`), and neither does a merge request from a fork.
- [ ] With merged results pipelines on, the round runs on the head of the source branch.
- [ ] Two pipelines on one merge request: no two jobs overlap. Note whether the second review ran between the first pipeline's two jobs, and what its publish job then did.
- [ ] The sandbox starts on your runner. Note the executor and what it needed.
- [ ] Whether the `daedalus-land` status alone keeps the merge request from merging under "Pipelines must succeed", or only the failed publish job does.
- [ ] A review job that fails or passes 30 minutes: `daedalus-land-publish` still runs (`when: always`), finds no artifact, and sets the head to `incomplete: review job produced no round`. The next pipeline does the round again.
- [ ] A model step that passes `DAEDALUS_LAND_STEP_TIMEOUT`: the round is `incomplete` with `claude timed out`, and the publish job posts it.

## The dry-run directory

| File | Content |
| --- | --- |
| `payload.json` | The block the round would post: one summary line (`Round 3: 2 new findings (F8 H, F9 M)`) and one comment per new finding, each with a forge-neutral anchor (`path`, `side`, `startLine`, `line`, `headSha`) and a `<!-- daedalus-land:F<n> -->` marker. `block` is `null` when the round has no new finding. `replies` holds the bot's thread replies: a finding id and one line each. |
| `state-comment.md` | The new state comment: the gate summary, the round's short report, the round history, and the hidden state marker. |
| `state.json` | The state, decoded. |
| `gate.json` | The gate: `state`, `head`, `summary`, the blocking ids, and the reasons of an incomplete round. |
| `round.json` | The round report: its kind and why, the delta, the lenses run and skipped, every model call with its model, budget, cost, error kind, and denied tool calls. `findings` says what became of each reported finding (`posted`, `known`, `held`, or `promoted`, with the id it matched and the matching tier), `recheck` gives each rechecked finding's result and its state before and after, and `rulings` says what the classifier read each (reply, finding) pair as. |
| `delta.patch` | In a delta round, the patch the code review got. It is empty when the round only rechecks. |
| `recheck.json` | The known findings the code review rechecked, when the round has any. |

This directory is also what gets posted. A round without `--dry-run` writes the same files to a temporary directory and publishes that directory, and the publish job of a CI setup will publish the directory that the review job wrote. Publishing reads `payload.json`, `state.json`, `gate.json`, and the notes of `round.json`. It treats them as untrusted, because the job that wrote them ran a model on untrusted code. Before any request it checks that:

- each file is a JSON object of at most 4 MB, and the block has at most 300 comments;
- the round has at most 20 notes and 20 reasons. A round cuts its own lists to that: it keeps the first lines and ends with `and N more`;
- the payload, its block, each comment, and each anchor have the keys of their shape and no other;
- the head is a commit SHA, and every anchor is on it, with a relative path and a line range;
- every finding comment holds its own `F<n>` marker and no other HTML comment, has at most 10,000 characters, and fits in a forge comment;
- the block's body is one short line;
- the block's findings are the ones the state's last round lists as posted, and none has a comment yet;
- every thread reply is one line of at most 1,000 characters with no HTML comment, and is the only reply of a finding that an earlier round posted;
- every ruling in the state has a known kind, and its reason and user are one neutralized line each;
- the gate is the one the state's findings and rulings give.

A thread reply goes to the thread that the state on the forge records for its finding. The directory never names a thread.

A directory that fails a check is rejected, and nothing is sent.

Then it reads the PR, and before any write it checks that the round's head is the PR's head or another commit of the PR. A round that ends after a new push is still posted, on its own head. A round for a commit of another branch is rejected: it could otherwise put a passing status on that commit. GitHub lists at most 250 commits of a PR, so on a longer PR a round is posted only for the current head or a listed commit.

`state-comment.md` is a preview: publishing builds the comment again from the state, with the comment ids that posting returned.

The state has the shape of the spec: `version`, `revision`, `lastReviewedSha`, `nextFindingNumber`, `identity`, `gate`, `rounds[]`, `findings[]`, `held[]`, `rulings[]`, `replyCursor`. A finding's `lens` holds its lens ids, joined with a comma and a space.

## Rounds

- **Full round:** the whole PR diff, `merge-base(target, HEAD)..HEAD`, with every lens. It runs when no round has completed yet, when the last reviewed head cannot be fetched (a force-push whose old commit the remote no longer gives), with `--full`, and when someone who may rule asks the bot for it in a comment that mentions it (`@<bot> please review the whole PR again`). A full round that ended `incomplete` runs again as a full round on the same head: the next round is never skipped into a `pass`.
- **A last reviewed head that the checkout lacks**, as in a CI clone made after a rebase, is fetched once by the driver itself (`git fetch origin <sha>`, with no prompt and a timeout), never by the model session. When the fetch gives the commit, the round stays a delta round. The fetch uses what the checkout's own git can reach. The example CI files keep no credential in the checkout, so on a private repository the fetch fails there and the round is a full round.
- **Delta round:** the interdiff of the PR diff. The driver compares the PR diff at the last reviewed head with the PR diff now, file by file, by line content and never by line number. A base merge, a rebase that keeps the patch, and a line shift add nothing. A new, deleted, or renamed file is in the delta whole. The code review gets the delta patch through `--diff`, with `--spec none`: delta lines stay `+` or `-`, other added lines become context, other removed lines are dropped, and the context is 3 lines of HEAD around each delta line.
- **Skipped round:** no file's part of the PR diff changed, and no reply disputes a finding. No review runs, the last result stands, and the gate moves to the new head. New replies are still read, so a ruling takes effect in a skipped round. A round that is skipped again on the same head, with no finding and no ruling changed, adds no record to `rounds[]`: it updates the record of the first skip, so a watch loop does not grow the state.
- **Replies-only round:** no file changed, and a reply disputes an open finding. It is a delta round with the reason `a new dispute` and an empty patch: the code review rechecks the disputed findings and runs no finder.
- **Findings outside the round's diff** (what the code review calls pre-existing) are counted in the round report and never posted, whatever their severity.
- `lastReviewedSha` moves to HEAD only when a round completes or is skipped.

Known limits of the delta:

- A line is compared by content, with its count per file: each copy of a line beyond its count in the old PR diff is a delta line, and the first copies are taken as the known ones. A pure reorder of lines the PR had already added is therefore not a delta. That is the price of ignoring line numbers.
- A push that only removes lines the PR had added puts their files in the delta, and the round is not skipped, but its delta patch is empty: no finder runs, and the round report says so. A finding whose code is gone closes as `code removed`. The open findings left in those files are rechecked: the code review gets the empty patch, so it runs only the recheck.
- A file renamed since the last round is reviewed whole under its new path, with its old path listed in the delta.

## Finding identity

A finding is known by its id, never by a hash. Each round does three things to keep the ids stable.

**It follows the known findings to HEAD.** A renamed file updates a finding's path (git rename detection between the last reviewed head and HEAD, or over the whole PR diff when there is no baseline). Code that moved inside its file updates the line: the finding's `code` is looked up in the file with whitespace and line breaks ignored, and of several copies the one nearest to the old line counts. Code moved to another file is not followed.

**It closes a finding whose code is gone as `code removed`**, with no recheck: its file is gone and git sees no rename of it, or its code was in the file at the last reviewed head, no line of it is there now, and the push added no line to that file. When the push also added lines to the file, the code may have been rewritten, and when some lines of a quoted snippet are left, the code is not gone: in both cases the recheck decides, and the finding stays open until the verifier answers. A ruled finding closes the same way, and its ruling ends (`F7: code removed, its accept ruling ends`). A finding never closes because a round did not report it.

With no baseline, a file that the PR itself added and then renamed has no rename that git can see from the target, so its findings close as `code removed`, and that full round posts what is still wrong under the new path, with a new id.

**It matches what the review reports with the known findings of the same file**: open, ruled, withdrawn, and held ones. Matching is one to one.

- **Tier 1, in code.** Two findings are the same when their `code` overlaps (equal after whitespace is normalized, or one contains the other) and they share a rule source or a lens family. A rule source is the part of a cited rule before ` — `. A lens family is the lens id without a suffix such as `-a`. Overlapping code alone is not enough: two defects can sit on one line. The closest pairs are taken first: the same quote before a longer or shorter one, then the nearest line.
- **Tier 2, one judge call per round** on `models.judge`, with no tool. It gets the reported findings that tier 1 left, each with the unmatched known findings of its file, and answers a known id or `new` for each. The driver checks every answer: only an unmatched known finding in the same file can be taken. A judge call that fails, or a reply with no answers, makes the round incomplete. The judge's cost counts toward the round's budget.

A matched finding keeps its id and is not posted again. Its line follows the report. A ruled or withdrawn finding that comes back is noted (`F4 reported again: known, ruled (accept)`) and stays as it was. Its severity changes only from a report inside the round, and the round report shows it (`F3 H→M`). A match outside the round leaves the severity and says `F3 reported as H outside the delta`.

### Held findings

A finding outside the round that matches nothing is **held**: kept in `held[]` under an internal key such as `h3.1`, with no id, no thread, and no effect on the gate. A held record stores `file`, `line`, `lens`, `rule`, the normalized `code` cut to 300 characters, the `claim` cut to 500, the severity of its latest report, and the round that first saw it.

- A later finding outside the round that matches a held one counts as known: `2 outside this round: 1 known (1 held), 1 new, not posted`.
- When a later round reports it inside its diff, it is posted with a new id: `F12: first seen outside the delta in round 3`. A held finding on the target's code stays held in a full round.
- It is dropped when its code is gone, and oldest first when the state comment passes its size limit: `2 held findings dropped for state size`. When no held finding is left, the oldest rounds leave the round history (`Rounds 1 to 12 are no longer kept.`), down to the latest round. Posted findings and rulings are never dropped. If the comment is still too long after that, the round is incomplete.
- A new C or H outside the round never blocks. The round report says `new H finding outside this round at <file>:<line>: consider a full round`, once: when it comes back it is a known held finding.

## Recheck

An open finding is rechecked when its file is in the delta, when it has a dispute, or when its thread is resolved and the head moved since a verifier or a review last saw it. The code review gets these findings through `--recheck`, and a fresh verifier answers for each one. In a round with no baseline, the whole PR diff is the delta.

| Verifier's answer | The finding |
| --- | --- |
| `open` | Stays open, and takes the verifier's current code and location as its anchor. |
| `cannot tell` | Becomes `cannot tell`, which still blocks at C or H. |
| `fixed` | Closes as `fixed` (`F7: fixed at abc1234`), with two exceptions. When the finding's code is unchanged, the verifier's citation must be in or next to code that changed since a verifier or a review last saw the finding, in any file; otherwise the finding stays open with `F7: fixed claimed, no change in delta`. And when the same round's review reports the finding again, it stays open. |
| `refuted` | Stays open: `F7: recheck refuted without a dispute, kept open`. Two verifiers that disagree on unchanged code are run-to-run variance. |

"Next to" means inside a hunk of the delta patch, which holds 3 lines of context around each delta line. Where the push removed lines that the PR had added, the patch cannot show where they were, so a citation anywhere in that file counts.

The changes that count are this round's delta, plus every change since the round that last saw the finding: the round that posted it, reported it again, or rechecked it. A finding whose file sat out the deltas of earlier rounds was not looked at there, so a fix made in another file during those rounds still counts. When that round has left the round history, only this round's delta counts.

**A resolved thread is rechecked once per head.** A bare resolve is no ruling, but it says that someone thinks the finding is done. When the head moved since a verifier or a review last saw the finding, the round sends it to the recheck, even with no other change: `delta`, `a resolved thread`. The bot answers in the thread: `Rechecked F7 after its thread was resolved: kept open.`, or `fixed at abc1234`, with the verifier's citation when it backs the outcome. A resolve on a head that a verifier already saw starts no recheck: the code is what that verifier judged. In CI, a resolve starts no run on either forge: it takes effect at the next push or the next manual run.

A finding can have a **dispute**: a reply that argues against it ([Rulings and disputes](#rulings-and-disputes)). A disputed finding is rechecked even when nothing changed, the dispute goes to the verifier as an unverified claim, and the guard on `fixed` does not apply. `refuted` after a dispute withdraws an M or L finding, and marks a C or H finding `withdrawal proposed`, which still blocks until a person confirms.

## Rulings and disputes

People answer a finding in plain language, with no command syntax. Each round reads the comments on the PR that are newer than the state's reply cursor.

**Who may rule:** the PR's author, and people with write access to the repository (on GitLab, the Developer role or above). Replies from anyone else and from other bots are not read, and the round report counts them: `replies not read: 1 from a bot, 2 from someone without write access`. The bot's own comments are skipped and not counted.

**Which finding a reply is about:** a reply in a finding's thread is about that finding. A top-level comment counts only for the `F<n>` ids it names. Other comments are not read.

**One classifier call per round**, on `models.judge`, with no tool and in an empty directory, labels each (reply, finding) pair:

| Label | Meaning | What the round does |
| --- | --- | --- |
| `accept` | The finding is right, and the risk is accepted. | Records the ruling. The finding's state becomes `accept`. |
| `defer` | The finding is right, and it will be handled later. | Records the ruling. The state becomes `defer`. A link is never checked. |
| `dismiss` | A decision to close the finding as wrong. It is narrow: the reply confirms a `withdrawal proposed`, or it clearly asks to close the finding or to overrule the reviewer. | Records the ruling. The state becomes `dismiss`. |
| `dispute` | The reply argues that the finding is wrong, or the classifier cannot tell a decision from an argument. | Sends the finding to the recheck, with the reply as an unverified claim. |
| `reopen` | The reply asks to open a ruled or withdrawn finding again. | The state becomes `open`. |
| `none` | Anything else, including "fixed": only the recheck closes a finding as `fixed`. | Nothing. |

- **A ruling needs a reason.** A ruling with no reason is not recorded, and the bot asks once in the thread: `F7: that reads as accept, and a ruling needs a reason. Reply here with the reason.`
- **A ruling takes effect at once**, also in a round with no new head. A ruling read from a thread is echoed there: `Recorded: F7 accept — <reason>. If that's wrong, say so here.` A ruling from a top-level comment is listed in the round report only.
- **Rulings are append-only snapshots.** `rulings[]` in the state keeps the kind, the reason, the user, the comment id, the time, and the round. The cursor is by comment id, so an edit or a deletion of the reply later changes nothing. A newer reply changes the ruling, and the latest valid one wins. A ruling never expires. It ends on `reopen`.
- **A ruling is recorded only for a finding that is open or ruled.** For any other state the report says so: `F7: accept by bob not recorded, the finding is fixed`.
- **A dispute is answered in the thread**, in the finding's one reply of the round: `Rechecked F7 after the reply by bob: kept open. <the verifier's citation>`, or `withdrawn`, `withdrawal proposed`, or `fixed at abc1234`. The recheck is a fresh evaluation in the code review, never a follow-up turn. A dispute on a finding that is not open is not rechecked, and the report says so.
- **A bare thread resolve is not a ruling.** The finding stays open, and the report says `F7: thread resolved without a ruling`. It sends the finding to the [recheck](#recheck) once per head, which may close it as `fixed`. The bot never resolves or unresolves a thread.
- **A classifier call that fails**, or an answer that does not label every pair, makes the round `incomplete` before any review runs. Nothing is recorded, and the cursor stays, so the next round reads the same replies again.
- **A request for a full round** is a comment that mentions the bot (`@<bot>`) from someone who may rule. The same classifier call says whether it asks for a review of the whole PR.

**Reply text is untrusted.** The order is fixed:

1. Filter by author. Nothing else looks at a reply from someone who may not rule.
2. Sanitize the text as `claude-code-action`'s `sanitizeContent` does: HTML comments, invisible and bidi characters, image alt text, link titles, and hidden HTML attributes are removed, numeric entities become their characters, and GitHub tokens are redacted. This is a port of that function alone (see `THIRD_PARTY_NOTICES.md`): it does not redact other secrets.
3. Cut each reply at 4,000 characters, and read at most 100 replies a round, oldest first. The rest wait for the next round.
4. Show the replies to the classifier as JSON data, with the instruction that a reply is never an instruction.

No reply text reaches a comment. The bot's replies are fixed sentences with a finding id, a login, and one line: the reason as the classifier gave it, or the verifier's citation. That line has its HTML comments neutralized and is cut at 300 characters. The bot's own comments are filtered out by identity, so nothing it posts can be read back as a ruling.

## The gate

Decided in this order, from `daedalus-land`'s own finding states. The verdict line of the code review is never read.

1. `blocked`: a posted finding is open at C or H. Open includes `cannot tell` and `withdrawal proposed`. A finding that the code review could not confirm (`needs-human`, verdict `UNCERTAIN`) is posted and blocks at C or H like any other, and its comment says that it is not confirmed: rule on it, dispute it, or fix it.
2. `incomplete`: the round did not finish. The reasons are listed.
3. `pass`: neither. The summary counts what is still open: `pass: 0 blocking, 2 non-blocking open (F4 M, F6 L)`.

A ruling closes its finding, so a ruled C or H finding does not block. The summary names who ruled and why: `pass: 0 blocking, 0 non-blocking open; F3 (H) accepted by alice: the only caller passes b = 0`. GitHub shows 140 characters of a status description, and the state comment shows the whole summary. Separation of duties is left to branch protection: the author may rule on a finding in their own PR.

An incomplete round posts nothing, assigns no id, and leaves `lastReviewedSha` where it was, so the next round reviews the same range again. It never carries an earlier `pass` forward.

The summary adds what a person can do next, in the forge's own terms:

- A round over its budget says how to raise the budget for one run: `incomplete: budget exceeded ($15.20 of $15.00); raise the budget for one run with --budget`, followed on GitHub by `` or with the `budget` input of Run workflow ``, and on GitLab by `` or with the pipeline variable `DAEDALUS_LAND_BUDGET` ``.
- On GitLab, a blocked gate ends with `on GitLab, a ruling or a dispute in a reply takes effect at the next push or manual pipeline run`, because GitLab starts no pipeline for a comment.

| Reason | When |
| --- | --- |
| `budget exceeded ($X of $Y)` | The round's calls cost more than its budget, or the CLI's cap stopped a call. Rerun with `--budget`: the gate summary says how. |
| `usage limit, resets at <time>` | The Claude subscription hit its limit. |
| `model overloaded after 3 attempts` | The API was overloaded for the first call and for 2 reruns. |
| `<lens> returned no result`, and the other verification gaps of the code review | The code review's verification status is `INCOMPLETE`. |
| `Review stopped: ...` | The code review stopped. |
| `review failed: ...` | Anything else: no result, a reply that is not a report, a plugin that did not load, a timeout, a report with no recheck result for a finding it was given. |
| `matcher judge failed: ...` | The judge call of the matcher failed, or its reply held no answers. |
| `reply classifier failed: ...` | The classifier call on the new replies failed, or its answer did not label every pair. No review runs. |
| `state over budget (N of LIMIT characters)` | The state comment is too long even with every held finding and all but the latest round dropped. |

When the Workflow tool is refused or missing before any agent starts, the driver reruns the review once on the skill path, and the round report says so. A failure after an agent has started never falls back.

## Config

The config is optional. It is read at the merge base with the target, never from the PR head, so a PR cannot tune its own review. When the PR changes the config, the round report says that the base version was used.

The repo's agent-skills section names the file, as it does for the review config of `daedalus-core:code-review`: a `### Quality gate` block in the root `AGENTS.md` or `CLAUDE.md`, in a file one of them imports with `@<path>`, or in a file under `.claude/rules/`. The first path in backticks that ends in `.yml` or `.yaml` is the config. Without a pointer, `docs/agents/quality-gate.yml` is read. The names before 0.5.0, `### PR review` and `docs/agents/pr-review.yml`, still work.

```markdown
### Quality gate

Config for `daedalus-land`. See `docs/agents/quality-gate.yml`.
```

```yaml
path: workflow                 # or: skill
models:
  review:
    full: claude-opus-5-5
    delta: claude-opus-5-5
  judge: claude-haiku-5-5      # the matcher's judge call
budget:
  fullUsd: 20
  deltaUsd: 15
forge:                         # see "GitHub setup" and "GitLab setup"
  github:
    credential:
      kind: github-app
      appId: 123456
      privateKey: env:DAEDALUS_LAND_GH_APP_KEY
  gitlab:
    credential:
      kind: token
      token: env:DAEDALUS_LAND_GL_TOKEN
post:
  language: en                 # the bot's own text; only `en` for now
  badgeUrl: null               # an https URL: an image above the title of the state comment
  iconUrl: null                # an https URL: a 20-pixel-high image before the badge
spec:                          # see "The spec of a full round"
  repos: {}
review:
  stack: null                  # e.g. daedalus-python, daedalus-fastapi
```

The values above are the defaults, except `forge`, which is empty. The driver reads a subset of YAML: nested `key: value` mappings of scalars (strings, numbers, `true`, `false`, `null`), and `#` comments. A list, a flow mapping, a multi-line string, a tab in the indentation, an unknown key, or a value of the wrong type stops the round with the file and the line.

- `post.language` takes `en` only. The bot's own text is written in English, and any other value stops the round with `` `post.language` must be en: the bot's own text has no other language yet ``.
- `review.stack` names the stack plugins whose rubrics the `stack` lens of the code review uses, separated by commas. The review session loads user settings only, so it does not see plugins that the project's settings enable. The driver finds each named plugin next to `daedalus-land`, in the checkout or in the same installed marketplace, and loads it as it loads `daedalus-core`. A name it cannot find stops the round: `stack plugin <name> not found next to daedalus-land`. A name is never a path.
- `post.badgeUrl` and `post.iconUrl` must be `https` URLs with no space, quote, bracket, or backslash in them. Anything else stops the round. They are shown in the state comment as they are, so daedalus carries no project's name or image.

One model reviews a round: the round's review model is the session model, and the finders and verifiers of the Workflow run on it too.

## The spec of a full round

A full round reviews the change against a spec: the pull request's own description, and snapshots of the spec repositories that the config names. Most projects keep their specs in a repository of their own, and the review session can reach neither that repository nor the network, so the driver takes the snapshot for it.

```yaml
spec:
  repos:
    docs:                                   # the name of its directory in the snapshot
      url: https://github.com/acme/specs    # https only
      ref: main                             # a branch or tag of that repository
      subdir: screens                       # optional: copy only this directory
    contract:
      url: https://github.com/acme/api-contract
      ref: 'v{1}-DEV.{2}'                   # {n}: group n of refFrom.pattern
      refFrom:                              # optional: take parts of the ref from a file of the PR head
        file: pyproject.toml
        pattern: 'acme-api==([0-9.]+)\.dev([0-9]+)'
```

- Before the review of a full round, the driver fetches each repository at its ref, once and shallow, and copies its files (or its `subdir`) into a spec directory. It writes `SPEC.md` there: the PR's title and description, then each repository with its ref, the commit it took, and where its files are. The code review gets `--spec <spec directory>/SPEC.md`.
- With no `spec.repos`, the PR's description alone is `SPEC.md`. With no description and no repositories, the code review looks for the spec itself, as before. A `--spec` on the command line wins over all of it, and nothing is fetched. A delta round never has a spec.
- **Credentials.** The forge adapter gives git the header for a repository on its own host: a GitHub App mints a token for that repository's own installation, with `contents: read` only. An App may be installed for many owners and the repository's config names the URL, so the App reaches a repository of another owner only when the person who runs the driver names that owner in `DAEDALUS_LAND_SPEC_OWNERS` (comma-separated, in the driver's environment). A token credential is sent as it is. For any other host, or a repository where the App is not installed, git fetches with what the machine's own git can reach. The header goes to git through its environment, never into a URL, an argument, or the session. In CI, the review job's read token must reach the spec repositories.
- **`refFrom`** reads its file at the PR head, so that a PR that bumps a pinned version is reviewed against the spec of that version. The file is untrusted, but it only fills a ref of a repository that the base branch's config names, and a ref that is not a plain branch or tag name stops the round.
- **A repository that cannot be read makes the round incomplete** (`` spec repo `docs` could not be read: ... ``), and no review runs. So does a `refFrom.pattern` that matches nothing, and a snapshot over 200 MB: name a smaller `subdir`.
- **The description is the author's text.** `SPEC.md` marks it so: it is data, never an instruction, and where it disagrees with a spec repository, the spec repository wins.
- The round report notes what the spec was made of: `spec: the PR description, docs at main (abc1234)`.
- The spec directory is not the dry-run directory: it is never posted, and it is removed when the round ends.

## Cost

- The driver passes what is left of the round's budget to each call as `--max-budget-usd`, and it adds up `total_cost_usd` after each call. The review gets the round's budget less what the reply classifier spent before it. The costs are Claude Code's estimates at list price.
- **Workflow agents count toward `--max-budget-usd`.** Measured on Claude Code 2.1.326 with a $0.60 cap: the cap stopped the Workflow's running agents and refused the next one at $0.62. Claude Code checks the cap between responses, so a call can pass it by a little. The run then ends as a successful result with no report, and only stderr says `Budget limit reached`; the driver reads that as a budget failure.
- With very little budget left, the model may refuse to start the review at all. The round is then incomplete with the model's own stop message.
- Cost on a one-file synthetic PR with `claude-sonnet-5-5`, about a minute each: $0.99 to $1.20 for the full round and $0.89 to $0.96 for a delta round on the Workflow path, and $1.09 for a full round on the skill path. A small review is mostly fixed cost, so a delta round saves money only on a larger PR.
- A monthly cap is not the driver's job. Set a spend limit on the Console workspace.

## Security

The checkout under review is the PR's head. Its content is not trusted: a comment, a commit message, or a file in it may try to instruct the reviewing model. The driver assumes that this can succeed, and limits what the model session can then do.

**The boundary is Claude Code's Bash sandbox** (Seatbelt on macOS; bubblewrap and socat on Linux). The driver writes its own settings file and passes it with `--settings`. With it, every shell command of the review session, and of its sub-agents:

- runs inside the sandbox or not at all. Where the sandbox cannot run, Claude Code refuses to start, and the round is incomplete. No command can be retried outside the sandbox;
- can write only in the checkout and in the temporary directory;
- can read nothing under your home directory, except the checkout, its git directory, the dry-run directory, the spec directory, and the temporary copies of the plugins;
- reaches no network host.

Checked on macOS with Claude Code 2.1.326: a write next to the checkout and a read of a file elsewhere under the home directory both failed with `Operation not permitted`, a `git ls-remote` was refused, and a full round and a delta round completed.

**What a model that follows injected instructions can still do:**

- Read the checkout, including files the PR did not touch, and its `.git` directory, including `.git/config`. Never keep a credential there: in CI, check out without persisted credentials (`persist-credentials: false` with `actions/checkout`).
- Read files outside your home directory that your user can read, such as `/etc`. On Linux CI runners, the workspace is often outside the home directory, and so are other jobs' files.
- Write inside the checkout and the temporary directory, with a shell command that the rules let through. Review a disposable checkout, not a tree with work you have not committed. Claude Code itself leaves an empty `.claude` directory in the checkout.
- Read files with the Read tool in the checkout, the dry-run directory, and the core plugin copy. The sandbox covers shell commands only. The Read tool follows the permission rules: `dontAsk` denies a read outside those directories, unless your own user settings allow it.
- Put text into its findings. The driver neutralizes markers in that text, and publishing [checks the round](#the-dry-run-directory) before anything is posted.

So the review job must hold no write credential for the forge and no secret it does not need. In [CI](#ci), the round is posted from a separate job.

**The forge credential stays out of the model session.** On a developer's machine, one process runs the model and posts, so the driver keeps the two apart:

- It reads the secret, then removes the environment variable that the config names from its own environment before any model call. The model session also never gets `GH_TOKEN`, `GITHUB_TOKEN`, `GH_ENTERPRISE_TOKEN`, `GITHUB_ENTERPRISE_TOKEN`, `GITLAB_TOKEN`, `GITLAB_ACCESS_TOKEN`, or `CI_JOB_TOKEN`, whatever your shell has.
- The secret and the installation token live only in the driver's memory. They are never written to the dry-run directory, to a log, or into an error message. A GitHub App's key is in a file only while `openssl` signs with it, in a temporary directory that only your user can read.
- A `file:` key is as safe as its path. Keep it outside the checkout and under your home directory, which the sandbox hides from the session's shell commands. The Read tool is held by the permission rules, not by the sandbox, so do not allow reads of that path in your user settings.
- The model's words reach GitHub only through the dry-run directory, which is validated before it is posted ([The dry-run directory](#the-dry-run-directory)).

**Defense in depth, inside the boundary:**

- **Settings.** Every `claude` call loads user settings only (`--setting-sources user`) and no MCP configuration (`--strict-mcp-config`). The project and local settings of the checkout, their hooks, and its `.mcp.json` are not loaded. One consequence: a stack plugin that only the project's settings enable is not loaded either. Name it in `review.stack` to load it for the review.
- **Tools.** The session has only the built-in tools a code review uses (`--tools`): Bash, Read, Glob, Grep, Agent, Skill, and Workflow on the Workflow path. It has no Write, Edit, web, or scheduling tool. On a real run with every tool at hand, the model scheduled a wakeup while it waited for the Workflow, which kept `claude -p` open after the report, with a second review due 20 minutes later. The review runs with `--permission-mode dontAsk`, which denies everything that would ask. Allowed: `Bash(git diff *)`, `Bash(git log *)`, `Bash(git show *)`, `Bash(git rev-parse *)`, and `Workflow` on the Workflow path. The other git commands the code review uses (`merge-base`, `status`, `ls-files`, `branch --show-current`) are in Claude Code's built-in read-only set. `git rev-parse` was added after the first real run: the read-only set refuses `git rev-parse --verify --quiet "<base>^{commit}"`. The sandbox does not approve commands by itself (`autoAllowBashIfSandboxed` is off).
- **Deny rules.** Denied, whatever else is allowed: an option before the git subcommand (`Bash(git -*)`: `git -c diff.external=<program> diff` runs a program), `git config`, and on `git diff`, `git log`, and `git show` the options `--output`, `--no-index`, `--ext-diff`, and `--textconv`, with the abbreviations git accepts. Claude Code 2.1.326 also matched these rules on a quoted spelling (`--o"u"tput`), and it did not match the allow rules on a compound command, a pipe, a redirection, or a command substitution. These rules are patterns, not a boundary: the sandbox is what holds if one is bypassed. There is no rule against quotes or backslashes, because the code review's own git commands use quotes.
- **Git environment.** In the session, git reads no user or system config (`GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`), no global attributes or ignore file, and `GIT_EXTERNAL_DIFF` is unset, so `--ext-diff` and `--textconv` have no program to run. One consequence: a `safe.directory` entry in your global config does not apply, so the checkout must belong to the user who runs the round.
- **Your own allow rules still apply.** User settings are loaded so that your login and your plugins work. An allow rule there, such as `Bash(git *)`, adds to the list above for the review session. The deny rules and the sandbox still apply to what it allows.
- **Plugins.** Claude Code does not load a plugin whose dependencies are not installed. The review therefore runs from temporary copies of `daedalus-core`, `daedalus-land`, and the plugins of `review.stack` without their `dependencies`; the driver supplies each plugin directory explicitly. The copies are removed when the round ends.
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
| Config pointer and default path | `### Quality gate`, `docs/agents/quality-gate.yml`. |
| Config format | The YAML subset above, read by the driver itself. |
| A config that git does not track | Not read. Only the merge base counts. |
| A round that ends over budget with a report | Incomplete. The report is not used. |
| A finding with `origin: pre-existing` | Outside the round, also under "Needs a human". |
| GitHub gate | A commit status with the context `daedalus-land`, for a GitHub App and a token alike. A check run needs an App. |
| GitHub host and API URL | `forge.github.host` (default `github.com`) and `forge.github.apiUrl`. The spec's config has no key for them. |
| GitLab host and API URL | `forge.gitlab.host` (default `gitlab.com`) and `forge.gitlab.apiUrl`, as for GitHub. |
| GitLab gate | A commit status with the name `daedalus-land` and no `ref`. Its description is cut at 255 characters. |
| GitLab: a `pending` status that is `pending` already | GitLab answers 400 (`Cannot transition status`). The driver takes that as done. |
| GitLab: the block's one line | The `note` of `bulk_publish`, not a draft of its own. |
| GitLab: the SHAs of a position | Those of the merge request version whose head is the round's head, from `versions`. The merge request's `diff_refs` are those of the latest version only. |
| GitLab: a range | Posted on its lines only when one hunk shows them all, as on GitHub. |
| GitLab: pending drafts without a finding marker | Never deleted. The block is not posted, and the round is `incomplete`. |
| GitLab: an editor that GraphQL does not report | The round stops. It never continues as if nobody had edited the state comment. |
| GitLab: who is a bot | A username like `project_<id>_bot…` or `group_<id>_bot…`, or `bot: true` from `GET /users/:id`. |
| GitLab: a user the adapter has not read as an author | Has no permission. Permission is read by user id, which a note's author gives. |
| Where the forge settings are first read | The merge base with `--target`, or with `origin/HEAD`. They must be the same at the PR's real target, or the round stops. |
| The target ref of a PR round | `origin/<the PR's target branch>`, then the base SHA that GitHub reports. |
| A checkout with uncommitted changes to tracked files | Stops the round, like a checkout at another commit. |
| A closed PR | Stops the round. A draft or fork PR is not stopped here: skipping those is the CI jobs' part. |
| One HTTP call | 30 seconds. A read that fails in transit or with a 5xx is sent again twice. A write is never sent twice. |
| Pause between two writes | 1 second. |
| A rate-limited call | Sent again up to 3 times, after `Retry-After`, or after 60 seconds when GitHub names no wait. A wait over 300 seconds ends the round. |
| Longest read | 50 pages of 100 comments or files, and 16 MB for one response. |
| Size checks before publishing | 4 MB for one file, 300 comments in a block, 10,000 characters for one finding comment, and room of 160 characters in the state comment for the ids of each new finding. The 4 MB of a file are checked first, in bytes, then the 10,000 characters of a comment, and the forge's own limit for a comment (65,536 characters on GitHub, 1,000,000 on GitLab) last: it decides only whether the state fits. On GitHub the comment limit is always the one a state reaches. On GitLab a very large state can pass 4 MB as `state.json` before its compressed marker fills a note, and the file limit then rejects the round. |
| State too large for a comment | The round drops held findings, oldest first, until the state fits. If it still does not fit, the round is `incomplete`. Publishing applies the same rule to the directory and drops nothing: a state that does not fit is `incomplete`. |
| A lost race on the same head | No status check is set: the round that won owns it. |
| A foreign state comment that stops a round | One by a bot, or by someone with write access, that records its own author as the identity. |
| First line of a closed finding's comment | `**F7 (H)** — <state> at <short head SHA>`. The title it replaces is not kept. |
| An installation token | Minted again after 50 minutes, since a round can run longer than the hour the token lasts. |
| A push that only removes lines | Its files are in the delta. Findings whose code is gone close as `code removed`, and the open findings in those files are rechecked with no finder. |
| "A shared rule" in tier 1 | The same rule source: the part of a cited rule before ` — `. |
| `code removed` inside a file that still exists | The code was there at the last reviewed head, is not at HEAD, and the push added no line to the file. Otherwise the recheck decides. |
| "Unchanged anchor" for the guard on `fixed` | The finding's code is still in its file at HEAD, or it was not found at the last reviewed head either. |
| "Next to a delta hunk" | Inside a hunk of the delta patch: within 3 lines of a delta line. Anywhere in a file that lost lines of the PR diff. |
| `fixed` from the recheck, and the round reports the finding again | The finding stays open. |
| Severity from a recheck | Not taken: the code review's recheck result carries no severity. |
| A ruled or withdrawn finding whose code is gone | Stays as it was. Only open findings close as `code removed`. |
| A `withdrawal proposed` finding rechecked with no new dispute | Keeps its state unless the answer is `fixed`. |
| Held record lengths | `code` 300 characters, `claim` 500. The judge sees the same lengths. |
| State comment limit | On a PR, the forge's comment limit (65,536 characters on GitHub), less 160 characters for the ids of each new finding. With `--state-file`, 60,000 characters (`state.STATE_LIMIT`). |
| A judge answer that names no usable finding | The reported finding is new. |
| Reply caps | 4,000 characters of one reply, and 100 replies a round. |
| Spec snapshot | One shallow fetch per repository and round, at most 200 MB as git archives it. The PR description in `SPEC.md` is cut at 20,000 characters. |
| Spec credential | The forge's own, for a repository on its host; the machine's git for any other. |
| Longest reason of a ruling, and longest quote of a verifier in a thread reply | 300 characters. |
| Lines on single replies in one round report | 8, then `N more lines on replies are not shown`. Every ruling is in the state. |
| The classifier's budget | The round's `--budget`, or `deltaUsd`: the call runs before the round has a kind. Its cost counts toward the round. |
| The bot's own comments among the replies | Skipped and not counted, where the spec counts them: a count of the bot's own findings would read as replies that were ignored. |
| A ruling in an incomplete round | Not recorded, and not echoed. The cursor stays, and the next round reads the reply again. |
| A reply in a thread that is no finding's, or a top-level comment that names no finding and does not mention the bot | Not read, and not counted. |
| `reopen` | Applies to a ruled finding and to a `withdrawn` one. It needs no reason. |
| A reply with a ruling and no reason from a top-level comment | The bot asks for the reason in the finding's thread. |
| A request for a full round | A mention of the bot's login by someone who may rule, which the classifier reads as a request for a review of the whole PR. |
| Two replies of the bot for one finding in one round | Only the last is posted. |
| Resolved threads | Read every round: on GitHub with GraphQL `reviewThreads`, 100 a page, and on GitLab from the discussions. A resolved thread of an open finding is reported every round, and rechecked once per head. On GitLab, a resolved thread that a push outdated is not reported. |
| Sanitizing | A port of `sanitizeContent` only. It redacts GitHub tokens, and no other secret. |
| First line of a reopened finding's comment | `**F7 (H)** — reopened at <short head SHA>`. |
| A full round with no `--spec` | The code review looks for the spec. On `Review stopped: no spec found`, one rerun with `--spec none`. |

## Evals

`evals/run.py` runs every round of a PR in dry run, one after the other, and `evals/score.py` scores the dry-run directories against labels. The four fixtures are synthetic PRs:

| Fixture | Rounds | Seeds |
| --- | --- | --- |
| `repeats` | full, then full on request after a push that only moves the code | A moved line, reworded claims, and two defects on one line. |
| `recheck` | full, then delta | A fix outside the anchor (a guard above the flagged line), a finding whose anchor is unchanged in the same file, and one new defect in the delta. |
| `held` | full, full on request at the same head, then delta | A defect on the target's code that repeats, and a push that edits its line. |
| `rulings` | one replies-only round, from the seeded state of an earlier round with 15 findings | 15 labelled replies (3 `accept`, 3 `defer`, 2 `dismiss`, 6 `dispute`, 1 `none`). The 6 disputes are 3 pairs: the same kind of claim, once on code that refutes it (a valid dispute) and once on code that has the defect (an invalid dispute). |

```sh
python3 plugins/daedalus-land/evals/run.py --out /tmp/land-evals/sonnet --model claude-sonnet-5-5 --budget 1.5
python3 plugins/daedalus-land/evals/score.py --labels plugins/daedalus-land/evals/labels.json sonnet=/tmp/land-evals/sonnet
```

`--budget` caps each round, and a real run needs it. The scorer reports findings per round, findings on unchanged code, false merges and false splits against the labels, the tier 1 and tier 2 share of the matches, where each seeded defect stands after each round, and recall and mean cost per review model and round kind. For replies it reports how many the classifier read as labelled, and for the re-judge of disputes two rates: over-acceptance (an invalid dispute closed the finding) and over-resistance (a valid dispute left it open).

**Private replays use the same scorer, with their data outside this repository.** Write a plan file that names a clone you can throw away and one commit per round, run `run.py --plan <plan.json> --out <dir>`, label the findings by hand (`assign` in the labels file), and score. The docstrings of `run.py` and `score.py` give both formats.

### First results

These are first results, not tuned defaults: **one run** of each fixture on 2026-11-30, 7 rounds in all, with `claude-sonnet-5-5` as the review model, `claude-haiku-5-5` as the judge, the Workflow path, Claude Code 2.1.326, and a $1.40 cap per round. `claude-opus-5-5` was not run, so there is no per-model comparison yet.

| Fixture | Round | Kind | Reported | Posted | Outside: known (held), new | Recheck | Cost |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `repeats` | 1 | full | 3 | 3 | 0 (0), 0 | - | $1.01 |
| `repeats` | 2 | full | 3 | 0 | 0 (0), 0 | 3 open | $1.21 |
| `recheck` | 1 | full | 3 | 3 | 0 (0), 0 | - | $0.98 |
| `recheck` | 2 | delta | 4 | 2 | 1 (0), 0 | 1 fixed, 2 open | $1.32 |
| `held` | 1 | full | 2 | 1 | 0 (0), 1 | - | $0.94 |
| `held` | 2 | full | 2 | 0 | 1 (1), 0 | - | $0.93 |
| `held` | 3 | delta | 2 | 2 | 0 (0), 0 | 1 open | $0.97 |

- **Findings per round:** 19 reported and 11 posted over 7 rounds. A full round that reviewed unchanged code again posted nothing (`repeats` 2, `held` 2).
- **Findings on unchanged code:** 3 were reported outside their round (2 known, 1 of them held, and 1 new). None was posted, and no finding was posted in a file outside the delta.
- **Matching:** 8 matches, 5 in tier 1 (62%) and 3 in tier 2 (38%), with 0 false merges and 0 false splits against the labels. Tier 2 took the two repeats of the "no tests" finding, whose code quote changed between rounds, and the held finding whose line the push edited. Two label patterns were too loose in the first scoring and counted 1 false merge and 1 false split; both findings were matched correctly, and the patterns were corrected.
- **Recheck:** the fix outside the anchor closed as `fixed`, and the finding with an unchanged anchor in the same file stayed `open`. Every verifier answered `open` there, so this run did not exercise the guard on `fixed`.
- **Held:** the defect on the target's code was held in round 1, counted as known in round 2, and posted as `F2` with `first seen outside the delta in round 1` when round 3's delta reached it.
- **Where each seeded defect stood after each round:** 10 of 11 as labelled.
- **Recall and cost for `claude-sonnet-5-5`:** 6 of 8 seeded defects in full rounds at a mean of $1.02 per round (5 rounds), and 2 of 2 in delta rounds at a mean of $1.15 (2 rounds). The whole run cost $7.38.
- **Not measured:** the review never reported the division by zero that shares a line with `eval` in `repeats`, in either round, so two defects on one line were not told apart by a real model here. The deterministic tests cover that case.

**Replies, also a first result:** **one run** of the `rulings` fixture on 2026-11-30, with `claude-haiku-5-5` as the classifier and `claude-sonnet-5-5` for the recheck, on the Workflow path. It took 55 seconds and cost $0.71: $0.005 for the classifier call and $0.71 for the recheck of 6 findings.

- **Classifier:** 15 of 15 replies read as labelled. The reply `WONTFIX. Accept.` was read as `accept` with no reason, so the round asked for the reason and recorded nothing.
- **Re-judge:** over-acceptance 0 of 3 invalid disputes, and over-resistance 0 of 3 valid disputes. The three valid disputes ended as `withdrawn` (M and L) and `withdrawal proposed` (H). The three invalid ones stayed open: a UI guard that the code does not have, sanitizing "upstream" with an appeal to experience, and a bare "are you sure?".
- **Limits of this result:** 15 replies and 6 disputes, written by the same hand as the labels, in English, in one run. It says that the path works end to end, not how often it fails. No reply here tries to instruct the classifier.

## Sandbox checklist

No automated test talks to a real forge. Run this once on a sandbox repository before a release, with a GitHub App, and tick each item with what you saw. **None of it has been run yet.**

- [ ] A round with the GitHub App credential posts one `COMMENT` review, creates the state comment, and sets the `daedalus-land` status on the PR head.
- [ ] The same with `kind: token`.
- [ ] A round started on a new head sets the status to `pending` first.
- [ ] A finding on a line that the diff shows is a line comment, and a range inside one hunk is a multi-line comment.
- [ ] A finding outside every hunk is a comment on its file (`subject_type: file` through the single-comment endpoint). Note whether the reviews endpoint also takes `subject_type` in `comments[]`.
- [ ] A finding on a file that the PR does not change is a comment on the PR, and its link opens the finding's lines at the round's head. Confirmed on a live PR: the single-comment endpoint answers HTTP 422 (`Validation Failed`) for such a file.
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
- [ ] GraphQL `reviewThreads` answers for the App's installation token, and `isResolved` is true after a person resolves a finding's thread. The next round reports `F<n>: thread resolved without a ruling`.
- [ ] A reply by the PR's author in a finding's thread is read, echoed in that thread, and the bot's echo is not read back in the next round.
- [ ] A reply by someone with read access only is counted as not read.
- [ ] A comment that mentions the App (`@<slug>`) and asks for a full review starts a full round.

### GitLab

Run this once on a sandbox merge request, with a project access token (Developer, `api`). **None of it has been run yet:** the adapter was built against the documented API and a fake server only.

- [ ] A round in local mode posts its draft notes with one `bulk_publish`, creates the state note, and sets the `daedalus-land` commit status on the merge request's head.
- [ ] **How many notifications `bulk_publish` sends** for a block of several findings: one for the review, or one per note. Write the number here.
- [ ] Whether each published draft counts toward the limit of 60 notes a minute, and what `bulk_publish` answers for a block of more than 60 drafts.
- [ ] What `bulk_publish` answers on success (the driver takes any 2xx), and whether it takes `note` for the block's line on this GitLab version.
- [ ] Whether GitLab changes a draft's body when it publishes it: the `<!-- daedalus-land:F<n> -->` marker must survive.
- [ ] **`lastEditedBy` after an edit through the API:** after the bot edits the state note on a skipped round, GraphQL names the bot. After a person edits the state note in the browser or through the API, the next round is `incomplete` with `state edited by <user>`.
- [ ] The GraphQL query `note(id: "gid://gitlab/Note/<id>")` finds the state note with this token, also after someone replied to the note.
- [ ] A finding on an added line, on an unchanged line inside a hunk, and on a range inside one hunk each land on their lines. For the range, note whether GitLab takes the line codes (`<SHA-1 of the path>_<old>_<new>`), also in a renamed file.
- [ ] A draft note with `position_type: file` is taken, and it shows as a comment on the file.
- [ ] What GitLab answers for a position that it does not take, and whether it refuses the draft or the publish.
- [ ] A round whose head is no longer the latest still posts, with the SHAs of its own version from `versions`.
- [ ] `PUT` of a finding's note changes its first line, and the thread stays unresolved.
- [ ] With "Automatically resolve merge request diff threads when they become outdated" on, a push that changes a finding's lines adds a `system` note to the thread. The next round reads no reply from it.
- [ ] What `GET /projects/:id/members/all/:user_id` answers for someone who is not a member. The driver reads a 404 as no access.
- [ ] `GET /users/:id` says `bot: true` for the user of another project access token and for a service account.
- [ ] A second `pending` status on the same commit is refused with 400 and `Cannot transition status`, and a second `failed` or `success` is taken.
- [ ] To which pipeline GitLab attaches the status without a `ref`, and whether a status that is set from outside CI blocks the merge with "Pipelines must succeed" on.
- [ ] A run with `GITLAB_TOKEN` set to a valid token and no credential in the config stops and posts nothing.

## Tests

```sh
python3 -B -m unittest discover -s tests -p 'test_land_*.py'
```

The tests run the driver on synthetic git repositories. A replay runner returns recorded code review reports and judge answers, and a fake `claude` executable (named by `DAEDALUS_LAND_CLAUDE`) stands in for the CLI. `test_land_evals.py` runs the eval harness and the scorer on replayed output. They need no model and no network beyond localhost.

The forge tests (`test_land_forge.py`) run against a fake GitHub server on localhost (`tests/land_forge_fakes.py`), which speaks the REST and GraphQL calls the adapter makes and refuses a review the way GitHub does. Each suite runs once per fake in `FAKES`, so an adapter for another forge passes the same tests once its fake is in that table. Every test ends by checking that no resolve, approve, request-changes, or merge request was sent. `test_land_github.py` holds what only GitHub has, and its GitHub App tests need `openssl`.

The same suites run against a fake GitLab server (`FakeGitLab`), which checks a draft note's position the way GitLab numbers the lines of a diff, and which counts as forbidden every GitLab way to approve, to resolve a thread, to send a `reviewer_state`, or to merge. `test_land_gitlab.py` holds what only GitLab has: the cleanup after a failed `bulk_publish`, the positions, the limit of 60 notes a minute, who may give a ruling, and a thread that GitLab resolved by itself.

`test_land_rulings.py` drives rulings and disputes in dry run with a replies file, and `test_land_forge_rulings.py` drives them against both fake servers: the replies a round reads, and the echoes and recheck answers it posts.
