# 0011. Requester stages: the pilot's six ids are the vocabulary; the core shared space keeps its v1 words; no German labels

- Status: Accepted
- Date: 2026-11-19
- Amendment proposed: 2026-12-22: fields are added to `legal-function-os.shared-space.v1`,
  and an approval releases an entry only for the request it was given for; see Decision 2.
  It is part of [ADR 0016](0016-digests-and-share-approvals.md), which is Proposed. The
  code already follows it.
- Answers the ADR-needed item in `docs/research/adaptation-plan.md` on a requester-stage
  vocabulary shared between the pilot and the core `shared_space.py`, including German
  labels (F3, from H2). It settles what
  [ADR 0003](0003-intake-facts-and-requester-status.md) left open under Consequences.

## Context

Two outputs tell a business requester where a request stands.

- **The pilot's requester view**, `supervised-agent/src/pilot/requester_status.py`
  (ADR 0003, extended by [ADR 0010](0010-triage-verbs.md)). It maps the eleven pilot
  states to six stages, in this order: `draft` (Not yet submitted), `received` (Received
  by legal), `in_review` (In review), `approved` (Approved), `ready` (Ready for you) and
  `closed` (Closed). Its labels, explanations and next steps are in English. Since ADR
  0010 the final states `declined` and `duplicate` map to `closed`, with their own label
  and the reason a person in legal typed, and a running snooze keeps a matter at
  `received`.
- **The core shared space**, `src/legal_function_os/shared_space.py`, writes
  `legal-function-os.shared-space.v1` JSON with `--shared-space-output`. An entry is
  shared only when a person documents an approval for that request: a name and a note of
  at least 20 characters. A shared entry has a `status` of `in_review` or `blocked`, the
  owner queue, the response SLA in hours, the request's own `deadline` as
  `next_update_due`, and one of two German sentences as `requester_action`: "Bitte offene
  Informationen nachreichen." when the request awaits business input, otherwise "Keine
  Aktion erforderlich.".

ADR 0003 expected the core shared space to reuse the stage list, and the plan listed
aligning the two, German labels included. Read side by side, they do not line up:

- **The core cannot derive five of the six stages.** A `legal-request.v1` request
  carries no workflow state: nothing in it says whether the request was submitted,
  approved, made ready or closed. The core knows only whether an entry is shared and
  whether it is `blocked`, so `in_review` is the one stage it can name.
- **The two have different gates and withhold different things, on purpose.** The
  pilot's requester view is what the requester role sees of a matter. It never carries
  the queue, the risk, the approval tier, playbook positions, internal comments or the
  service levels, because pilot service levels are internal (F3). The core shows nothing
  until a person documents an approval for the request, and then shows the queue and the
  response SLA, which that person approved sharing.
- **`blocked` means different things.** The core sets it when a request's urgency is
  `blocker` (priority `P1_blocker`) or its response SLA was missed. In
  `legal-workflow-controls.v1` the pilot reports `blocked` for a matter that a charter
  exclusion or a blocked source holds, until the matter is declined, closed as a duplicate
  or withdrawn; it is then reported `rejected`
  ([ADR 0010](0010-triage-verbs.md), Decision 9). `complete_triage` refuses a held
  matter, so a matter held when it reaches triage stays there while it is held, or is
  closed in one of these three ways. A matter that an amendment after triage brings under
  a charter exclusion moves to `revised`, cannot be exported, and stays `blocked` in the
  contract until a new version removes the exclusion or the matter is withdrawn. Since
  2026-11-20 a withdrawn matter is reported `rejected`
  ([ADR 0010](0010-triage-verbs.md), amended that day).
- **Nothing in the repository reads the shared space** except its tests. No page renders
  it, no schema in `contracts/` describes it, no MCP tool returns it and `make demo` does
  not write it. It is JSON a team can use.
- **German wording needs a reviewer and a choice.** German requester wording would be new
  text that no German-speaking reviewer has read, and the form of address (Sie or du)
  belongs to the organisation. The two existing sentences avoid it: one is an infinitive
  request, the other has no verb.

