# Pilot runbook

How to run, check and recover the supervised pilot workflow on one machine. All commands run from `supervised-agent/` with the virtual environment active.

## 1. Set up

```bash
python3.13 -m venv .venv && source .venv/bin/activate
make install
pip install "black>=25.0" "mypy>=1.14" "pytest>=8.0" "ruff>=0.9"
```

The pilot imports the parent package for routing and reporting. It must run inside this repository, where `../src/legal_function_os` exists.

## 2. Rehearse before every trial session

```bash
python -m src.pilot.cli rehearse --db /tmp/pilot-rehearsal/pilot.sqlite3 --out /tmp/pilot-rehearsal/out
```

The command refuses to run into an existing store. It seeds the synthetic participants, runs the three scenario scripts and starts a new operating-system process at every restart marker. A last, separate process then checks the stored result and writes:

| File | Content |
| --- | --- |
| `rehearsal-report.md`, `.json` | Each check after the final restart, and every step with its expected and actual outcome |
| `pilot-metrics.md`, `.json` | The measurement report, including playbook override patterns |
| `parent-outcome-view.json` | The same events read by the parent outcome control tower |
| `shared-control-contract.json` | Each matter in the shared `legal-workflow-controls.v1` contract |
| `exports/` | Internal review exports and delivery packages |

Exit status 0 means every check passed. Do not start a session after a failed rehearsal. A dated run is committed under `examples/pilot/rehearsal-2026-10-06/`.

The last process also looks at every matter of the store for a comment that the matter's records name and the store does not hold. It lists the check "<matter>: every comment its records name is in the store" only where it fails, with the ids, so the report of a store that lost no comment has the checks it always had. For a coverage gap it asks every version of the matter, where the export gate asks the current one. Section 9 says what a lost comment means.

## 3. Run a session

```bash
python -m src.pilot.cli seed --db .pilot/pilot.sqlite3
python -m src.pilot.cli serve --db .pilot/pilot.sqlite3
```

Open `http://127.0.0.1:18085/pilot`. The store and the export folder live under `.pilot/`, which is ignored by Git. Set `PILOT_EXPORT_ROOT` to write exports elsewhere. The server listens only on a loopback address and refuses to start on any other; this is not authentication (see [IDENTITY_CONTROLS.md](IDENTITY_CONTROLS.md)).

Each participant selects their synthetic role, completes onboarding ([ONBOARDING.md](ONBOARDING.md)) and enters the minutes spent before each action, so that effort is recorded with the event. A requester opens a synthetic matter from one of the scenario fixtures. The facilitator scripts are in [scenarios/](scenarios/).

## 4. States, transitions and required evidence

| From | To | Command | Roles | Evidence required |
| --- | --- | --- | --- | --- |
| intake | triage | submit_intake | business_requester | intake_complete |
| triage | assignment | complete_triage | matter_owner | assessment_current, sources_usable, pilot_scope_met, decision_authority_agreed |
| triage | declined | decline | matter_owner | closure_reason_recorded |
| triage | duplicate | mark_duplicate | matter_owner | duplicate_original_visible, closure_reason_recorded |
| assignment | review | start_review | matter_owner | reviewers_available |
| review | revision_requested | request_revision | matter_owner, specialist_reviewer, final_approver | revision_reason_recorded |
| review | approved | approve | final_approver | assessment_current, sources_usable, pilot_scope_met, listed_documents_checked, changes_decided, no_open_blockers, specialist_signoffs_current, approver_authorised |
| revision_requested | revised | submit_revision | matter_owner | revision_addressed |
| revised | review | resume_review | matter_owner, specialist_reviewer, final_approver | assessment_current |
| approved | revision_requested | request_revision | matter_owner, specialist_reviewer, final_approver | revision_reason_recorded |
| approved | ready_for_delivery | prepare_delivery | matter_owner | export_gate_passes |
| ready_for_delivery | revision_requested | request_revision | matter_owner, specialist_reviewer, final_approver | revision_reason_recorded |
| ready_for_delivery | closed | accept_delivery | business_requester | delivery_manifest_current, acceptance_recorded |

