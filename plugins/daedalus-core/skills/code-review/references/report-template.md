# Report template

Write the report in this exact form. Replace every `<...>`. Keep the headings, the field labels, and their order.

## Tags

Each reported finding gets a tag: its severity letter and a number, for example `H2`. Number each severity from 1 in report order across all sections, so no tag repeats. Within a section, put the most severe first.

## Finding block

```markdown
**<tag> — <title>**
- Location: `<file>:<line>`
- Lenses: <lens ids, comma-separated>
- Code: `<quoted code>`
- Failure: <failure scenario>
- Rule: <cited rules; omit this line when the finding has none>
- Fix: <suggested fix>
- Verifier: <CONFIRMED | UNCERTAIN> — <citation>
```

## Report

```markdown
## Code review: `<base>`...HEAD

**Verdict: <BLOCKING | NOT BLOCKING>** — <reason>

**Verification: <COMPLETE | INCOMPLETE>** — <reason>

### Introduced by this diff

<CONFIRMED findings with origin introduced, or "None.">

### Needs a human

<UNCERTAIN C and H findings, or "None.">

### Pre-existing

<CONFIRMED findings with origin pre-existing, or "None.">

### Spec coverage

<the coverage table below, or "No spec available.">

### Checks

<one entry per check, as below, or "No checks configured.">

### Summary

Lenses run: <ids>. Lenses skipped: <id (reason), ...>. Findings: C<n> H<n> M<n> L<n> introduced, C<n> H<n> M<n> L<n> pre-existing, <n> need a human. Dropped: <n> suppressed, <n> refuted, <n> uncertain M/L. Config: <path, or none>. Checks: <`<command>` PASS | FAIL | NOT RUN, ...; or none>. Scope: <n> files, `<base>`...<HEAD, or HEAD plus uncommitted changes>. Scope gaps: <gaps, or none>.
```

## Options

- **`--recheck`.** Add this section between "Pre-existing" and "Spec coverage", with one line per known finding, in the order of the findings file. The citation is the whole text of the recheck verifier's `CITATION` line, with its `file:line`. Write `None.` when the file has no entry. Without `--recheck`, the report has no such section.

  ```markdown
  ### Recheck

  - <id> — <fixed | open | refuted | cannot tell> — `<file>:<line>` — <citation>
  ```

- **`--no-checks`.** The "Checks" section is `Checks skipped by caller.`, and the summary says `Checks: skipped by caller.`
- **`--diff`.** The summary's scope is ``<n> files, `<base>`...HEAD limited to patch `<the patch file's absolute path>`.``
- **`--json`.** Write the JSON object of `json-report.md` in place of this report.

## Check entry

````markdown
- `<command>`: <PASS | FAIL | NOT RUN (<reason>)>
  ```text
  <for FAIL only: the output lines that show the failure, quoted>
  ```
````

When the checks ran on a working tree with uncommitted changes, end the section with `Checks ran on the working tree, which holds uncommitted changes.`

## Coverage table

```markdown
Spec: <SPEC SOURCE>

| Requirement | Status | Evidence |
| --- | --- | --- |
| <requirement, quoted> | <done | partial | missing, plus "(unverified)" when its finding is uncertain> | <file:line, the tag of its finding, or none> |
```

When the spec lens ran but returned no coverage block, write `Spec: <SPEC SOURCE>` and `The spec lens returned no coverage table.`, and record that as a scope gap.

## Rules

- The verdict is `BLOCKING` only when "Introduced by this diff" holds a C or H finding. Its reason names those tags, for example `H1 and H2 are confirmed and introduced by this diff.` Otherwise the verdict is `NOT BLOCKING` and its reason is `no confirmed C or H finding introduced by this diff.`
- The verification status is on its own line after the verdict and never changes the verdict. It is `COMPLETE` only when no verification gap was recorded: every required check passed, and every finder and verifier returned a result. Its reason is then `every required check passed, and every finder and verifier returned a result.` Otherwise it is `INCOMPLETE`, and its reason names every verification gap, separated by `; `, for example ``check `npm test` failed; security returned no result.`` The verification gaps are:
  - ``check `<command>` failed``: a check from the review config failed.
  - ``check `<command>` not run: <reason>``: the host refused a check, or it timed out.
  - `<lens id> returned no result`, with the reason in parentheses when the finder gave one: a finder failed or returned neither findings nor `NO ISSUES`.
  - ``verifier for `<file>:<line>` returned no result``: a verifier failed or gave no verdict line.
  - ``recheck of `<id>` returned no result``: a recheck verifier failed or gave no result line.
- A skipped lens, a review with no checks configured, checks skipped with `--no-checks`, and a scope gap that is not in the list above leave the status `COMPLETE`.
- The summary is one paragraph. Name every scope gap in it, such as uncommitted changes that were not reviewed, a finder that returned no result, or a check that did not run.
