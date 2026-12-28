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
| `daedalus-impeccable` | `pbakaus/impeccable`, `plugin/`, plus root license/notices | `2160106898cabc7f9ba307d0dc02f1facd055cd2` (4.13.21) | Standalone plugin manifest and scope (no required engineering workflow); portable paths and agent fallback guidance; hooks match `apply_patch` and detect the host; launchers keep live Apply in chat or explicitly off |

## 2026-12-28 stable refresh

- **Team workflow 0.3.0** pins [Matt Pocock 1.3.2](https://github.com/mattpocock/skills/tree/d1478fcb140db0b93c0c8df17bcfd311844749d0), Caveman 5.1.0 and Ponytail 5.4.0 in the marketplace. The official Anthropic catalog still selected a 1.3.1 snapshot. See the [installation change](../plugins/daedalus-team-workflow/README.md). The VS Code helper uses websockets 17.4 and needs Python 3.11+. The optional Claude rename helper documents SDK 0.2.205.
- **Writing 0.4.0** takes Vietnamizer [0.16.7](https://github.com/finolabs/vietnamizer/tree/3393ffabf8d35879301b47f8860d8b975f64acf6) from the root skill, profiles and references, retaining the license, privacy guidance and Daedalus command names. The earlier 0.17.0 was an unreleased ancestor. Upstream removed its experimental AI lexicon. No profile migration is required.
- **Impeccable 0.3.0** takes 4.13.21 with the matching 0.1.56 engine manifest. Audit and critique pass metadata via files. Keep the host-aware hooks, portable paths and live Apply policy above. The newer 4.13.22 channel is beta.
- **Land 0.7.2** ports the invisible character filter from [claude-code-action v1.0.298](https://github.com/anthropics/claude-code-action/blob/bbf0250c9672175517039bce8e01e0ec1dfc7b23/src/github/utils/sanitizer.ts), preserving emoji selector U+FE0F. The CI examples use Claude Code 2.1.352 from the stable channel. Historical measurements in the Land README remain tied to 2.1.326.
- **Core 0.14.0** incorporates Matt’s repo-wide standards discovery while retaining independent defect finders and fresh verifiers. The SQL example in security-review follows [ECC v2.2.3](https://github.com/affaan-m/everything-claude-code/tree/c05b2d6614f62f6db0047669aa4eefb223d478f9/skills/security-review) so skill argument substitution cannot remove the placeholder.
- The [Karpathy guidelines](https://github.com/forrestchang/andrej-karpathy-skills/tree/2c606141936f1eeef17fa3043a72095b4765b9c2/skills/karpathy-guidelines) have no release. Team rules pair plan steps with checks and retain project-specific policy. This SHA and the ECC release are comparison baselines for this refresh. The original adaptation revisions are unknown. Keep local framework splits, the FastAPI Depends import, project-defined test policy and the TypeScript skill absent from that ECC tag. Post-release ECC edits to upload validation and E2E isolation await a stable release.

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