## Decision

1. **The vocabulary.** The pilot's six stage ids, in this order, are the repository's
   requester-stage vocabulary: `draft`, `received`, `in_review`, `approved`, `ready`,
   `closed`. They live in `REQUESTER_STAGES` in
   `supervised-agent/src/pilot/requester_status.py`. Additive only: a new stage needs a
   new ADR, and no id is renamed, removed or moved. Every pilot state
   maps to one of the six; `declined` and `duplicate` map to `closed`. The English labels
   stay the pilot's wording, as ADR 0003 and ADR 0010 set them.
2. **The core keeps its v1 words.** `legal-function-os.shared-space.v1` is unchanged: no
   field is added, renamed or removed, and no value changes. Its `in_review` is the same
   stage as the pilot's `in_review`. Its `blocked` stays a core flag; it is not a
   requester stage and is not added to the vocabulary. Amendment proposed on 2026-12-22 by
   ADR 0016: five fields are added, `approval_binding` and `approval_note` on an entry,
   `approval_stale` and `approval_unverifiable` in the summary, and
   `approval_binding_rule`. An entry whose approval does not record the current share
   digest of the request is withheld, as one without an approval is. No field is renamed
   or removed, and no value of the older fields is reworded.
3. **The two German sentences are v1 values.** "Bitte offene Informationen nachreichen."
   and "Keine Aktion erforderlich." stay exactly as they are, because a v1 consumer may
   match them. No German stage label is added, in the pilot or in the core.
4. **German comes back only through a new ADR.** That record names a German-speaking
   reviewer, chooses the form of address, holds the wording as replaceable data (as
   [ADR 0006](0006-intake-question-files.md) does for intake questions, so a team can
   supply its own), and marks the German text with `lang="de"` wherever it is shown.
5. **A pin test.** `tests/test_requester_vocabulary.py`, in the core's test suite, reads
   `requester_status.py` by path, without the agent's dependencies, and checks:
   - the six ids and their order;
   - the stage of each state in the pilot's `State` literal: `intake` is `draft`,
     `triage` and `assignment` are `received`, `review`, `revision_requested` and
     `revised` are `in_review`, `approved` is `approved`, `ready_for_delivery` is
     `ready`, and `closed`, `declined` and `duplicate` are `closed`, so each of the six
     is reached;
   - that the core's `in_review` is one of them and its `blocked` is not;
   - both German sentences, exactly.

   A change to any of these fails the test, so it has to be deliberate.

## Consequences

- No code changes. The pilot's requester view, `legal-function-os.shared-space.v1` and
  `legal-workflow-controls.v1` are unchanged, and `make demo` writes the same examples.
- Three existing behaviours are recorded here, not changed:
  - The pilot shows a matter held in triage, `blocked` in `legal-workflow-controls.v1`,
    to its requester as "Received by legal", with "Legal has the request and is
    assigning a reviewer.". Scenario 3's `PM-BLOCKED-003` shows this. A matter held
    after triage shows its ordinary stage, such as "In review", while the contract says
    `blocked`.
  - The core shares the owner queue and the response SLA in hours with requesters, behind
    the documented approval. The pilot's requester view carries neither.
  - The core reports `blocked` for a request whose urgency is `blocker` or whose response
    SLA was missed, and in the same entry tells the requester "Keine Aktion
    erforderlich.". The word follows urgency and the service level, not something the
    requester can clear.
- A requester surface in the core that wanted the other stages would need a request state
  the core does not have today. Until then, `in_review` and `blocked` are all it can say.
- Owner questions, none blocking:
  - A German requester surface needs a named German-speaking reviewer and a chosen form
    of address.
  - Whether a future `shared-space.v2` should stop sending `owner_queue` and
    `sla_response_hours` to requesters, and what its `blocked` should mean.

Confirmed: 2026-11-20, the owner confirmed that no German requester labels are added
(Decision 3 and 4). Nothing in the code changed, and both owner questions above stay open.

