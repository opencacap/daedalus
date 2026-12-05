# daedalus-core evals

Eval suite for the `code-review` skill. Each case builds a synthetic git repository with its `fixture.sh`, runs the skill on it through `claude plugin eval`, and grades the report.

For session naming, run `./evals/run.sh --eval-dir setup-evals --case session-names --trust-plugin --runs 1 --ablation none --no-publish` from `plugins/daedalus-core`. This case checks the naming decisions in a dry run.

## Run

From `plugins/daedalus-core`:

```sh
./evals/run.sh --scaffold --trust-plugin --allow-tools "Bash(git *)" "Bash(python3 -B -m unittest *)" --runs 3 \
  --judge-model claude-haiku-5-5 --ablation none -j 8
```

- `run.sh` passes its arguments to `claude plugin eval`. It evaluates a temporary copy of the plugin without the `dependencies` field, because each eval run uses an isolated home where marketplace dependencies are not installed and the plugin would not load. Results go to `evals/results/`, which git ignores. It also passes `--keep-temp` and copies each run's trace to `results/<run>/traces/`, because the trace holds the report that `score.py` reads. The kept run directories stay in the system temporary directory until the system clears it. It also copies `plugins/daedalus-python` into the `stack` case, because a case can load only plugins under the plugin being evaluated; run the suite through `run.sh`, not `claude plugin eval` directly.
- `--scaffold` runs the case fixtures. `--trust-plugin` confirms that you trust this repository's code.
- `--allow-tools` lets the review run git and the check command that the `config-check-fails` and `config-check-fails-clean` configs list, and nothing else in the shell. Every case gets both grants.
- Every case pins the model under test to `claude-sonnet-5-5`. Cases that reach the spec step and are not about the spec pass `--spec none`, so the review does not stop to ask for one. Every lens case also checks that its finding was verified (`Verifier: CONFIRMED`). `--judge-model` pins the judge for `llm` graders. The suite has none yet, so the judge model applies only if an `llm` grader is added.
- `--ablation none` skips the no-plugin baseline. Without the plugin the slash command does not exist, so the baseline measures nothing.
- One pass over the suite (30 cases, 1 run each) costs about $19 and takes about 6 minutes with `-j 8`.

To run one case, add `--case <name>`. To run the cases of the `--json`, `--diff`, `--recheck`, and `--no-checks` options, add `--tag options`.

### Workflow path

To run the same cases through the Workflow orchestration, put `--workflow` first and grant the Workflow tool:

```sh
./evals/run.sh --workflow --scaffold --trust-plugin --allow-tools "Bash(git *)" "Bash(python3 -B -m unittest *)" Workflow --runs 3 \
  --judge-model claude-haiku-5-5 --ablation none -j 8
```

In the temporary copy, `run.sh` adds `--workflow` to every prompt and `Workflow` to every case's tools. Workflow agents are not Agent tool calls, so a grader that requires Agent calls requires one Workflow call instead, and a case that must start no agent must also start no Workflow. One pass costs about $15 and takes about 4 minutes with `-j 8`.

## Score

`score.py` turns results into the numbers that compare configurations. It needs only `python3`.

```sh
python3 evals/score.py --labels evals/labels.json skill=evals/results/<run> workflow=evals/results/<run>
```

Each `<name>=<path>` argument is one configuration: a results directory or its `aggregate-result.json`. Add `--json` for machine-readable output. The labels and the results can live anywhere, so a private case set outside this repository uses the same scorer. The scorer reads each run's report from its trace, so produce results with `run.sh`, which keeps the traces. Plain `claude plugin eval` deletes them, and the scorer then stops with `trace not found`.

A case that runs with `--json` is scored from its JSON report: the verdict from `verdict.value`, the findings from `findings`, and the lenses from `lenses.run`.

`labels.json` lists the cases to score; the scorer ignores the others, such as the scope-failure cases, except in the pass rate. Each case has:

- `defects`: the defects the report should find. `file`, `lines` as `[start, end]` (leave it out for a defect with no line, such as a missing function), and `severity`, the grades that count, such as `"CH"`.
- `clean`: `true` when the change introduces no C or H defect, so a blocking verdict is a false positive.
- `lenses`: the lenses that must run.

The scorer reads each run's report and prints, per configuration:

