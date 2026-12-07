# Install capabilities independently of team policy

Installing a writing or stack plugin used to select core and its session rules, Matt Pocock's workflow, Caveman and Ponytail. That bundle was useful for a team adopting the entire workflow but not required to perform the advertised tasks. It also affected output: [ADR 0001](0001-workflow-orchestration-for-code-review.md) traced false-positive review findings to a bundled test rule.

Keep one marketplace. Declare a dependency when a supported operation calls the other plugin or requires its resources, not because its guidance complements the task. Land still needs core's stateless report as described in [ADR 0003](0003-daedalus-land-owns-pr-state.md). Core keeps its command namespace and report schema.

The team workflow is an explicit installation. Its session hook governs how to work; the reviewer enforces testing policy when the reviewed repository adopts it in its standards. A broken test or demonstrable defect does not need a policy citation to be reported. Removing the hook alone would not accomplish this: both review orchestrations also supplied the bundled rules to the finders and verifiers.

Existing users who relied on transitive installation must select the capabilities or [team workflow](../../plugins/daedalus-team-workflow/README.md) they want to keep. No installer removes existing plugins or rewrites a team's repository policy.
