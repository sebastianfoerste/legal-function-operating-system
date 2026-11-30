# 0013. A final approval is bound to the reviewed state, and a comment's change of state ends it for good

- Status: Accepted
- Date: 2026-11-30
- Records owner decision 5 of 2026-11-25: once the state of a comment changed after an
  approval, that approval and any package prepared from it stay ended. Built on
  2026-11-30.
- No earlier record owned the binding of an approval to the reviewed state. The pilot
  runbook described it (`supervised-agent/docs/pilot/RUNBOOK.md`, section 5), and
  [ADR 0011](0011-requester-vocabulary.md) described what a requester is shown when an
  approval or a delivery has ended.

## Context

The supervised agent's pilot binds reviewer decisions to what was reviewed. A specialist
sign-off is bound to the matter version and its content hash, which covers the intake, the
playbook and the document. A final approval is bound to those two and also to the reviewed
state, and so is the manifest of a delivery package. The reviewed state is one hash,
`compute_review_hash` in `supervised-agent/src/pilot/service.py`. Until 2026-11-30 it
covered the content hash, the decision and final wording of every proposed change, and of
every comment its id, its state and its severity.

A final approval counts only while the reviewed state is the one it was given on, and a
package is offered only while the reviewed state is the one it was prepared on. A comment
written, resolved or reopened after the approval therefore ends it with no separate step,
and the comment commands write nothing to the decision record. A proposed change is
decided only in `review` and `revision_requested`. An approved matter gets there only
through a revision request or a new version, and each of them cancels the final approval
in the decision record.

Because the hash covered only the state of a comment, the opposite step brought an ended
approval back. A note that was open at the approval could be resolved and reopened. A
comment that was resolved at the approval could be reopened and resolved again. In both
orders the hash was the one of the approval again, `prepare_delivery` passed again, and a
package prepared earlier was offered again. But the thread had been reopened in between:
it could hold an answer, a resolution and evidence that were written after the approval.
The records described this as a way back, and tests pinned it.

## Decision

1. **The binding, recorded.** A specialist sign-off is bound to the version and its
   content hash. A final approval and a delivery manifest are bound to the version, its
   content hash and the reviewed state. One function computes the reviewed state for all
   of them.
2. **A comment's change of state ends an approval for good.** Of a comment that was
   reopened, the reviewed state also covers how often that happened (`reopen_count`). A
   comment has two states. Resolved after an approval, it gets back to open only by being
   reopened, which is counted. Reopened after an approval, it is counted at once. So once
   a comment was resolved or reopened after a final approval, no later step gives the
   reviewed state the approval was given on. The approval and a package prepared from it
   stay ended, and a new final approval and a new `prepare_delivery` are needed.
3. **A comment written after the approval** ends it as before, and cannot be taken back,
   as before.
4. **An answer ends nothing.** A response to a comment changes no comment's state and is
   not part of the reviewed state, as before.
5. **One way back stays.** An approval also stops counting while its author is not the
   assigned final approver. Assigning the earlier approver again brings it back, because
   that changes nothing in the review record.
6. **The count is left out while it is zero.** The entry of a comment that was never
   reopened is what it was, so the reviewed state of a matter in which no comment was ever
   reopened is the same hash as before, byte for byte.

## Consequences

- An `approved` matter with a comment that was resolved or reopened after the approval
  gets no package from that approval, whatever state the comment is put into afterwards.
  A `ready_for_delivery` matter in the same case no longer offers its package. The gate,
  `prepare_delivery`, `accept_delivery`, the package route, and the requester's status,
  matter view and matter list all go by the one hash, so they give the same answer. A
  reviewer requests a revision that names an open comment, the matter owner answers it and
  submits the revision, and a new final approval and a new package follow.
- A specialist sign-off is not bound to the reviewed state. A comment's change of state
  did not end it before and does not end it now.
- A store written before 2026-11-30: a final approval given on a matter in which a comment
  had been reopened is bound to a hash without the count. It no longer counts and has to
  be given again. A package prepared from it is no longer offered. A package whose
  delivery was accepted stays open, because for a closed matter the version and the
  content are asked, not the reviewed state. A matter in which no comment was ever
  reopened is not affected. A reviewer's view of such a closed matter lists the reviewer
  decisions as failed in the export gate as well, beside the state, which fails for every
  closed matter.
- The second scripted scenario reopens a comment before its final approval (step B34,
  resolved again at B36). A fresh run of it binds that approval and its package to a hash
  that counts the reopening, so those two hashes differ from the ones a run before
  2026-11-30 gave. In a fresh rehearsal the manifest and the two pages of that one package
  carry the new hash, and its checks and steps are the ones of the dated rehearsal. The
  dated rehearsal of 2026-10-06 keeps its files, and no committed file is regenerated
  with another content.
- The requester is shown "In review" for longer in these cases. The stages, their
  explanations and their next steps are unchanged; the note of 2026-11-30 on an approval
  that ended, in ADR 0011, says what the requester reads.
- Unchanged: the stored state, the state machine, the export gate's checks and their
  wording, the events, `legal-workflow-controls.v1` and every schema.
- Tests, in `supervised-agent/tests/test_pilot_package_standing.py`: both orders for an
  approved matter and for one that is ready for delivery, over the API, with the gate,
  the package route, the requester's view, `delivery` and matter list; the earlier
  approver assigned again; an answer; a comment that was reopened before the approval and
  again after it; the hash of the three scripts where no comment was reopened; the
  earlier recipe against the manifests of the dated rehearsal; and an approval, a package
  and an accepted package of a store written before the change.
  `tests/test_research_docs.py` pins this record, its row in the index and the note in
  ADR 0011.

## Alternatives rejected

- **Mark the approval as invalidated when a comment is resolved or reopened.** The comment
  commands would then write to the decision record, and a comment written after the
  approval would still end the approval through the hash, so two mechanisms would do one
  job.
- **Count the reopenings of every comment, zero included.** Every reviewed state would
  change, and every final approval and package of every existing store would end.
- **Cover the whole thread: the answers, the resolution and its evidence.** An answer to a
  comment would then end an approval. The owner's decision keeps that out: an answer
  still ends nothing.
- **Leave the way back.** A package would be offered again on a thread that was reopened
  after the approval and may have gained an answer and a new resolution since.
