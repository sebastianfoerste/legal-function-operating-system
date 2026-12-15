# 0010. Triage verbs: decline and duplicate are final states, a snooze is a recorded pause

- Status: Accepted
- Date: 2026-11-19
- Amended: 2026-11-20: a withdrawn matter is reported `rejected` in the shared contract,
  not `approved` (owner choice of 2026-11-20); see Decision 9 and Consequences.
- Answers the ADR-needed item in `docs/research/adaptation-plan.md` on new pilot states
  for decline, duplicate and snooze, and their mapping in the shared contract (F10, from
  H3).

## Context

The pilot had nine states, and the only way out of `triage` was `complete_triage`. It
needs the assessment to be current, the sources usable, the matter inside the pilot
charter and the decision authority agreed. A matter that fails one of these cannot
leave triage, and scenario 3 (`PM-BLOCKED-003`) stays there on purpose.

The charter said such a matter "can be withdrawn", and the runbook told the reader to
"withdraw the matter". But `withdraw` needs someone already on the matter, and a matter
owner joins a matter only by completing triage. So the owner could not close a matter
that could not leave triage; only the requester could.

Peers give triage a small set of verbs. Both sources are in the repository's
[landscape](../research/2026-10-competitive-landscape.md#pattern-donors) and
[design teardown](../research/design-teardown.md):

- Linear has Accept, Duplicate, Decline with a comment, and Snooze until a time or new
  activity (Claimed).
- Plane stores pending, rejected (shown as declined), snoozed, accepted and duplicate,
  with `snoozed_till` and `duplicate_to`, and writes each change as an activity record
  (Observed; AGPL, so pattern only).

Four constraints shape it here:

- The plan lists, as an anti-pattern, a snooze that keeps the service level running
  without saying so or pauses it silently. Its rule: a pause needs a typed reason and
  shows its start.
- Nothing may act without a person. A snooze that ends by itself must not do anything
  when it ends.
- The parent's service-event ledger lets a request wait on the business only after work
  has started, resumed, an approval was requested or the request was reopened. The
  response target runs from `submitted` to `acknowledged`, and waits are deducted only
  from the resolution time.
- `legal-workflow-controls.v1` already has `rejected` in its `review_state` enum. Its
  changes must be additive.

## Decision

1. **Two final states.** `decline` moves a matter from `triage` to `declined`, and
   `mark_duplicate` moves it to `duplicate`. Like `closed`, both accept no further
   command. The closing outcome is recorded as `declined_by_legal` or
   `duplicate_of_another_matter`.
2. **Evidence.** Both need `closure_reason_recorded`: a reason of at least 20 visible
   characters. A run of whitespace counts as one, and invisible characters are not
   counted: format characters (general category Cf, such as a zero-width space or a
   word joiner) and, from a fixed list, the other default-ignorable code points (such as
   a combining grapheme joiner or a Hangul filler). The reason is kept as typed, with runs
   of whitespace collapsed to one space.
   `mark_duplicate` also needs `duplicate_original_visible`: the original is another
   matter the owner can see (`_can_read`), and it is not itself a duplicate. An unknown
   ID and one the owner may not see get the same refusal, so the refusal says nothing
   about matters outside the owner's view.
3. **A snooze is not a state.** `snooze` on a matter in triage writes one hash-chained
   event, `matter_snoozed`, with a reason of at least 20 visible characters and exactly
   one of:
   - `until`: a date and time with a time zone, later than now on the command's clock
     and at most 30 days ahead, stored in UTC;
   - `question`: at least 10 visible characters, for the requester.

   The matter stays in triage. A second snooze is refused while one runs.
4. **How a snooze ends.** The requester answers its question with `answer_snooze`, in at
   least 10 visible characters, or the owning matter owner runs `end_snooze`; each writes
   its own event. A triage verb
   (`complete_triage`, `decline`, `mark_duplicate`) or a withdrawal also ends it. When its
   time passes it ends too, and nothing is written and nothing runs: every reader works
   it out from the events with `supervised-agent/src/pilot/snooze.py`, on the matter's one
   clock, scripted or recorded, as the room's timing measures it. The review room, the
   requester view, the parent ledger and the pilot metrics therefore cannot disagree.
5. **Who.** The three verbs run only in triage, and only for an onboarded matter owner.
   Each claims the matter exactly as `complete_triage` does (`TRIAGE_CLAIM_COMMANDS`), so
   another owner can then neither act on it nor see it. Outside triage, an actor who is
   not on the matter is told only that, not the matter's state; this now holds for
   `complete_triage` too, and for every command on a closed, declined or duplicate
   matter. After triage, `withdraw` stays the way to close a matter without delivery.
6. **A person types every reason.** The room's forms start empty and propose no reason,
   no original and no time. The software never declines a matter, marks a duplicate or
   snoozes on its own, and never suggests doing so.
7. **What the requester sees.**
   - Declined: "Closed: declined by legal", "Legal declined this request. The reason is
     below." and the reason as typed.
   - Duplicate: "Closed: duplicate of another matter", "Legal closed this request as a
     duplicate of another matter. The reason is below." and the reason as typed. The
     sentence holds whatever state the original is in: open, delivered, withdrawn or
     declined. The original's matter ID is shown only when the requester also asked for
     that matter.
   - A running snooze: the stage stays "Received by legal", with the reason, its start and
     its end time. With a question, the request is waiting on the requester, the next step
     is "Answer legal's question below." and the room offers an Answer form.

   This extends [ADR 0003](0003-intake-facts-and-requester-status.md). The status is still
   a pure function, now of the state, the closing outcome, the open-question count, the
   running snooze and the closing reason. To get the last two, the requester view now
   reads the matter's events and its closing decision.
8. **Records.** A decline or duplicate is also kept in the decision record, bound to the
   version and content hash it closed, and shows as a decision on the audit-chain
   timeline. The snooze events show as commands.
9. **Shared contract.** `declined` and `duplicate` map to `rejected`, which v1 already
   allows. `rejected` takes precedence over `blocked`: a declined matter that a charter
   exclusion held is no longer pending, so it is reported `rejected`.
   `parent_bridge.CONTRACT_REVIEW_STATE`, `scripts/check_shared_contracts.py` and
   `contracts/README.md` list both.

   Amended on 2026-11-20. A `closed` matter is reported by how it closed, not by its
   state. Only a matter whose approved package the requester accepted
   (`delivered_locally_and_accepted`) is `approved`. A withdrawn matter
   (`withdrawn_without_delivery`) is `rejected`, whatever state it had reached, because a
   withdrawal cancels every sign-off and approval on it. It invalidates the specialist
   sign-offs and final approvals in the decision record. In the same step it records a
   rejected review decision on the assessment stored in the current matter version, with
   the actor and the reason they typed, so that assessment is no longer approved or
   exportable and the pilot's own export gate fails its check of it. It does this for
   every withdrawal, whatever the assessment said before. A delivery package prepared
   before the withdrawal stays in the store and in the export folder, but the review room
   and the package route no longer open it. A store in which a matter was withdrawn before
   this was built keeps the assessment as the approval left it. The contract takes neither
   its state nor its note from that assessment, so such a matter is reported `rejected` as
   well. A closed matter with no recorded outcome is `rejected` too, so nothing is
   reported approved unless its delivery was accepted. As for a decline, `rejected` takes
   precedence over `blocked`. The review note of a withdrawn matter is the withdrawal
   reason and the actor recorded for it, not the note of an approval that no longer
   stands. `export_allowed` was already false for every closed matter. In the pilot,
   `rejected` now means that a person closed the matter without delivery and no approval
   stands. It does not say that a reviewer rejected a draft. The schema is unchanged and
   no value is added.
   `parent_bridge.contract_review_state` decides this in one place.
   `supervised-agent/tests/test_pilot_contract_closings.py` guards what it returns and
   what a withdrawal leaves in the store.
   `scripts/check_shared_contracts.py` reads the module's source text and runs none of
   it. It fails if the state table has a `closed` entry, if a closing-outcome entry is
   missing or changed, or if the function does not begin with the closed branch that
   returns `CLOSED_OUTCOME_REVIEW_STATE.get(closed_outcome or "", "rejected")`.
10. **Clocks.**
    - In the parent ledger, a running snooze is a wait on the business. It runs from the
      snooze to the earliest of the answer, `end_snooze`, a triage verb, a withdrawal or
      its `until`. At `until` a synthetic `resumed` entry is written, never later than the
      time the ledger is read (`matter_ledger(..., as_of=...)`).
    - On a request legal has not yet acknowledged, a snooze is legal's first response. It
      is reported as acknowledged, assigned, work started and waiting, all at the time of
      the snooze, because the parent lets a request wait only once work has started.
    - A decline or duplicate on an unacknowledged request is reported as `acknowledged`.
      No resolution target applies to it, as for a withdrawal, and the room says "not
      applicable, declined" or "not applicable, closed as a duplicate".
    - Pilot metrics charge time inside a snooze to `requester_or_missing_facts`, whoever
      acts next.

## Consequences

- A matter owner can close a matter that cannot leave triage, with a reason the requester
  reads. The charter, the runbook and the identity controls say so.
- A snooze meets the response target, since it is legal's first response. An owner could
  snooze a request without reading it; the reason, which the requester sees and the chain
  keeps, is the check.
- While a snooze runs, legal-controlled time stops and elapsed time does not. The room
  shows who snoozed, when, why and until when, and how it ended.
- No scenario script uses the new verbs. The three scripts and the dated rehearsal of
  2026-10-06 are unchanged, and `make demo` writes the same core examples.
- The blocked-matter test then tried 19 commands as each actor, and tries 20 since
  2026-12-07 with `reopen_review` ([ADR 0014](0014-reopen-review.md)): `answer_snooze` and
  `end_snooze` are refused like the rest, and the three triage verbs are tested apart, as
  legitimate ways to close or pause that matter.
- Known and out of scope:
  - Closed on 2026-12-10 (corrected in place; the note of 2026-12-10 says what stood
    here). Parent tower rows for matters closed without delivery (withdrawn, declined or
    duplicate) stayed open until that day, and the tower counted such a row as stalled
    once it had been inactive for the configured time (16 business hours in the bundled
    outcome config).
    The parent ledger, `legal-function-os.service-event-ledger.v1`, has no event for
    closing without completion. Its only closing event, `completed`, counts the request
    as completed work and measures it against the resolution target, and it cannot
    follow `submitted`, `acknowledged` or `assigned`. Since 2026-12-10 a second format of
    the ledger has an event for it, and such a row closes
    ([ADR 0015](0015-ledger-closed-without-completion.md)). The review room marks the
    resolution target of such a matter not applicable and measures it to its closing
    event, as before. No scenario script closes a matter without delivery.
  - A snooze's `until` is checked on the clock of the command that sets it. A scripted
    matter that later gets a command from the room moves to the recorded clock, as
    before, and its scripted `until` is then read on that clock.

Choices the owner can revisit without a new record: whether a snooze counts as legal's
first response (chosen: yes), the 30-day cap, and whether a duplicate needs a reason
(chosen: yes, because the requester reads it).

Confirmed: 2026-11-20, the owner confirmed the three revisable defaults. A snooze counts
as legal's first response, a snooze lasts at most 30 days, and a duplicate needs a reason.
Nothing in the code changed.

Note (2026-11-30): a final approval is refused where no delivery package could follow it.
The owner decided it on 2026-11-25. The pilot scope hold of this record was asked in one
place, `complete_triage`. An amendment after triage can bring a matter under a charter
exclusion all the same: a routing input changes (a request for uncapped liability, a
value band above EUR 1m, a transfer of personal data outside the EEA), and the new version
is outside the charter. Such a matter was reviewed and approved, because `approve` did not
ask `pilot_scope_met`. The export gate holds a package on the exclusion, so
`prepare_delivery` was then refused until the matter was amended again or withdrawn.

- **The rule.** `approve` asks `pilot_scope_met` too. A matter under a scope hold is not
  approved. The approver reads the hold as the failing evidence, in the evidence the room
  lists for `approve` and in the answer to the command (409 `transition_blocked`).
- **A listed matter document.** The second case of the same limit. The pilot gives the
  assessment no folder to check a listed matter document in, so the record of such a
  document reads `not_checked`, and a final approval over it does not allow export. The
  assessment of the version holds that record from the moment the version is built, so
  the fact is known before the approval is given. `approve` asks it as
  `listed_documents_checked`. It reads the records through the one rule the review
  decision itself applies (`unverified_documents` in `supervised-agent/src/legal_ops.py`)
  and does not ask the export gate.
- **The ways out are the ones that existed.** `amend_matter` makes a version without the
  excluded input or the listed document, and the matter owner may run it as well as the
  requester. The other way out is a withdrawal.
- **Nothing else in the state machine changes.** No state and no transition is added, and
  `complete_triage` asked what it asked until 2026-12-07 (the note of that day). Change
  decisions, specialist sign-offs, comments, `request_revision` and `resume_review` stay
  open on such a matter.
- **The shared contract is unchanged.** A matter under a scope hold is reported `blocked`
  in `legal-workflow-controls.v1` until a new version removes the exclusion or the matter
  is withdrawn (Decision 9). No schema changes and no value is added.
- **A matter inside the scope is approved as before.** `approve` writes the same rows for
  it. The three scenario scripts keep their steps, and the dated rehearsal of 2026-10-06
  keeps its files.
- **A store written before 2026-11-30** can hold a matter that was approved in one of the
  two cases. It stays `approved`. Its requester reads "In review"
  ([ADR 0011](0011-requester-vocabulary.md), note of 2026-11-24), `prepare_delivery`
  stays refused, and a revision request, an amendment or a withdrawal moves it on. After
  a revision request the approval is not given again while the hold or the document is
  there.
- **What `approve` still does not ask.** The export gate. A matter whose records name a
  comment that the store lost can therefore still be approved, and gets no package
  (runbook, section 9).
- **Tests.** `supervised-agent/tests/test_pilot_approval_scope.py` holds the refusal for
  each exclusion and for the listed document, the amendment that removes each, a matter
  inside the scope, and the transition table. The matter of an older store is in
  `supervised-agent/tests/test_pilot_package_standing.py`.

Note (2026-12-07): triage holds a matter that lists a matter document. The owner decided
it on 2026-12-01. A request can list matter documents by their hash. The pilot is given no
folder to check them in, so the record of each reads `not_checked`, and since 2026-11-30
`approve` refuses such a matter (`listed_documents_checked`, the note of that day). The
matter still passed triage and assignment and went through the whole review before it was
refused.

- **The rule.** A listed matter document is one more exclusion of the pilot's scope,
  beside a contract value above EUR 1m, a request for uncapped liability, a transfer of
  personal data outside the EEA and a referral out by the parent rules. It is worded "a
  listed matter document is outside the pilot, which does not check listed documents".
  `pilot_scope_exclusions` in `supervised-agent/src/pilot/parent_bridge.py` asks it of the
  intake, in the one place that words the others.
- **At triage.** `complete_triage` refuses a matter that lists a document, with
  `pilot_scope_met` as the failing evidence and the exclusion as its detail (409
  `transition_blocked`). The matter owner can decline the matter with a reason, the
  requester can withdraw it, and an amendment that removes the listed document lifts the
  hold: the new version lists no document and passes triage where nothing else holds it.
- **After triage.** A matter amended after triage to list a document is held as the other
  exclusions hold one. It moves to `revised`, the export gate holds a package on the
  exclusion, and `approve` is refused. `approve` keeps `listed_documents_checked` as it
  is, so for such a matter both pieces of evidence fail.
- **The shared contract** reports a matter that lists a document as `blocked`, as it
  reports every matter under a scope hold (Decision 9). Until 2026-12-07 a listed document
  alone did not make a matter `blocked`. No schema changes and no value is added.
- **The requester** reads the stage of the state, as for the other exclusions: "Received
  by legal" in triage, and "In review" once an amendment after triage lists a document. No
  cause is shown to them.
- **A version built before 2026-12-07** stores no exclusion for a document it lists. Since
  2026-12-08 the exclusion is asked of the intake of such a version as well, so its matter
  is held as one built since that day is (the first note of 2026-12-08). Its next version
  is built with the exclusion.
- **The scripts.** None of the three scenario scripts lists a matter document, so their
  steps and the dated rehearsal of 2026-10-06 are unchanged.
- **Corrected in place.** The note of 2026-11-30 said: "No state and no transition is
  added, and `complete_triage` asks what it asked." It now says that `complete_triage`
  asked what it asked until 2026-12-07. The changelog entry of that change said the same
  in the words "`complete_triage` asks what it asked" and is corrected in the same way.
  The evidence `pilot_scope_met` was described as "The parent routing decision places the
  matter inside the pilot charter." Its description now ends ", and the intake lists no
  matter document."
- **Tests.** `supervised-agent/tests/test_pilot_approval_scope.py` holds a matter opened
  with a listed document and one amended to list it, in triage and after it, the refusal
  of `complete_triage` and of `approve` with the exclusion named, the decline, the
  withdrawal, the amendment that lifts the hold, the requester's status in each state, a
  version built before that day, and the scripts.

Note (2026-12-08): the exclusion of a listed matter document is asked of the intake,
whenever the version was built. The note of 2026-12-07 records the owner's decision of
2026-12-01. As it was built that day, a version stored the exclusion when it was built,
and only the stored exclusions were asked. A store written before that day can hold a
matter that lists a document, and such a matter still passed `complete_triage`. The room
showed it `pilot_scope_met` as met, under a description that ends ", and the intake lists
no matter document." An independent review of 2026-12-07 found it.

- **Asked in one place.** `PilotService._scope_exclusions` in
  `supervised-agent/src/pilot/service.py` answers the exclusions of a version: the ones
  stored with it, and the exclusion of a listed matter document where the intake of the
  version lists one and the stored list does not hold it. `pilot_scope_met`, the hold of
  the export gate and `version.scope_exclusions` in a reviewer's view ask there, and the
  shared contract reads the view.
- **In triage.** `complete_triage` refuses a matter of an older store that lists a
  document as it refuses one opened today, and the ways out are the same.
- **After triage.** A matter of an older store that lists a document and passed triage
  stays in the state it is in, and its review goes on. It is held there as a matter
  amended after triage to list a document is held: the view names the exclusion, the
  export gate holds a package on it, the shared contract reports it `blocked`, and
  `approve` fails both `pilot_scope_met` and `listed_documents_checked`.
- **Nothing is written for it.** The stored version stays as it was built. The next
  version of the matter is built with the exclusion stored.
- **Corrected in place.** The note of 2026-12-07 said of a version built before that day
  that it "keeps the exclusions it was built with", and of a matter of an older store that
  lists a document and passed triage: "It goes on as it did, and `approve` refuses it with
  `listed_documents_checked` alone." It now says that such a version stores no exclusion
  for the document and that the exclusion is asked of its intake since 2026-12-08. The
  changelog entry of that change, the runbook and the API guide said the same and are
  corrected in the same way.
- **Unchanged.** A matter that lists no document, the three scenario scripts, the dated
  rehearsal of 2026-10-06, the states and the transitions, and every schema.
- **Tests.** `supervised-agent/tests/test_pilot_approval_scope.py` holds a matter of an
  older store in triage and one that passed triage.
  `supervised-agent/tests/test_pilot_package_standing.py` holds one that was approved
  before 2026-11-30.

Note (2026-12-08): a known limit of the reasons, recorded here and closed the same day
for the characters a fixed list can name (corrected in place; the third note of
2026-12-08 says what stood here). Decision 2 counts the characters of a reason that a
reader sees: a run of whitespace counts as one, and format characters and the
default-ignorable code points of a fixed list are not counted. Until the third note every
other character was counted, also one that a screen draws as a blank or does not draw: a
control character, a braille blank (U+2800), a private-use code point or an unassigned
one. A reason of 20 such characters was therefore taken. An independent review of
2026-12-07 found it for `reopen_review` ([ADR 0014](0014-reopen-review.md)), which counts
its reason by this rule and cancelled a final approval on such a reason. `decline`,
`mark_duplicate` and `withdraw` took one in the same way and closed the matter on it.

- **Why it was not closed here.** The rule had not been changed by what was built since.
  It was the one this record decided and the runbook stated, and every reason and question
  the pilot counts goes by it (`_visible_length` in `supervised-agent/src/pilot/service.py`).
  Which further characters do not count is a change to that rule for every command at
  once, and it had not been decided when this note was written.
- **What the record keeps.** The reason is stored as typed in the event of the command,
  with the actor who gave it.
- **Tests.** `supervised-agent/tests/test_pilot_reopen_review.py` took such a reason for
  each of the four commands. It now refuses one, and takes a reason of the characters
  that are still counted.

Note (2026-12-08): a reason nobody can read does not count as a reason. The second note
of 2026-12-08 recorded as a known limit that a reason of 20 control characters, braille
blanks or private-use code points was taken. The owner's delegate decided it on
2026-12-08, under the owner's decision of 2026-12-01 on the next steps. The fixed list of
Decision 2 is extended. A fixed list does not depend on the Unicode tables of the Python
version, so the characters it names are left out whichever version runs the pilot.

- **Not counted since this note.** The C0 control characters other than tab, line feed and
  carriage return (U+0000 to U+0008, U+000B, U+000C and U+000E to U+001F), U+007F, the C1
  control characters (U+0080 to U+009F), the blank Braille pattern (U+2800), the object
  replacement character (U+FFFC) and the private-use code points (U+E000 to U+F8FF,
  U+F0000 to U+FFFFD and U+100000 to U+10FFFD). `_UNREADABLE` in
  `supervised-agent/src/pilot/service.py` is the list.
- **Tab, line feed and carriage return** are whitespace and count as before: a run of
  whitespace counts as one character, and as none at an end of the text.
- **Seven of the control characters are whitespace to Python**, which collapses the text
  that is kept: U+000B, U+000C, U+001C to U+001F and U+0085. Until this note a run of them
  counted as one character, as a space does. They are left out before the whitespace is
  counted, so they are no longer counted, and a reason of 19 letters with one of them
  between two words is refused where it was taken. The text that is kept holds one space
  where a run of them was typed, as before.
- **Every text that is counted.** The reasons of `decline`, `mark_duplicate`, `withdraw`,
  `reopen_review` and `snooze`, the question of a snooze, the answer to it and a
  clarification question are counted in one place (`_visible_length`), on the text as it
  was typed. Each refuses a text of such characters with the error it had: 409
  `transition_blocked` with the count for `decline`, `mark_duplicate` and `reopen_review`,
  and 422 `invalid_command` for the other five. Nothing is written on a refusal but the
  log entry that a command answered 409 leaves on the chain of the matter.
- **What is kept is unchanged.** The text as typed, with runs of whitespace collapsed to
  one space. A text with enough characters a reader sees is taken with such characters
  among them. Each of them is kept where it was typed, and the seven that are whitespace
  to Python are kept as a space.
- **What remains of the limit.** Unassigned code points and combining marks are counted as
  before, so a reason of 20 of them is still taken. Which code points are unassigned and
  which are combining marks is in the Unicode tables, and those differ between Python
  versions. Leaving them out would make the count depend on the version that runs the
  pilot.
- **A reason taken before this note** stays in the record as it was typed. The count is
  asked when a command is given, and no stored reason is counted again.
- **Corrected in place.** The second note of 2026-12-08 was headed "a known limit of the
  reasons, recorded and not closed." It said: "Every other character is counted, also one
  that a screen draws as a blank or does not draw: a control character, a braille blank
  (U+2800), a private-use code point or an unassigned one. A reason of 20 such characters
  is therefore taken." It said of the rule: "Which further characters do not count is a
  change to that rule for every command at once, and the owner has not decided it." It
  said of its test that it "takes such a reason for each of the four commands." The note
  now says what was counted until this one. Section 4 of the runbook said the same and is
  corrected in the same way.
- **Unchanged.** Decision 2 and the format characters, which are still found by their
  general category. The minimums, the errors, the states and the transitions, the three
  scenario scripts, the dated rehearsal of 2026-10-06 and every schema.
- **Tests.** `supervised-agent/tests/test_pilot_unreadable_text.py` holds the list, each
  of the eight texts, the seven control characters that are whitespace to Python, the
  three that stay whitespace, the count under other Unicode tables and a reason taken
  before this note. `supervised-agent/tests/test_pilot_reopen_review.py` refuses such a
  reason for each of the four commands and takes one of the characters that are still
  counted.

Note (2026-12-10): parent tower rows for matters closed without delivery close. The owner
decided it on 2026-12-01: such a row closes, it is not counted as completed work, not
measured against the resolution target and not counted as stalled, and it is counted on
its own. [ADR 0015](0015-ledger-closed-without-completion.md) records how.

- **A second ledger format.** `legal-function-os.service-event-ledger.v2` is v1 plus one
  event, `closed_without_completion`, with a reason category: `withdrawn`, `declined` or
  `duplicate`. v1 is unchanged and still has no such event.
- **What the bridge writes.** The ledger of a matter that was withdrawn, declined or
  marked a duplicate ends with that event, at the time of the closing event. It follows
  what Decision 10 reports: a decline or a duplicate on an unacknowledged request is
  `acknowledged` and then closed, and a closing that ends a snooze is `resumed` and then
  closed.
- **What the parent outcome view shows.** The row is closed. It is not counted as
  completed, open or stalled, its resolution target reads `not_applicable`, and it is
  counted under its reason category. Its response target is measured as before.
- **The room is unchanged.** It marked the resolution target of such a matter not
  applicable and measured it to its closing event, and it does so now.
- **Corrected in place.** The first item under "Known and out of scope" said that such
  rows "stay open, and the tower counts such a row as stalled once it has been inactive
  for the configured time". It said: "Closing these rows needs a new event type in that
  contract, which is its own decision. Until then the review room marks their resolution
  target not applicable and measures them to their closing event, and only the
  rehearsal's parent outcome view shows them open." The item now says what held until
  2026-12-10 and what holds since. The adaptation plan said the same in two places and
  is corrected in the same way.
- **What remains.** A matter of a scripted store that was closed by a command without a
  scripted time keeps its row open in the parent outcome view, because the rehearsal's
  ledger holds scripted events only.
- **Unchanged.** The states, the transitions, the three scenario scripts, the dated
  rehearsal of 2026-10-06, the shared contract and every schema file.
- **Tests.** `supervised-agent/tests/test_pilot_closed_without_completion.py` holds a
  withdrawal, a decline and a duplicate in each state a matter can be closed in, the
  store this limit was shown on, and a store without such a matter.

## Alternatives rejected

- **Three new states, including `snoozed`, with a scheduler** that moves the matter back
  when the time passes. A timer would act on the matter without a person, and a third
  state would need its own contract mapping for something that is not a decision.
- **Decline and duplicate as closing outcomes of `closed`.** No new state, but `closed`
  mapped to `approved` whatever the outcome when this was decided, so a declined request
  would have been reported approved in the shared contract. Since 2026-11-20 a closed
  matter is reported by its outcome (Decision 9). The two states stay as built.
- **A duplicate that is only a pointer**, as in Linear and Plane. Here the requester reads
  why their request was closed, so a person writes a reason.
- **Letting any onboarded owner withdraw an unclaimed matter.** It would close the gap,
  but it would give withdrawal, which is also the requester's way out, a second claiming
  rule. The triage verbs share the one claim `complete_triage` already has.
- **Reporting a withdrawn matter by the state it had reached** (2026-11-20).
  `pending_review` or `revision_requested` on a closed matter reads as open work, and
  `approved` would report an approval that the withdrawal cancelled.
- **Reporting `approved` when a final approval was recorded before the withdrawal**
  (2026-11-20). The approval does not stand after the withdrawal. `approved` would then
  cover a delivered matter and one that was never delivered, with the same gate values,
  and the rule would have to say which earlier approvals count.
- **A new `withdrawn` value in the contract** (2026-11-20). It would change the v1 schema.
  This change adds no value.