`declined` and `duplicate` are final, like `closed`: no command is accepted afterwards. The three triage verbs, `complete_triage`, `decline` and `mark_duplicate`, and `snooze` below, are open to an onboarded matter owner who is not yet on the matter, and each claims it, so the owner can close a matter that cannot leave triage. A decline or a duplicate is also kept in the decision record, bound to the version it closed. The requester sees the reason as the owner wrote it, and the original's matter ID only when they asked for that matter too. The software never proposes a decline, a duplicate or a reason.

Five commands sit outside the table. `amend_matter` changes the document, a fact, the instructions, a routing input, the decision authority or the playbook. If the change is substantive after triage, the matter moves to `revised` from any later state. `withdraw` closes an open matter without delivery and needs a reason of at least 20 visible characters; after triage it is the only way to close a matter without delivery. It cancels every specialist sign-off and final approval on the matter and, in the same step, records a rejected review decision with the reason on the assessment the current version holds, so the version a withdrawal closes keeps no approved or exportable assessment. Earlier versions are history and are not rewritten (section 5): each keeps the assessment it had when a later version replaced it, which still reads approved if the version was approved then, and the approvals given on it are cancelled in the decision record. A package prepared before the withdrawal stays stored, and the room and the package route no longer open it (section 7). `snooze` pauses a matter in triage: the matter owner gives a reason of at least 20 visible characters and either a time (with a time zone, later than now and at most 30 days ahead) or a question of at least 10 visible characters for the requester. The matter stays in triage and a snooze is not a state. The requester sees the reason, and answers the question with `answer_snooze`, in at least 10 visible characters. For these minimums, and for the reasons `decline`, `mark_duplicate` and `withdraw` need, a run of whitespace counts as one character and invisible characters (format characters such as a zero-width space, and the other default-ignorable code points) are not counted; the text is kept as typed, with runs of whitespace collapsed. A clarification question to the requester follows the same rule. The owning matter owner may end a snooze early with `end_snooze`. A triage verb, the answer, `end_snooze` or a withdrawal ends it, and so does its time passing, which writes no event: every reader works it out from the events on the matter's clock. While a snooze runs, the clocks count the time as waiting on the requester. The decision is recorded in the parent repository as `docs/adr/0010-triage-verbs.md`.

| Evidence | Meaning |
| --- | --- |
| `intake_complete` | Every required fact, the instructions and a readable source document are present. |
| `assessment_current` | The assessment was made over the current matter version. |
| `sources_usable` | Every source reference passes the source boundary without a blocker or warning. |
| `pilot_scope_met` | The parent routing decision places the matter inside the pilot charter. |
| `listed_documents_checked` | Every matter document the intake lists was checked against its recorded hash. |
| `decision_authority_agreed` | The recorded decision authority covers the approval tier the parent approval matrix requires. |
| `reviewers_available` | An onboarded, available matter owner, final approver and every required specialist are assigned, with duties separated. |
| `revision_reason_recorded` | The request names at least one open comment and gives a reason. |
| `revision_addressed` | Every comment named in the revision request has a response from the matter owner. |
| `changes_decided` | Every proposed change on the current version is accepted, rejected or amended. |
| `no_open_blockers` | No critical comment, clarification request or coverage gap is open. |
| `specialist_signoffs_current` | Every required specialist signed off on the current version. |
| `approver_authorised` | The approver holds the required tier, is neither the requester nor the matter owner, and decided none of the changes. |
| `export_gate_passes` | The single export-eligibility check passes for a delivery package. |
| `delivery_manifest_current` | A delivery manifest exists for the current version and reviewed state. |
| `acceptance_recorded` | The requester recorded an acceptance note. |
| `withdrawal_reason_recorded` | A reason for closing without delivery is recorded. |
| `closure_reason_recorded` | A reason of at least 20 visible characters is recorded. The requester sees it. |
| `duplicate_original_visible` | The original is another matter the matter owner can see, and is not itself a duplicate. |

