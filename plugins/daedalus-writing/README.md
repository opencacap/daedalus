# Writing

Install `daedalus-writing@daedalus` by itself using the [marketplace guide](../../README.md#install). Choose the skill by the language and audience of the deliverable. Existing client glossaries, templates and project instructions still apply.

| Task | Skill |
| --- | --- |
| Review an English proposal without changing the draft | `/daedalus-writing:clarity review proposal.md` |
| Draft or revise Vietnamese prose | `vietnamizer` |
| Edit a Japanese technical proposal | `natural-japanese` |
| Write the Japanese email that accompanies the proposal | `slop-nuki` |
| Draft a team update or internal report | `internal-comms` |

In Codex, select the named skill and supply the text or file. Drafting a message does not send it. There are no session hooks or engineering plugin dependencies.

Vietnamizer and Slop-nuki use Markdown alone. Clarity's lint mode uses Python 3. Japanese document lint uses `uv`, SudachiPy and its dictionary; the skill also includes a manual checklist when `uv` is unavailable.