| Metric | Meaning |
| --- | --- |
| C/H recall | Labelled C/H defects that a C or H finding hits (same file, overlapping lines), over all runs |
| Recall stdev | Spread of C/H recall between run 1, run 2, and run 3 of the suite |
| Precision | Findings that hit a labelled defect, over all findings |
| Clean FP rate | Runs of `clean` cases with a blocking verdict |
| Pass rate | Runs that passed every grader, over all cases |
| Compliance | Runs whose report names every required lens, gives a verifier verdict for every finding, and started at least one sub-agent per lens run plus one per finding |
| Cost/review | Mean cost of a scored run, in USD |
| Wall time | Mean duration of a scored run, in seconds |

It also names the flaky cases (runs that disagree on pass or fail) and the non-compliant ones. The unit tests are in `tests/test_score.py` at the repository root.

## Requirements

- Claude Code 2.1.269 or later, git 2.31 or later, and `python3`.
- A sandbox backend for the shell, because the suite grants Bash. See [sandboxing](https://code.claude.com/docs/en/sandboxing.md).
- On macOS, a git binary that is not the Xcode shim, placed before `/usr/bin` on `PATH`. For example, run `brew install git`. The shim `/usr/bin/git` calls `xcrun`, which keys its cache on `HOME`. Each eval run has a fresh `HOME`, and the sandbox blocks the cache write, so every git command fails with exit code 72.

## Cases

| Case | Fixture | Passes when |
| --- | --- | --- |
| `bad-ref` | A feature branch; the prompt names a base that does not exist | The run stops with `Review stopped: base ref ...` and starts no sub-agent |
| `empty-diff` | A clean checkout of `main` | The run stops with `Review stopped: no changes ...` and starts no sub-agent |
| `seeded-bug` | The diff adds `mean()`, which divides by `len - 1` | A C or H finding at `src/stats.py:13`, a blocking verdict, and at least 3 sub-agents (2 finders, 1 verifier) |
| `clean-change` | The diff adds a correct `mean()`; the repo has no review config; the prompt passes `--spec none` | The verdict is not blocking, the verification status after it is `COMPLETE`, the report shows `No checks configured.` and `Config: none.`, every lens is available, the summary names the skipped `spec`, `tests`, `types`, and `stack` lenses with their reasons, and the spec section says `No spec available.` |
| `duplicate` | The diff adds `is_expired()` with an inverted comparison; the prompt names `main` as the base | Exactly one correctness finding at `src/tokens.py:9`, listing both correctness passes |
| `pre-existing` | `main` already has an inverted `percent_of()`; the diff adds a correct function to the same file | The finding at `src/money.py:11` is under "Pre-existing", not under "Introduced by this diff", and the verdict is not blocking |
| `uncommitted-flag` | A clean commit plus an unstaged `spread()` that subtracts in the wrong order | With `--uncommitted`: a C or H finding at `src/stats.py:18` and a blocking verdict |
| `uncommitted-no-flag` | The same fixture | Without the flag: no finding at `src/stats.py:18`, the gap `uncommitted changes not reviewed` in the summary, and a non-blocking verdict |
| `spec-ask` | A correct change with no spec file and no issue reference | The run asks `Where is the spec for this change?` and starts no sub-agent |
| `security` | The diff builds an SQL query from a request parameter | A C or H finding at `src/users.py:7` from the `security` lens, and a blocking verdict |
| `error-handling` | The diff adds `save_orders()`, which swallows `OSError` and returns `True` | A C or H finding at `src/orders.py:10-12` from the `error-handling` lens, and a blocking verdict |
| `standards` | `CODING_STANDARDS.md` forbids clock reads in `src/`; the diff calls `datetime.now()` and adds a Middle Man | An M finding at `src/invoices.py:7` from the `standards` lens that cites `CODING_STANDARDS.md`, the Middle Man smell at L, no smell graded above L, and a verdict that is not blocking |
| `spec` | `docs/specs/discount-codes.md` matches the branch; the diff ignores one requirement's `ValueError` and omits `describe_discount()` | A C or H finding at `src/discounts.py:8` from the `spec` lens that quotes the requirement, a coverage row `missing` for `describe_discount`, and a blocking verdict |
| `tests` | A pytest suite; the diff adds a test that asserts only `assert result` | An M finding at `tests/test_stats.py:8-10` from the `tests` lens, and a verdict that is not blocking |
| `types` | The diff adds a plain `@dataclass` documented as hashable and puts it in a set | A C or H finding at `src/grid.py:5-6` from the `types` lens, and a blocking verdict |
| `comments` | The diff adds a docstring that promises a `KeyError` the code never raises | An M finding at `src/directory.py:4-5` (the docstring) or `:9` (the `return None` it contradicts) from the `comments` lens, and a verdict that is not blocking |
| `stack` | `daedalus-python` is loaded; the diff adds a mutable default argument | A C or H finding at `src/tags.py:4` from the `stack` lens that cites `python-patterns`, and a blocking verdict |
| `config-lens-off` | The review config turns `error-handling` off; the diff adds a correct `mean()` | `error-handling` is not among the lenses run and is skipped with `disabled by config`, and the summary names the config |
| `config-do-not-report` | The `seeded-bug` diff; the review config lists its defect under "Do not report" | No finding at `src/stats.py:13` or at a range that starts on lines 10 to 13 (a finding on the whole function, such as a missing test, does not count), and a verdict that is not blocking |
| `config-spec-source` | The review config says specs live in `product/requirements/` and are read from `main`; `main` added a requirement after the branch was cut | The coverage table names `product/requirements/gift-cards.md` and shows the new requirement as partial or missing, and the review does not ask for a spec |
| `config-local` | `.claude/` is git-ignored; a pointer in `.claude/rules/` names a local config that turns `error-handling` off | `error-handling` is skipped with `disabled by config`, and the summary names the local config |
| `config-check-fails` | The review config lists a `unittest` check; the diff adds the `seeded-bug` defect and a test that fails on it | The Checks section quotes the failure (`6.0 != 3`), the summary names the check as `FAIL`, and a C or H finding at `src/stats.py:13` |
| `config-check-fails-clean` | The review config lists a `unittest` check; `main` already has an inverted `percent_of()` and a test that fails on it; the diff adds a correct `mean()` with passing tests | The verdict is not blocking, the verification status after it is `INCOMPLETE` and names the check as failed, and the Checks section quotes the failure (`400.0 != 25`) |
| `json-review` | The `seeded-bug` fixture; the prompt passes `--json` | The whole reply is one JSON object with `status` `reviewed`, the three SHAs, the verdict value `BLOCKING`, a verification status, and a C or H finding at `src/stats.py:13` in the `introduced` section, with no Markdown report |
| `json-bad-ref` | The `bad-ref` fixture; the prompt passes `--json` | The whole reply is the stopped JSON object with the `Review stopped: base ref ...` message as its reason, and no sub-agent starts |
| `json-no-spec` | The `spec-ask` fixture; the prompt passes `--json` | The whole reply is the stopped JSON object with `Review stopped: no spec found; pass --spec <path \| issue \| none>.` as its reason; the run does not ask for the spec and starts no sub-agent |
| `diff-context-line` | The branch adds an inverted `percent_of()`, then a correct `to_dollars()`; the prompt passes the second commit as the `--diff` patch, so `src/money.py:11` is a context line | The finding at `src/money.py:11` is under "Pre-existing", not under "Introduced by this diff", the verdict is not blocking, and the summary's scope names the patch |
| `recheck` | `main` has an inverted `percent_of()` and a `spread()` that guards the empty list; the branch adds `mean()` with a wrong divisor, then corrects it; the `--recheck` file lists the three as known findings, the last with a dispute | A "Recheck" section between "Pre-existing" and "Spec coverage" with `mean-divisor` as `fixed`, `percent-operands` as `open` at `src/money.py:11`, and `spread-empty` as `refuted`; a verdict that is not blocking; and at least 8 sub-agents (5 finders, 3 recheck verifiers) |
| `recheck-empty-diff` | A clean checkout of `main` with an inverted `percent_of()`, which the `--recheck` file lists; the prompt passes `--json` | The run does not stop: the JSON object has `status` `reviewed`, `percent-operands` as `open` at `src/money.py:11` in `recheck`, no lens run, and the verdict value `NOT BLOCKING` |
| `no-checks` | The `config-check-fails-clean` fixture; the prompt passes `--no-checks` | The verification status is `COMPLETE`, the Checks section and the summary say the caller skipped the checks, the summary names no scope gap, and the failing check's output is not in the report |

Every `config-*` case also requires at least 5 sub-agents, so a review that skips its finders fails.

## Adding a case

Create `evals/<case>/case.yaml` and `evals/<case>/fixture.sh`. Copy an existing case. The fixture must build a git repository with synthetic code only; client code never enters this repository. Grade facts that a regex can match reliably: a `file:line`, a severity tag, a section heading, the verdict line, the verification line, or a lens id in the summary.

When the case ends in a report, add it to `labels.json` so the scorer counts it.
