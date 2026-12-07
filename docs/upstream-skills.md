# Imported skill sources

These are vendored copies, not floating dependencies. Keep each skill's scripts,
references, examples, and license together. Local scope guidance takes precedence
over generic upstream examples. Whitespace is normalized in a few imported Markdown files; Windows launchers
retain CRLF on checkout through plugin-local Git attributes. All imported skills remain on demand; their full
text is not added to the team workflow's SessionStart hook.

| Destination | Source | Revision | Local changes |
| --- | --- | --- | --- |
| `daedalus-frontend:frontend-design` | `anthropics/skills`, `skills/frontend-design/` | `e4bb5d960d87126ff3b3a8af1a104b7db67560ba` | Design workflow ownership and project constraints |
| `daedalus-frontend:webapp-testing` | Same repository, `skills/webapp-testing/` | Same revision | Scope versus E2E suites, installed resource paths, readiness guidance; server helper drains logs without blocking and cleans up POSIX process groups |
| `daedalus-writing:internal-comms` | Same repository, `skills/internal-comms/` | Same revision | Project templates, context reuse, draft-only scope and resource paths |
| `daedalus-impeccable` | `pbakaus/impeccable`, `plugin/`, plus root license/notices | `89dd7ea1627fa5a68fc528212293fa9e46ee8972` (4.12.0) | Standalone plugin manifest and scope (no required engineering workflow); portable paths and agent fallback guidance; hooks match `apply_patch` and detect the host; launchers keep live Apply in chat or explicitly off |

## Scope of this import

This first batch adds frontend and writing foundations plus a separate opt-in
design plugin. Documents, skill/MCP tooling, creative assets, and Claude-specific
skills can be evaluated as separate plugins later.

`doc-coauthoring` is deferred: neither the pinned tree nor its introduction at
`00756142ab04c82a447693cf373c4e0c554d1005` contains a skill license, and the repo
has no root license covering it. The README says **many**, not all, skills are
Apache-2.0. Confirm an explicit license before redistributing that skill; do not
copy a sibling skill's license onto it.

## Updating

1. Compare the pinned revision with the intended upstream commit. Review skill
   triggers, scripts, network requests, hooks, resource paths, and licenses.
2. Copy the complete affected directories and preserve license/NOTICE files.
   Reapply the listed local changes, including the Impeccable live-Apply policy
   in both POSIX and Windows launchers. Keep its engine VERSION and checksum
   manifest together; engine downloads are not vendored binaries.
3. Update this record, plugin versions, README, and `THIRD_PARTY_NOTICES.md`.
4. Validate marketplace/plugin manifests, local resource links and launchers.
   Run `python -m unittest discover -s tests -p 'test_plugin_imports.py'` and
   `python -m unittest discover -s tests -p 'test_webapp_server.py'`.
   Exercise the pinned engine's detector on a temporary UI fixture. A manifest
   check alone does not establish that a design workflow produces good results.

The server helper's process-tree cleanup is tested on POSIX. Windows retains
upstream process termination behavior; it does not guarantee descendant cleanup.