Note (2026-11-23): one state now shows another of the six stages in one case. A matter can
stay `ready_for_delivery` after its delivery ended. A comment written, resolved or
reopened after the package was prepared does that, in other words any change to the state
of a comment, and so does another final approver assigned in place of the one who
approved. No package can then be opened or accepted, yet the requester's
view still said "Ready for you", "The approved package is ready. Read it, then accept
delivery." and "Accept delivery.". Such a matter is now shown as `in_review` (In review),
with the explanation "The package prepared earlier is no longer approved, because the
matter changed after it was prepared. Legal has to review the matter again before a
package is ready for you." and the next step "No action needed from you.". An open
question to the requester still replaces that next step, as it does in every stage but
`closed`. A `ready_for_delivery` matter whose delivery stands is `ready`, as before, and
every other state shows the stage Decision 5 lists, except `approved` in the one case the
note of 2026-11-24 below adds.

- **Why `in_review`.** The state machine has three transitions from `ready_for_delivery`
  (corrected on 2026-12-07; ADR 0014 says what stood here).
  `accept_delivery` is the requester's, and its evidence `delivery_manifest_current`
  fails. The other two are `request_revision` and, since 2026-12-07, `reopen_review`, for
  the matter owner, a specialist reviewer or the final approver. They lead to
  `revision_requested` and to `review`, which are `in_review` already.
  `approve` and `prepare_delivery` are not open from `ready_for_delivery`. As in every
  open state, the requester or the matter owner can withdraw the matter or amend it, and
  a substantive amendment makes a new version that is reviewed again. A package can be
  offered again only after legal acts, so the matter is with legal, which is what "In
  review" tells a requester. `approved` would say that the review is approved and a
  package is being prepared, and neither is true.
- **Why no stage was added.** The six stages can say it, so Decision 1 stands: no stage
  is added, renamed or moved, and no pilot state is added either. A seventh stage would
  name a difference the requester cannot act on.
- **The status follows the delivery, not a stored flag.** The service decides in one
  place whether a delivery stands (`PilotService._standing_package`). The package route,
  the package line in the room, the "Accept delivery" button and now this status all use
  that answer; `requester_status` receives it as `delivery_stands` and does not work it
  out again. If the earlier approver is assigned again, the delivery that ended with the
  other approver stands again and the stage is `ready` again. A change to a comment has
  no way back (corrected on 2026-11-30; the note of that day on an approval that ended
  says what stood here). A comment written, resolved or reopened after the package was
  prepared cannot be taken back, so after one a package is offered only after a revision
  request, a reopened review or a new version, a review and a new approval (corrected on
  2026-12-07; ADR 0014 says what stood here).
- **The matter list says the same.** The list in the room showed every reader the pilot
  state, so a requester read `ready for delivery` in the list beside "Status: In review".
  For a requester, each entry of `GET /pilot/api/matters` now also carries
  `requester_status_label`, the label of the status in their view of that matter, and the
  room shows it in the entry's pill. One function in the service
  (`PilotService._requester_status`) puts the facts together for the view and for the
  list, so the two cannot differ. This holds in every state: a withdrawn matter reads
  "Closed: withdrawn without delivery" in the requester's list, where it read `closed`.
  The key `state` stays in the entry, every other role's list is unchanged, and their page
  shows the pilot state as before. Apart from that pill, the requester's page showed the
  pilot state nowhere, and still shows it nowhere.
- **The view lists only the package that stands.** The requester's view listed every
  stored delivery manifest as `delivery`, the package of an ended delivery included, with
  its file names and an eligibility that read eligible. It now lists only the manifest of
  the package that may be opened now, which is the one `PilotService._standing_package`
  returns, and nothing otherwise. A reviewer's view keeps every stored manifest under
  `manifests`.
- **Unchanged.** The stored state, the state machine, the export gate and
  `legal-workflow-controls.v1`. No manifest is deleted or rewritten.
