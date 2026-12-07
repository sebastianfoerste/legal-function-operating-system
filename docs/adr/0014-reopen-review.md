# 0014. A reviewer reopens the review of an approved matter directly

- Status: Accepted
- Date: 2026-12-07
- Records the owner's decision of 2026-12-01: one new command, `reopen_review`, from
  `approved` and from `ready_for_delivery` to `review`. Built on 2026-12-07.
- Follows [ADR 0013](0013-approval-bound-to-the-reviewed-state.md), which ends a final
  approval for good once the state of a comment changed after it.

## Context

Since 2026-11-30 a comment written, resolved or reopened after a final approval ends that
approval for good, and a package prepared from it (ADR 0013). `approve` is open from
`review` alone. Without a new version, the only way back to `review` was a revision
request: `request_revision` has to name an open comment and moves the matter to
`revision_requested`, the matter owner answers the comment and runs `submit_revision`, and
a reviewer runs `resume_review`.

Where nothing has to be revised, that is four commands before the approval can be given
again, and a comment has to be open for them. A note that was open at the approval and
was resolved afterwards is the plain case. The approval ended and no comment is open, so a
reviewer had to reopen the note or write a new comment only to have something a revision
request could name. The runbook recorded this as the way to go.

## Decision

1. **One command.** `reopen_review` moves a matter from `approved` and from
   `ready_for_delivery` to `review`. No state is added.
2. **Who.** The roles that may request a revision: the matter owner, a specialist
   reviewer and the final approver, each on a matter they are assigned to.
3. **A reason.** At least 20 visible characters, asked as a new piece of evidence,
   `reopening_reason_recorded`. It is counted as the reasons of the triage verbs and of a
   withdrawal are: a run of whitespace counts as one character, and invisible characters
   are not counted. The reason is kept as typed, with runs of whitespace collapsed to one
   space. A value that is not text counts as no reason. A reason that is too short is
   answered 409 `transition_blocked` with the count.
4. **Whether or not the approval still counts.** The command asks nothing about the
   approval or the package. A reviewer may have another reason to look again before
   delivery.
5. **The approval, the sign-offs and the package.** The command does to them what
   `request_revision` does. Every final approval of the matter is cancelled in the
   decision record, with "review reopened by" and the actor as the reason. So every way
   back to a state in which `approve` is open still cancels the approvals before it. The
   assessment of the version gets a review decision in the same step and is no longer
   approved or exportable. It reads `needs_review`, where a revision request writes
   `revision_requested`, because no revision was requested. A specialist sign-off is left
   as it is: it is bound to the version and its content, which do not change. A package
   that was prepared stays stored with its files and is no longer offered.
6. **One event.** `review_reopened`, with the actor, the role and the reason as its note,
   and in its payload the version, the state the matter left and the number of approvals
   cancelled. Nothing else changes: no version, no comment and no assignment, and no row
   is added to the decision record.
7. **From `review` the existing commands apply.** A comment is written or resolved, a
   change is decided again, a specialist signs off, a revision is requested or the final
   approval is given. After the approval `prepare_delivery` writes the new package into a
   folder of its own (`delivery-2` for the second package of a version).
8. **Not open elsewhere.** The command is refused in every other state. A closed matter
   accepts no command, so a delivery that was accepted is not reopened.
9. **What is shown.** The requester reads "In review" with the explanation of that stage,
   and does not read the reason. The room offers the command where it offers
   `request_revision`, with a form for the reason. Where the review was reopened after a
   package was prepared, the room and the package route say "The package prepared earlier
   is no longer approved: the review was reopened after it was prepared." That sentence
   is said where the reopening is what took the matter out of the delivery of its latest
   package. Where a revision request or a new version did, the sentence on a matter that
   changed stays.
10. **The parent ledger and the shared contract.** No event type and no value is added to
    a v1 format. The parent's service-event ledger has no event for a revision request or
    a resumed review: its lifecycle has no way back from an approval, so such a cycle is
    folded into the working state and the approval is reported once, at the latest final
    approval. The reopening is carried in the same way, by no event, and its effort
    travels with the next reported event. In `legal-workflow-controls.v1` a revision
    request and a resumed review are audit events with the pilot's event type, which the
    schema takes as any text, and the reopening is one more. The review state follows the
    pilot state: `pending_review` after the reopening and `approved` after the new
    approval.

## Consequences

- Where nothing has to be revised, one command leads to a new approval: a reviewer runs
  `reopen_review`, the final approver approves, and the matter owner prepares the new
  package. No comment has to be reopened or written for it.
- `request_revision` is unchanged. It stays the way where the matter owner has to answer
  a comment before the review goes on.
- Until the new approval is given, the parent outcome view still shows the request as
  approved, from the approval that was cancelled, as it does after a revision request on
  an approved matter. The parent's own `reopened` follows a completed request only and is
  not used, so the parent's reopen count stays zero.
- The pilot's measures count the effort after a reopening as review effort and count no
  revision.
- No scenario script uses the command. The three scripts and the dated rehearsal of
  2026-10-06 are unchanged, and a fresh rehearsal passes the same checks with the same
  steps.
- Corrected in place in other records, because the command made them untrue.
  [ADR 0010](0010-triage-verbs.md) said under Consequences: "The blocked-matter test now
  tries 19 commands as each actor". It now says that the test tried 19 then and tries 20
  since 2026-12-07. In [ADR 0011](0011-requester-vocabulary.md), the note of 2026-11-23
  said under "Why `in_review`": "The state machine has two transitions from
  `ready_for_delivery`." and "The other is `request_revision`, for the matter owner, a
  specialist reviewer or the final approver, and it leads to `revision_requested`, which
  is `in_review` already." The same note said under "The status follows the delivery, not
  a stored flag" that after a change to a comment "a package is offered only after a
  revision request or a new version, a review and a new approval". Both places now name
  the reopened review as well. The note of 2026-12-07 in ADR 0013 names the sentences of
  that record and of the runbook that were corrected.
- Tests: `supervised-agent/tests/test_pilot_reopen_review.py` holds the command over the
  API from both states for each role, the reason, the approval, the sign-offs and the
  package, a new approval and a new package, every other state, the transition table, the
  parent outcome view and the contract. The form is in
  `supervised-agent/tests/test_review_room_browser.py`, and
  `tests/test_research_docs.py` pins this record and its row in the index.

## Alternatives rejected

- **Open `approve` from `approved` and `ready_for_delivery`.** A new approval would then
  be given beside one that still stands in the decision record. The rule that every way
  back to a state in which `approve` is open cancels the earlier approval would no longer
  hold, and the service relies on it to tell which approval is the latest.
- **A revision request that names no comment.** The matter would still pass through
  `revision_requested` and wait for the matter owner to submit a revision in which
  nothing was revised.
- **Report the reopening to the parent ledger as `reopened`.** The parent allows that
  event only after `completed` and counts it as a completed request that was reopened. A
  pilot matter whose review is reopened was not completed.
- **Write `revision_requested` on the assessment**, as a revision request does. The
  assessment would say that a revision was requested when none was.
