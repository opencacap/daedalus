# Daedalus

Daedalus is a collection of plugins for Claude Code and Codex. Install one for the job in front of you. You do not need to adopt a team workflow to review code, edit a document, or use a stack guide.

For example, a branch changes the divisor in `mean()` from `len(values)` to `len(values) - 1`. A [local code review](plugins/daedalus-core/README.md) can flag the wrong denominator, point to the line and explain why the result is wrong: the mean of 2 and 4 becomes 6 instead of 3. It does not post to a PR. [Try the fixture](plugins/daedalus-core/evals/seeded-bug/fixture.sh).

## Choose a plugin

| I want to… | Install | Start here |
| --- | --- | --- |
| Review a change before pushing | `daedalus-core` | Run `/daedalus-core:code-review --spec none` on a committed feature branch. Omit `--spec none` when you have a spec. [Review options and repo configuration](plugins/daedalus-core/README.md) |
| Track findings over several PR rounds | `daedalus-land` and its required reviewer, `daedalus-core` | [Preview a round](plugins/daedalus-land/README.md#run-a-round) before enabling forge writes. The driver uses a signed-in Claude CLI, even when invoked from another host. |
| Edit a proposal or draft a team update | `daedalus-writing` | Try `/daedalus-writing:clarity review proposal.md` for English. [Choose a writing skill](plugins/daedalus-writing/README.md) by language and audience. No session hook. |
| Get technical guidance for a stack | A stack plugin from the list below | Choose the technology you use; the other packs are optional. |
| Use the maintainer’s complete engineering workflow | `daedalus-team-workflow` and its dependencies | [Team setup and migration](plugins/daedalus-team-workflow/README.md). This opts into session rules, Matt Pocock’s workflow, Caveman and Ponytail. |

## Install

For Claude Code, add this marketplace once, then install the selected package. For example:

```text
/plugin marketplace add opencacap/daedalus
/plugin install daedalus-writing@daedalus
```

For Codex:

```sh
codex plugin marketplace add opencacap/daedalus
codex plugin add daedalus-writing@daedalus
```

Select a skill from the installed plugin. Codex does not automatically install manifest dependencies: install each listed dependency for Land or the team workflow. Only trust hooks for packages whose session behavior you want. The writing and core review packages have none. The Java and React build-resolver agents are Claude Code only.

To offer the same package to a Claude Code project team, commit this to `.claude/settings.json`. Claude Code offers it when a teammate trusts the repo.

```json
{
  "extraKnownMarketplaces": {
    "daedalus": { "source": { "source": "github", "repo": "opencacap/daedalus" } }
  },
  "enabledPlugins": { "daedalus-writing@daedalus": true }
}
```

## Stack and design plugins

- **Backend:** `daedalus-java`, `daedalus-springboot`, `daedalus-python`, `daedalus-fastapi`, and `daedalus-postgres` cover their respective languages, frameworks, and database. Choose both a framework and a language pack if you want both kinds of guidance.
- **Frontend:** `daedalus-typescript`, `daedalus-frontend`, `daedalus-react`, and `daedalus-nextjs`. In the frontend package use `frontend-design` for an initial design, `make-interfaces-feel-better` for polish, `webapp-testing` to inspect a running app (Python Playwright and a browser required), or `e2e-testing` to maintain a test suite.
- **Infrastructure:** `daedalus-infra` provides Docker guidance. For AWS or Terraform integration, separately select the corresponding upstream plugin and configure its credentials or Docker runtime.
- **Design critique:** [daedalus-impeccable](plugins/daedalus-impeccable/README.md) has its own design workflow and detector hooks. Use it instead of running a second design workflow on the same task.

## Upgrading from the bundled core

Previously every stack and writing package led to core, and core included engineering and testing rules, Matt’s skills, Caveman and Ponytail. To keep that behavior, **explicitly select the [team workflow](plugins/daedalus-team-workflow/README.md) when upgrading**. To keep only review, explicitly select core. To get only a stack or writing package, select it alone; check existing explicit installs before removing anything. Package changes do not undo edits already made to a repository or remove previously enabled plugins from a user profile.

The local review command and JSON report format are unchanged. A repo-specific testing requirement should be recorded in repo standards: installing a reviewer alone does not make TDD or an 80% coverage target a review finding.

## Contributing a plugin

Describe who can use it independently, what they can accomplish, and one example that demonstrates it. Keep a dependency only if an advertised operation requires it; put helpful companions in the usage guide. State which hosts were tried, what hooks or external services run, and who maintains imported code.

Add the plugin manifest under `plugins/`, register it in the [marketplace](.claude-plugin/marketplace.json), and run `claude plugin validate --strict .` and `claude plugin validate --strict plugins/<name>`. Keep [source revisions and local changes](docs/upstream-skills.md) with vendored skills. For third-party plugins with session hooks, review the upstream hook and script diff before changing the pinned commit SHA.

## License

MIT. See [LICENSE](LICENSE) and [third-party notices](THIRD_PARTY_NOTICES.md).
