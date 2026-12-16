---
status: accepted
---

# The driver takes the spec snapshot, and the review session reads only the copy

A full round of `daedalus-land` reviews a change against its spec, but the review session runs in a sandbox that hides the home directory, reaches no network, and loads no MCP server. Most projects keep their specs in a repository of their own, so before this decision the `spec` lens never ran in a round: the review config pointed at a sibling clone or a tracker that the session could not reach.

## Decision

- The PR review config names the spec repositories (`spec.repos`): an https URL, a branch or tag, an optional subdirectory, and optionally `refFrom`, which takes parts of the ref from a file of the PR head.
- The driver, outside the session, fetches each repository shallow at its ref and copies its files into a spec directory, with `SPEC.md`: the pull request's title and description, then each repository with its ref and commit. The session may read that directory, and the code review gets it through `--spec`.
- The pull request's description is part of the spec in every full round, with or without spec repositories. No issue tracker is read: a project whose spec is a ticket puts what matters in the description.
- The forge adapter gives git the credential for a repository on its own host: a GitHub App mints a read-only token for that repository's own installation. For an owner other than the pull request's, it does so only when the person who runs the driver names that owner (`DAEDALUS_LAND_SPEC_OWNERS`): an App installed for many owners must not let one repository's config read another owner's code. Any other host, and an owner not named, is fetched with the machine's own git.
- A spec repository that cannot be read makes the round incomplete. A review without its spec does not pass.

## Considered options

- **A project script that writes the spec** (`spec.command`). It runs trusted code from the base branch and can reach anything, but every project writes and keeps its own, and a script that leans on sibling clones does not run in CI.
- **Give the session the spec sources**: read access to sibling clones, or an MCP server for the tracker. A sibling clone exists on one person's machine only. An MCP server or a network allowance would put a credential and a way out within reach of a session that reads untrusted code.
- **Read the tracker in the driver.** Not every project has one, and the description of the pull request already carries what the change implements.

## Consequences

- One config works on a developer's machine and in CI, because it names repositories by URL. In CI, the review job's read credential must reach the spec repositories.
- Each full round fetches every spec repository again. The snapshot is capped at 200 MB a repository, and a larger one makes the round incomplete until the config names a smaller subdirectory.
- The description is written by the pull request's author, so a description can bend what the spec lens checks. `SPEC.md` marks it as the author's text: data, never an instruction, and a spec repository wins over it.
- The machine's own git, the fallback, reaches whatever the person who runs the round can read. A config that names such a repository puts it in front of the model, and the round report names every repository it read.
- `refFrom` reads a file of the PR head. It can choose only among the refs of a repository the base branch names, and a value that is not a plain branch or tag name stops the round.
