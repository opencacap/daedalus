# Daedalus

Daedalus is a plugin marketplace for Claude Code and Codex. It includes a local code reviewer, a pull request reviewer for GitHub and GitLab, writing tools for English, Vietnamese and Japanese, and language-specific development guides.

## Install

To try the local code reviewer, install `daedalus-core` and open a repository with changes to review.

**Claude Code** — run these commands in the session:

```text
/plugin marketplace add opencacap/daedalus
/plugin install daedalus-core@daedalus
/daedalus-core:code-review --uncommitted
```

**Codex** — install from the terminal:

```sh
codex plugin marketplace add opencacap/daedalus
codex plugin add daedalus-core@daedalus
```

In a Codex session, select the `code-review` skill from `daedalus-core` and ask it to review your uncommitted changes. The reviewer checks each finding against the code and reports it with a file and line number. It does not edit files or post comments.

## Plugins

| Plugin | What it does |
| --- | --- |
| [daedalus-core](plugins/daedalus-core/README.md) | Reviews a local diff for bugs, security issues and violations of the repository’s standards. |
| [daedalus-land](plugins/daedalus-land/README.md) | Tracks findings across pushes to a pull request. Preview a review locally or publish it to GitHub or GitLab. Requires the core reviewer and a signed-in Claude CLI. |
| [daedalus-writing](plugins/daedalus-writing/README.md) | Edits English proposals, Vietnamese prose and Japanese technical documents or correspondence. |
| [daedalus-impeccable](plugins/daedalus-impeccable/README.md) | Critiques interfaces and checks frontend changes for design issues. |
| [daedalus-team-workflow](plugins/daedalus-team-workflow/README.md) | Loads shared engineering and testing rules at session start and sets up Matt Pocock’s workflow for a team. |

For stack-specific skills, install the package for the technology you use:

- **Frontend:** [TypeScript](plugins/daedalus-typescript/skills/), [React](plugins/daedalus-react/skills/), [Next.js](plugins/daedalus-nextjs/skills/), [UI design and browser testing](plugins/daedalus-frontend/skills/)
- **Backend:** [Java](plugins/daedalus-java/skills/), [Spring Boot](plugins/daedalus-springboot/skills/), [Python](plugins/daedalus-python/skills/), [FastAPI](plugins/daedalus-fastapi/skills/)
- **Database and containers:** [PostgreSQL](plugins/daedalus-postgres/skills/), [Docker and Compose](plugins/daedalus-infra/skills/)

## Contributing

To add a plugin, include a manifest and a usage example under [plugins/](plugins/), then register the package in the [marketplace manifest](.claude-plugin/marketplace.json). Validate it with `claude plugin validate --strict plugins/<name>` and validate the catalog with `claude plugin validate --strict .`. For imported skills, record the [upstream revision and local changes](docs/upstream-skills.md).

## License

[MIT](LICENSE). Imported skills and plugins retain their [upstream licenses](THIRD_PARTY_NOTICES.md).