A final approval is refused where no delivery package could follow it. Since 2026-11-30 `approve` asks `pilot_scope_met`, which until then only `complete_triage` asked. An amendment after triage can bring a matter under a charter exclusion (a request for uncapped liability, a contract value above EUR 1m, a transfer of personal data outside the EEA), and the export gate holds a package on the same exclusion. `approve` also asks `listed_documents_checked`. The pilot gives the assessment no folder to check a listed matter document in, so the record of such a document reads `not_checked`, and a final approval over it does not allow export. The approver reads the hold, or the document, as the failing evidence, in the room before the command and in its answer. The ways out are the ones that existed: `amend_matter` makes a version without the excluded input or the listed document, which the matter owner or the requester may run, or the matter is withdrawn. Change decisions, specialist sign-offs, comments, `request_revision` and `resume_review` stay open on such a matter, and the shared contract reports a matter under a scope hold as `blocked`, as before. Until 2026-11-30 such a matter was approved, and `prepare_delivery` was then refused until the matter was amended or withdrawn. The owner decided the change on 2026-11-25 (`docs/adr/0010-triage-verbs.md` in the parent repository, note of 2026-11-30).

A refused command changes nothing in the matter. It is written to the matter's event chain as `command_refused` with the actor and the reason.

## 5. Versions, approvals and reassessment

