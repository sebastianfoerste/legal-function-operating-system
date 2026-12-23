# Architecture decision records

One file per decision, numbered in order. Status is Proposed, Accepted, Superseded or
Rejected. A Proposed record names a choice the maintainer still has to make.

| ADR | Decision | Status |
| --- | --- | --- |
| [0001](0001-design-tokens.md) | One token set for generated pages, copied into the agent | Accepted |
| [0002](0002-mcp-2x-path.md) | Keep `mcp>=1.9,<2` for now; the path to 2.x | Accepted |
| [0003](0003-intake-facts-and-requester-status.md) | Required facts and requester status are derived views, not new state | Accepted |
| [0004](0004-docx-tracked-changes-engine.md) | Word tracked changes stay in the stdlib writer; Python-Redlines not adopted | Accepted |
| [0005](0005-presence-in-memory.md) | Presence is held in memory only and is never an audit event | Accepted |
| [0006](0006-intake-question-files.md) | Intake questions live in one file per policy, keyed by request type | Accepted |
| [0007](0007-mcp-local-stdio-only.md) | MCP server stays a local stdio process | Accepted |
| [0008](0008-pilot-local-hardening.md) | Pilot server local hardening, not authentication | Accepted |
| [0009](0009-message-drafts.md) | Message drafts: a local, inbound-only adapter for channel intake | Accepted |
| [0010](0010-triage-verbs.md) | Triage verbs: decline and duplicate are final states, a snooze is a recorded pause | Accepted |
| [0011](0011-requester-vocabulary.md) | Requester stages: the pilot's six ids are the vocabulary; the core shared space keeps its v1 words; no German labels | Accepted |
| [0012](0012-intake-guidance.md) | Intake guidance: a team's own texts, each with a review record bound to the text; nothing bundled | Accepted |
| [0013](0013-approval-bound-to-the-reviewed-state.md) | A final approval is bound to the reviewed state, and a comment's change of state ends it for good | Accepted |
| [0014](0014-reopen-review.md) | A reviewer reopens the review of an approved matter directly | Accepted |
| [0015](0015-ledger-closed-without-completion.md) | A second ledger format closes a request without completion | Accepted |
| [0016](0016-digests-and-share-approvals.md) | One canonical form for digests, and a share approval counts only for the request it was given for | Proposed |