- **Tests.** `tests/test_requester_vocabulary.py` pins the stage of each state as before,
  and now also that `ready_for_delivery` shows `in_review` once its delivery has ended,
  that every other state stays as it is and that the six stages are kept. The agent's
  suite pins the wording (`supervised-agent/tests/test_pilot_intake_ux.py`), the matter
  view after a late comment, a replaced approver, a reopened question and a note that is
  resolved and then reopened, the requester's matter list beside their view at every step
  of the three scenarios, and the `delivery` list after each way a delivery ends
  (`supervised-agent/tests/test_pilot_package_standing.py`), and the page in a browser,
  the pill in the matter list included
  (`supervised-agent/tests/test_review_room_browser.py`).

Note (2026-11-24): a second state now shows another of the six stages in one case. A
matter can be `approved` while `prepare_delivery` would be refused, so that no package can
be prepared from the approval as the matter stands. The requester's view still said
"Approved" and "The review is approved. The package for the customer is being prepared.".
Such a matter is now shown as `in_review` (In review), with the explanation "The review
was approved, but a package for the customer cannot be prepared from that approval as the
matter stands now. Legal has to work on the matter again before a package is ready for
you." and the next step "No action needed from you.". An open question to the requester
still replaces that next step. An `approved` matter from whose approval a package can be
prepared is `approved`, as before. `ready_for_delivery` and `approved` are the two states
with such a case, and every other state shows the stage Decision 5 lists.

- **Four ways it happens.** A comment was written, resolved or reopened after the
  approval, in other words any change to the state of a comment. Another final approver
  was assigned in place of the one who approved. A pilot scope hold applied when the
  matter was approved: an amendment after triage can bring a matter under a charter
  exclusion, and until 2026-11-30 `approve` did not ask `pilot_scope_met` (corrected on
  2026-11-30; the note of that day on the limit that is closed says what stood here). A
  listed matter document is unchecked: the pilot gives the assessment no folder to check
  it in, so the approval does not allow export. In the first two the approval no longer
  counts. In the last two it never allowed a package, and nothing changed after it.
- **Why the explanation names no cause.** "The approval no longer counts because the
  matter changed after it was given" would be true in the first two ways and false in the
  last two. The sentence that is shown is true in every case in which `prepare_delivery`
  is refused. It also keeps what is internal to legal out of the requester's view: no
  reviewer, no check name, no hold reason and no comment text is shown.
- **Why `in_review`, and why the next step stands.** In each of the four ways a package
  can be prepared only after someone in legal acts, and people in legal can run every
  command that leads to one, so the matter does not wait for its requester.
  - In place of another approver, the matter owner can assign the earlier approver again.
    The stage is then `approved` again.
  - A comment written, resolved or reopened after the approval cannot be taken back
    (corrected on 2026-11-30; the note of that day on an approval that ended says what
    stood here), and a new approver cannot approve from `approved`, because `approve` is
    not open from that state. A reviewer then requests a revision that names an open
    comment, the matter owner answers it and submits the revision, a reviewer resumes the
    review, the final approver approves and the matter owner prepares the package.
  - Under a scope hold, or with an unchecked listed document, a review changes nothing,
    and since 2026-11-30 the new approval is refused (corrected on 2026-11-30; the note of
    that day on the limit that is closed says what stood here). `amend_matter` has to make
    a version without the excluded input or
    without the listed document, and the matter owner may run it as well as the
    requester. `resume_review`, `approve` and `prepare_delivery` follow. The only other
    way out is to withdraw the matter.
  - A question to the requester that is reopened after the approval is one such comment.
    The requester is then asked to answer it, as in every stage but `closed`, and its
    author can resolve it again on the answer it already has.
- **The status follows the evidence, not a stored flag.** The service asks the evidence
  that `prepare_delivery` itself needs, `export_gate_passes`, as the state machine lists
  it. It asks once, in `PilotService._requester_status`, the function the requester's view
  and matter list share. `requester_status` receives the answer as
  `package_can_be_prepared` and does not work it out again. It reads that answer only for
  `approved`, as it reads `delivery_stands` only for `ready_for_delivery`. As soon as a
  package can be prepared again, the stage is `approved` again.