A matter version holds the intake, the document bytes, the playbook, the assessment, the parent routing decision, the findings and the proposed changes. Once it exists, most of it never changes: the intake, the document bytes, the playbook, the routing decision, the findings, the clause and wording of each proposed change (the customer's text and the proposal), and the content hash that sign-offs and approvals are bound to, which covers the intake, the playbook and the document. Two things are written to the current version afterwards. `approve`, `request_revision` and `withdraw` record a review decision on its assessment: the review state, the note, whether export is allowed and one event on the assessment's own audit chain. `decide_change` records the decision on a proposed change: the outcome, the reason, any amended wording, who decided and when, and who confirmed the source support; it also clears the mark that a decision was carried from an earlier version. Nothing is written to a version once a later version has replaced it.

- A substantive change creates the next version, reassesses it and invalidates every specialist sign-off and final approval given earlier. The policy that decides what is substantive is one function, `src/pilot/policy.py::is_substantive_change`.
- A change decision carries forward only where the clause, the original wording and the proposed wording are all unchanged. It is marked as carried from the earlier version.
- A comment is never deleted. If its anchor no longer exists it is marked orphaned and, if it was blocking, it keeps blocking until a person resolves it with evidence.
- A comment belongs to its matter. Its id is made for that matter: a written comment is numbered within its matter (`c-001`, `c-002` and so on), and a coverage gap is named after the unread content (`cov-<digest>`), which two matters can share. The store keys a comment by its matter together with its id, so a comment on one matter never replaces a comment on another.
- A sign-off is bound to the version and its content hash. A final approval is also bound to the reviewed-state hash, which covers every change decision and every comment state. A later decision or comment therefore makes the approval stale without any separate step.
- A change to the state of a comment ends a final approval for good. Of a comment that was reopened, the reviewed-state hash also covers how often that happened. So once a comment was resolved or reopened after a final approval, that approval and a package prepared from it stay ended, also when the comment is put back into the state it had. A new final approval is needed, and a new `prepare_delivery` after it. An answer to a comment changes no comment's state and ends nothing, and the earlier approver assigned again brings back an approval that ended because another approver was assigned. The owner decided this on 2026-11-25 and it was built on 2026-11-30 (`docs/adr/0013-approval-bound-to-the-reviewed-state.md` in the parent repository); until then, putting the comment back brought the approval back. The hash of a matter in which no comment was ever reopened is what it was before. A final approval given before 2026-11-30 on a matter in which a comment had been reopened no longer counts and has to be given again (section 9).
- Earlier versions stay readable. `restore_version` copies an earlier version forward as a new version; it never overwrites.

## 6. Conflicting edits

Every command carries the revision the caller loaded. If the stored revision differs, the command is refused with `stale_submission` and the current revision. The review room reloads the matter and says the input was not saved. Writes take the database lock from their first statement, so two processes cannot both pass the revision check.

## 7. Exports

There is one eligibility check, `src/export_gate.py::evaluate_export_eligibility`. It evaluates eleven conditions and reports each one.

| Export | Where | Requires |
| --- | --- | --- |
| Internal review export | `exports/<matter>/v<n>/internal-review/` | An assessment bound to the version, a clean source boundary, a matching document digest and an intact chain. Marked as a draft in every file. |
| Delivery package | `exports/<matter>/v<n>/delivery/` | Every condition: approved parent assessment, no blocker finding, all changes decided, no open blocker, every required reviewer decision bound to the version, intact chains, state `approved`. |
| Stateless reviewed DOCX (`render_annotated_docx`) | caller's path | The same gate without store checks. It never yields a delivery package. |

A delivery package contains `customer-package.md`, `customer-package.html`, `reviewed-document.docx`, `issue-list.json` and `manifest.json`. The manifest is also stored in the database. A folder without a matching stored manifest is not an approved package. Sending, filing and publication are not implemented.

A stored manifest alone does not open a package either. The review room and `GET /pilot/api/matters/{id}/package` offer the package only while its delivery stands: while the matter is `ready_for_delivery` and the evidence `delivery_manifest_current` passes, and after the requester accepted that delivery (`closed` with `delivered_locally_and_accepted`). A withdrawal, a revision request, an amendment or restore that makes a new version, a comment written, resolved or reopened after the package was prepared (any change to the state of a comment), and the assignment of another final approver in place of the one who approved each end it. An answer to a comment changes no comment's state and ends nothing. The room then shows a sentence in place of the link, for example "The package prepared earlier is no longer approved: the matter was withdrawn without delivery.", and the route refuses with the same sentence. The service decides this in one place and reports it in the matter view as `package`, so the room and the route cannot disagree. The requester's status goes by the same answer. A matter that stays `ready_for_delivery` after its delivery ended, because a comment was written, resolved or reopened after the package was prepared or because another final approver was assigned, is shown to its requester as "In review", not as "Ready for you". The explanation reads "The package prepared earlier is no longer approved, because the matter changed after it was prepared. Legal has to review the matter again before a package is ready for you.", the next step is "No action needed from you." unless a question to the requester is open, and the room offers no "Accept delivery" button. The state itself does not change, and from there a reviewer requests a revision, because `approve` and `prepare_delivery` are not open from that state. A reviewer's matter list still shows the pilot state, `ready for delivery`. The requester's matter list shows the label of their status instead, here "In review", so the list and the status say the same in every state. The requester's view (`GET /pilot/api/matters/{id}`) lists as `delivery` only the manifest of the package that may be opened now: one manifest while a delivery stands and after it was accepted, and none once the delivery has ended. A reviewer's view keeps every stored manifest under `manifests`. A delivery that ended because another final approver was assigned stands again when the earlier approver is assigned again, which changes nothing in the review record, and the status then reads "Ready for you" again. A change to a comment has no way back. Once a comment was written, resolved or reopened after the package was prepared, the delivery stays ended, also when the comment is put back into the state it had (a resolved one is reopened, or a reopened one is resolved again), because the reviewed state also counts how often a comment was reopened. Until 2026-11-30 putting the comment back restored the delivery, and the earlier package was offered again although the thread had been reopened. Ending a delivery deletes and rewrites nothing: the manifest stays in the store and the files stay in `exports/` for the audit trail. A new package opens after a new final approval and a new `prepare_delivery`. If that is for the same version, it writes its files into the same folder, in place of the earlier ones, and the earlier manifest stays in the store.

The requester's status also goes by whether a package can be prepared. A matter can be `approved` while `prepare_delivery` would be refused: a comment was written, resolved or reopened after the approval (any change to the state of a comment), or another final approver was assigned in place of the one who approved. A store written before 2026-11-30 can also hold a matter that was approved under a pilot scope hold or with an unchecked listed matter document; since that day `approve` refuses such a matter (section 4), and the store keeps the one it holds as it is. In each of these cases the matter is shown to its requester as "In review", not as "Approved", in the status and in their matter list. The explanation reads "The review was approved, but a package for the customer cannot be prepared from that approval as the matter stands now. Legal has to work on the matter again before a package is ready for you.", and the next step is "No action needed from you." unless a question to the requester is open. The explanation names no cause, and no reviewer, check, hold reason or comment text is shown to the requester. The service asks the evidence `prepare_delivery` itself needs (`export_gate_passes`), so the status reads "Approved" again as soon as a package can be prepared again. The state itself does not change, and a reviewer's view and matter list are unchanged: their list shows the pilot state, `approved`. The row for a refused `prepare_delivery` in section 9 says how the matter gets out in each case.

`customer-package.html` uses the shared colour tokens, with dark mode on screen and a stacked table layout on a phone. It always prints in the light palette: each numbered section starts a new page, table headers repeat, and the synthetic-data notice and the page number print at the foot of every page. The page footer was checked in Chromium only. The packages in the dated rehearsal of 2026-10-06 were written before this and keep the older look.

## 8. Supported DOCX subset

The tracked-change engine reads and edits body-level paragraphs whose runs contain text, tabs, simple line breaks and page-break markers. It replaces a span, deletes a paragraph or inserts a paragraph after an anchor.

- Each change is located by a hash of the paragraph text; the position is only a tie-breaker. The original text is verified before anything is written.
- It fails with a clear error when the target text has changed, when several identical paragraphs make the target ambiguous, when two changes overlap, or when the paragraph contains hyperlinks, fields, content controls, drawings or existing tracked changes.
- Tables, text boxes, headers, footers and footnotes are not read. Each unread body element becomes a coverage gap that blocks approval until a person records how it was reviewed.
- Only the bytes of an edited paragraph change. Every other byte of the document and every other part of the package is copied unchanged, and the source file is never written to.
- An inserted clause is not numbered.

Each change is a Word tracked change (`w:ins` or `w:del`, deleted text as `w:delText`) with its own author and date:

- In a delivery package the author is "Simulated local role: <display name> (<actor ID>)", the role that recorded the decision, and the date is when that decision was recorded, to the second (UTC). A decision carried forward to a new version keeps its role and time.
- In an internal review draft every author starts "DRAFT, not approved.". A change nobody has decided yet, including one waiting for clarification, reads "Playbook proposal, no reviewer decision yet" and is dated when the matter version was recorded.
- A change decided as "rejected" writes no tracked change. The customer's wording stays, and the reason is in the issue list and section 4 of the package.
- The dates are recorded times, not the export time, so exporting the same version again gives the same document.
- The stateless `render_annotated_docx` has no recorded reviewer. It labels every change "Legal reviewer (not authenticated)", dated from `SOURCE_DATE_EPOCH`.
- In Word, "Accept all" gives the reviewed wording and "Reject all" gives the customer draft. Accepting a tracked change in Word is a different step from "accepted" in the pilot, which means the reviewer took the playbook proposal.
- The names are simulated local roles, not authenticated identities. Selecting an actor is not authentication.
- Tables, Word comments and `w:trackRevisions` are not written. The rehearsal of 2026-10-06 in `examples/pilot/rehearsal-2026-10-06/` predates these labels: each of its documents carries one label and the export time on every change.

## 9. Recovery and troubleshooting

| Situation | Action |
| --- | --- |
| The server or the machine stops mid-session | Restart `serve`. Every saved action is in the store; an action in progress was either committed or not written at all. |
| "stale submission" | Reload, read the current state, decide again. |
| A matter will not leave triage | Read the evidence list on the transition. Correct the cause with `amend_matter`. If it cannot be corrected, the matter owner may decline it with a reason, or the requester may withdraw it. |
| Approval refused after a change | The matter is on a new version. Resume review, obtain the specialist sign-off again, then approve. |
| `approve` refused with `pilot_scope_met` or `listed_documents_checked` | No delivery package could follow the approval, so it is not given (section 4). `pilot_scope_met` names the charter exclusion that an amendment brought the matter under, and `listed_documents_checked` names a listed matter document that was not checked against its recorded hash. Another review does not help. `amend_matter` makes a version without the excluded input or the listed document, which the matter owner or the requester may run, and `resume_review` and the final approval follow. The only other way out is to withdraw the matter. Its requester reads "In review" meanwhile, as for every matter in review. |
| `prepare_delivery` refused | Open "Export eligibility" in the review room; each failing check names its cause. While the matter stays `approved`, its requester reads "In review" and, unless a question to them is open, "No action needed from you.", in the status and in their matter list, and is not told that a package is being prepared (section 7). If another final approver was assigned, the matter owner assigns the earlier approver again. The requester then reads "Approved" again. A comment written, resolved or reopened after the approval cannot be taken back: since 2026-11-30 putting it back into the state it had at the approval does not bring the approval back. A new approver cannot approve from `approved` either. In both cases a reviewer runs `request_revision` on an open comment, the matter owner answers it and runs `submit_revision`, and after `resume_review` and a new final approval `prepare_delivery` passes. Where no comment is open, a reviewer reopens one or writes one first. Since 2026-11-30 `approve` refuses a matter under a pilot scope hold or with an unchecked listed matter document (the row above). A store written before that day can hold a matter that was approved all the same: `no_unresolved_blockers` then names the hold, or `assessment_approved` fails although the matter is approved. A review does not help, because the new approval is refused. Such a matter gets a package only after `amend_matter` makes a version without the excluded input or the listed document, which the matter owner or the requester may run, followed by `resume_review`, a new final approval and `prepare_delivery`. The only other way out is to withdraw it. |
| The room shows "The package prepared earlier is no longer approved" where the link was | The delivery ended after the package was prepared (section 7). If the matter is still open, complete the review, obtain a new final approval and run `prepare_delivery` again. While the matter is still `ready_for_delivery`, its requester reads "In review", in the status and in their matter list; a reviewer starts with `request_revision`. After the new final approval the requester reads "Approved", if a package can be prepared from it (the row above), and "Ready for you" once the new package is prepared. A withdrawn matter stays closed. |
| Event chain fails verification | Stop condition. Preserve the store file, do not continue, inform the pilot lead. |
| A matter view answers "version N of matter X cannot be read from the store", or a requester's matter list shows "Cannot be read" for a matter | The store holds a current version of that matter which the application cannot read. The matter's own view stops with this error for every reader. Its requester's matter list does not stop: it keeps the matter, and the entry carries this error as `requester_status_error` and no `requester_status_label`, because no status is made up for the matter and it is not left out of the list. Every other matter of the list keeps its label and opens as before, and a reviewer's list, which reads no version, is not affected. In the review room that requester reads "Cannot be read" in the entry of the matter, which is none of the six stages and not the pilot state, and reads this error when they open it. A matter whose current version row is missing is shown in the same way, with "matter X has no version N". The room shows "The matter list could not be loaded." only where the list as a whole answers an error, for example when the record of the actor who asks cannot be read. Preserve the store file and inform the pilot lead, as for a chain that fails verification. |
| A matter view answers "a comment on matter X", "a proposed change of version N of matter X" or "the record of an actor who decided on matter X", followed by "cannot be read from the store" | The store holds such a row which the application cannot read. The view stops, and the requester's matter list keeps the matter and shows "Cannot be read" for it, as they do for a version that cannot be read (the row above). For the requester a comment is read in every state, and a proposed change of the current version or the record of an actor who signed off or approved only while the matter is `approved` or `ready_for_delivery`, where the requester's status asks the export gate. The error names the matter and the kind of row, names no reviewer and repeats nothing of the stored text. "the record of actor A cannot be read from the store" names the record of the actor who made the request, of the actor a matter owner names in `assign`, or, to a reviewer, that of an actor assigned to the matter. For an assigned actor who has signed off or approved, a reviewer can read the sentence on an actor who decided instead. Every other stored row answers in the same words: "a finding of version N of matter X", which a reviewer's view reads, "a manifest of matter X", which every view of the matter reads and the package route reads for the package it opens, and "the latest revision request on matter X", which `submit_revision` and a reviewer's view of a matter in `revision_requested` read. `prepare_delivery` and `export_internal_review` read every actor record for the names in the files they write. On one that cannot be read they stop with "the record of actor A cannot be read from the store" and write nothing. Preserve the store file and inform the pilot lead. |
| The room shows "The actors could not be loaded." | The store holds an actor record which the application cannot read. The actor list (`GET /pilot/api/actors`), which the room loads first, stops with "the record of actor A cannot be read from the store". The message names the actor and repeats nothing of the stored text. The room shows it under that heading and loads nothing else: no role can be chosen and no matter is listed. An actor record is installation data, so the list is not given without it and no record is made up. The server still starts on such a store and does not seed the synthetic actors over it. Preserve the store file and inform the pilot lead. |
| "Export eligibility" shows "hold: comment c-001 is named in the records of this matter and is not in the store" | The matter's records name a comment that the store does not hold for it: an event says that the comment was written, or the current version of the matter has the coverage problem the comment was made for. A comment is never deleted, so it was lost. Until 2026-11-30 the store keyed a comment by its id alone, and the first comment on a second matter replaced the comment with the same id on the first. The row stayed with the first matter and held the text of the second. The first matter therefore shows the other matter's comment in place of its own, and the second matter does not show the comment it wrote. Both matters are held, and the second stays held when it writes a new comment under that id. A lost comment cannot be brought back: it is not in the file. No delivery package is prepared for the matter, and a package that was prepared and not yet accepted is no longer offered, because what the lost comment held open is not known. `approve` does not ask the export gate and is not refused for this reason. Preserve the store file and inform the pilot lead. The matter can be withdrawn and opened again as a new matter. |
| A store written before 2026-11-30 is opened | Until then the store keyed a comment by its id alone (schema version 1). Opening it brings it to the new key (schema version 2 in the table `meta`): whichever command opens the store first does it, `serve` included, before it reads a matter. Every stored comment is kept as it is, with its matter, its id, its text and its place in the order. Nothing is repaired: a comment that was replaced under the old key is not in the file. A store with one matter, or whose matters share no comment id, lost nothing; the row on the hold says how a lost comment is recognised. Copy the store file first (the row on back-up). The pilot code from before 2026-11-30 cannot write a comment into a store that was brought over. A final approval given before 2026-11-30 on a matter in which a comment had been reopened no longer counts, because the reviewed state now counts how often a comment was reopened (section 5). Such a matter that is `approved` gets no package from that approval, and one that is `ready_for_delivery` no longer offers its package. The approval has to be given again: a reviewer runs `request_revision` on an open comment, the matter owner answers it and runs `submit_revision`, and `resume_review`, a new final approval and `prepare_delivery` follow. A package that was accepted stays open, and a matter in which no comment was ever reopened is not affected. For a closed matter of this kind, "Export eligibility" lists the reviewer decisions as failed as well, beside the state, which fails for every closed matter. |
| The store must be inspected | It is one SQLite file. Open it read-only. Do not edit it: the gate detects altered documents, decisions and events and will refuse exports. |
| Back-up | Copy the store file and the export folder together while the server is stopped. |

## 10. Verification before a release of the pilot code

```bash
python -m pytest -q
make check
make -C .. check
python -m src.pilot.cli rehearse --db /tmp/pilot-rehearsal/pilot.sqlite3 --out /tmp/pilot-rehearsal/out
```

Then open one `reviewed-document.docx` in Microsoft Word with tracked changes shown, check that each change names its simulated local role and decision time, and open one `customer-package.html` in a browser and in its print preview.