- **A known limit, recorded here and closed on 2026-11-30.** Until that day a matter could
  be approved while a pilot scope hold applied or a listed matter document was unchecked,
  and could then get no package until it was amended or withdrawn (corrected on
  2026-11-30; the note of that day on the limit that is closed says what stood here).
  Whether `approve` should refuse such a matter was a change to the state machine that the
  owner decided separately, on 2026-11-25. This note changes only what the requester is
  told.
- **Unchanged.** The stored state, the state machine, the export gate,
  `legal-workflow-controls.v1` and every schema. A reviewer's view and matter list are
  unchanged, and their list shows the pilot state, `approved`.
- **Tests.** `tests/test_requester_vocabulary.py` now also pins that `approved` shows
  `in_review` when no package can be prepared from the approval and that every other
  state ignores that answer. The agent's suite pins the wording and the two answers side
  by side (`supervised-agent/tests/test_pilot_intake_ux.py`), and the requester's view and
  matter list in each of the four ways, the ways back to "Approved" and a reviewer's view
  and list (`supervised-agent/tests/test_pilot_package_standing.py`).

Note (2026-11-30): what a requester's matter list shows for a matter that cannot be read.
The owner decided it on 2026-11-25. It replaces the rule recorded on 2026-11-24, that such
a matter stops its requester's whole list. The status of a matter is built from its stored
rows: the current version, the comments, the manifests and, where the export gate is
asked, the proposed changes and the records of the actors who decided. If the application
cannot read one of them, or the row of the current version is missing, no status can be
built for the matter. Its own view then answers with an error that names the matter and
repeats nothing of the stored text.

- **What the list shows.** The list answers and keeps the matter. The entry of that matter
  has no `requester_status_label`. It carries `requester_status_error` instead, the
  message the matter's own view answers with. The review room shows "Cannot be read" in
  the pill of that entry, and the error of the view when the entry is opened. Every other
  entry keeps its label, and every other matter opens as before.
- **"Cannot be read" is not a stage.** The six stages stand and none is added. The words
  say something about the store and nothing about the request: where the matter is with
  legal cannot be told from rows that cannot be read, so no stage is shown for it. The
  pill never shows the pilot state in its place.
- **Why the list keeps the other matters.** The fault is one matter's. While the list
  stopped, the room showed the requester no entry, so they could open none of their
  matters from the page, the readable ones included, although each of those answered on
  its own route. Keeping the list does not hide the fault: the matter is listed, no label
  is made up for it, and the error is in its entry.
- **What still stops the list.** A fault that is not one matter's: an unknown actor, the
  record of the actor who asks when it cannot be read, and every other kind of error. The
  room then shows "The matter list could not be loaded." with the server's message.
- **Unchanged.** `state` stays in every entry, a reviewer's list is unchanged byte for
  byte, and listing writes nothing. No stage, no state and no contract value is added. A
  healthy store gives the list it gave before.
- **Tests.** `supervised-agent/tests/test_pilot_package_standing.py` damages a version
  body, removes the version row, and damages a comment, a proposed change and the record
  of an actor who decided, and compares the entry with the answer of the matter's view.
  `supervised-agent/tests/test_pilot_stored_rows.py` holds the list and the view together
  for every table of the store. `supervised-agent/tests/test_review_room_browser.py` reads
  the pill and opens both matters in Chromium.

Note (2026-11-30): an approval that ended because a comment changed stays ended. The owner
decided it on 2026-11-25, and [ADR 0013](0013-approval-bound-to-the-reviewed-state.md)
records the rule and how it is built. The notes of 2026-11-23 and 2026-11-24 described a
way back: a comment put back into the state it had when the approval was given brought
the approval and the delivery back, and the requester read "Approved" or "Ready for you"
again. The earlier package was then offered again although the thread had been reopened
and could hold an answer and a resolution written after the approval.

- **What the requester is shown now.** Once a comment was resolved or reopened after the
  final approval, an `approved` matter and a `ready_for_delivery` matter are shown as
  `in_review`, whatever state the comment is put into afterwards. The explanations and
  the next steps are the ones of the two earlier notes. The stage is `approved` again
  after a new final approval, and `ready` again after a new `prepare_delivery`.
- **The one way back that stays.** The earlier approver assigned again, where the approval
  stopped counting because another final approver was assigned. That changes nothing in
  the review record.
- **A reopened question.** A question to the requester that is reopened after the
  approval is asked of them again. When its author resolves it again, the requester has
  nothing to answer and reads "No action needed from you.", and the stage stays
  `in_review` until the new approval.
- **Corrected in place.** In the note of 2026-11-23, under "The status follows the
  delivery, not a stored flag", four sentences said: "If legal restores the reviewed
  state the approval was given on, the delivery stands again and the stage is `ready`
  again. A comment has two ways back, and each puts it into the state it had when the
  package was prepared: a comment that was reopened is resolved again, or a comment that
  was resolved is reopened. The approver has one: the earlier approver is assigned
  again. A new comment cannot be taken back, so after one a package is offered only
  after a revision request or a new version, a review and a new approval." In the note
  of 2026-11-24, under "Why `in_review`, and why the next step stands", the first item
  began: "A comment that was resolved or reopened after the approval can be put back
  into the state it had at the approval: a reviewer reopens it, or it is resolved
  again." The second item began: "A comment written after the approval cannot be taken
  back". Both notes now say that a comment written, resolved or reopened cannot be taken
  back, and keep the earlier approver as the way back.
- **Unchanged.** The six stages, the two explanations, the stored state, the state
  machine, `legal-workflow-controls.v1` and every schema. An answer to a comment still
  ends nothing.
- **Tests.** `supervised-agent/tests/test_pilot_package_standing.py` holds the requester's
  status, view and matter list in both orders, for an approved matter and for one that is
  ready for delivery, and the reopened question in both states.

Note (2026-11-30): the limit that the note of 2026-11-24 recorded is closed, in both of
its cases. The owner decided it on 2026-11-25, and the note of 2026-11-30 in
[ADR 0010](0010-triage-verbs.md) records the rule. `approve` now asks `pilot_scope_met`
and `listed_documents_checked`. A matter under a pilot scope hold, and a matter with a
listed matter document that was not checked, is no longer approved, so it no longer
becomes an `approved` matter that can get no package.

- **Which part is closed.** Both cases of the limit: the scope hold and the unchecked
  listed document. For the second it had to be known before the approval is given, and it
  is: the assessment of the version holds a record of each listed document from the
  moment the version is built.
- **What the requester is shown.** Such a matter stays in `review` and is shown as
  `in_review` with the ordinary explanation of that stage, "Reviewers are working on the
  customer's draft.", until an amendment removes the excluded input or the listed document
  and the matter is approved, or until it is withdrawn.
- **Two of the four ways are left to an older store.** A store written before 2026-11-30
  can hold a matter that was approved in one of the two cases. Nothing in it is rewritten.
  The matter is shown as the note of 2026-11-24 says, `in_review` with that note's
  explanation, `prepare_delivery` stays refused, and a revision request, an amendment or
  a withdrawal moves it on. The other two ways, a change to a comment after the approval
  and another final approver, happen as before.
- **Corrected in place.** In the note of 2026-11-24, under "Four ways it happens", the
  sentence on the scope hold ended: "and `approve` does not ask `pilot_scope_met`." Under
  "Why `in_review`, and why the next step stands", the third item began: "Under a scope
  hold, or with an unchecked listed document, a review and a new approval change
  nothing." The item on the limit was headed "A known limit, recorded and not closed."
  and said: "A matter can be approved while a pilot scope hold applies or a listed matter
  document is unchecked, and can then get no package until it is amended or withdrawn.
  Whether `approve` should refuse such a matter is a change to the state machine that the
  owner decides separately."
- **Unchanged.** The six stages, the two explanations, `requester_status`, the stored
  state of every matter, the export gate, `legal-workflow-controls.v1` and every schema.
- **Tests.** `supervised-agent/tests/test_pilot_approval_scope.py` holds what the
  requester reads while the approval is refused, and
  `supervised-agent/tests/test_pilot_package_standing.py` holds the requester's status,
  view and matter list for the matter of an older store.

Note (2026-11-30): where a delivery ended and nothing has to have changed in the matter,
nobody is told that it changed. The note of 2026-11-23 gave a `ready_for_delivery` matter
whose delivery ended one explanation, which says that the matter changed after the package
was prepared. That is true of the causes that note names. Two changes built on 2026-11-30
added two causes of which it need not be true, and a review on the same day found that
the requester, the room and the package route were told of a change all the same.

- **A package of a store written before 2026-11-30.** The reviewed state now counts how
  often a comment was reopened ([ADR 0013](0013-approval-bound-to-the-reviewed-state.md)).
  Such a store can hold a package for a matter in which a comment had been reopened before
  the package was prepared. The package is bound to a hash without the count, so it is no
  longer offered and its approval has to be given again, although nothing in the matter
  has to have changed.
- **A comment the store lost.** The export gate holds a matter whose records name a
  comment that the store does not hold for it. Under the key the store had until
  2026-11-30 the comment can have been lost before the package was prepared, and the
  reviewed state is then the one the package was prepared on.
- **What the requester is shown.** In both cases the stage is `in_review` (In review) and
  the next step is "No action needed from you.", as the note of 2026-11-23 says. The
  explanation names no cause: "The package prepared earlier is no longer approved as the
  matter stands now. Legal has to work on the matter again before a package is ready for
  you." The room and the package route give its first sentence as the reason.
- **How the service tells.** `PilotService._why_the_delivery_ended` gives the reason in
  one place, and `requester_status` receives the answer as `changed_after_package` and
  does not work it out again. For a package of an older store it asks two things: the
  recipe in use until 2026-11-30 gives the stored hash for the matter as it is, and no
  comment was reopened after the package was prepared. Where one was, the requester is
  told that the matter changed. For a lost comment it asks that the reviewed state is the
  one the package was prepared on.
- **Every other ended delivery reads as before**, with the explanation of the note of
  2026-11-23, among them a comment written, resolved or reopened after the package was
  prepared and another final approver.
- **The approved matter.** An `approved` matter of such a store reads the explanation of
  the note of 2026-11-24, which names no cause, as before.
- **Unchanged.** Which approval counts and which package is offered, the six stages, the
  stored state, the state machine, `legal-workflow-controls.v1` and every schema. Beside
  the explanations of the stages there are now three: the two of the earlier notes and
  this one.
- **Tests.** `supervised-agent/tests/test_pilot_package_standing.py` holds the package of
  an older store, with and without a later reopening, and
  `supervised-agent/tests/test_pilot_comment_keys.py` holds the matter that lost a
  comment. `tests/test_requester_vocabulary.py` holds the explanation.

## Alternatives rejected

- **Full alignment:** one stage module shared by the pilot and the core, with German
  labels. The core would carry five stage words it cannot derive, and the German labels
  would be unreviewed wording in a form of address nobody chose.
- **Additive English fields in `shared-space.v1`**, such as a `stage` and a `label`
  beside `status`. Additive changes are allowed, but the core could only ever fill
  `in_review`, so the fields would promise a vocabulary the core cannot follow, in an
  output nothing reads.
- **Replacing the German sentences**, with English or with the pilot's wording. A
  consumer that matches the v1 values would break; that is not an additive change.
- **Leaving the item parked.** The plan's "align both" would stay open with nothing that
  could close it, and nothing would stop the two vocabularies drifting apart.
