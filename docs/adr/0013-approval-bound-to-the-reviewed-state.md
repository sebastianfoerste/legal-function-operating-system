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
through a revision request, a new version or, since 2026-12-07, a reopened review, and
each of them cancels the final approval in the decision record.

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
  matter view and matter list all go by the one hash, so they give the same answer.
  Since 2026-12-07 a reviewer reopens the review with `reopen_review`, or requests a
  revision that names an open comment where something has to be revised, and a new final
  approval and a new package follow.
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
- Unchanged: the stored state, the state machine, the export gate's checks, the events,
  `legal-workflow-controls.v1` and every schema.
- Tests, in `supervised-agent/tests/test_pilot_package_standing.py`: both orders for an
  approved matter and for one that is ready for delivery, over the API, with the gate,
  the package route, the requester's view, `delivery` and matter list; the earlier
  approver assigned again; an answer; a comment that was reopened before the approval and
  again after it; the hash of the three scripts where no comment was reopened; the
  earlier recipe against the manifests of the dated rehearsal; and an approval, a package
  and an accepted package of a store written before the change.
  `tests/test_research_docs.py` pins this record, its row in the index and the note in
  ADR 0011.

Note (2026-11-30): a folder that a stored manifest names is never written again. The
owner decided it on 2026-11-25. A delivery manifest is bound to the version and the
reviewed state (Decision 1), and it lists its files with their hashes. `prepare_delivery`
wrote every package of a version into one folder, `<matter>/v<n>/delivery`. A second
package for the same version, after a revision request without a new version, a new final
approval and a new `prepare_delivery`, wrote its files in place of the first. The first
manifest stayed in the store with the hashes of files that were gone, so what the first
approval had been given a package for could no longer be checked.

- **The rule.** The first package of a version keeps that folder, so a matter that is
  delivered once writes what it wrote before. A later package for the same version gets a
  folder of its own beside it, numbered in the order of preparation (`delivery-2`,
  `delivery-3`), and its manifest names that folder. Nothing a stored manifest names is
  overwritten or deleted.
- **What is opened.** The room and the package route open the package that stands from
  the folder its manifest names.
- **Internal review exports** follow the same rule (`internal-review-2`). The three
  scenario scripts export a version at most once per kind, so a fresh rehearsal writes the
  folders of the dated one.
- **The folder is read with the manifest.** The folder a stored manifest names has to be
  a folder of its matter under the export root. It is joined to the export root in one
  place, and `..`, an absolute path and a link are followed first. A manifest that names
  another folder cannot be read: the package route, every view of the matter and the
  rehearsal's integrity check answer the error of a stored row that cannot be read, with
  the problem in the field `folder`, and no file is opened. Until 2026-11-30 the stored
  text was joined as it was, so an edited store could make the route serve a file from
  outside the export root or the package of another matter.
- **The same place refuses an export.** The folder of a new export begins with the
  matter's id, which the API takes as text when a matter is opened. An export for a
  matter whose id is not one folder name is refused, and nothing is written: the id `..`
  leads out of the export root, and for an id with a slash the manifest would name
  another folder than the one the files are in.
- **A new export reads the stored manifests first**, to know which folders are taken. A
  manifest that cannot be read stops `prepare_delivery` and `export_internal_review`
  before anything is written.
- **A store written before 2026-11-30** can hold two manifests that name one folder. Both
  are kept as they are, the next package of that version gets the next number, and the
  integrity check fails for the manifest whose files were replaced.
- **Unchanged.** The fields of a manifest, what a package contains, the export gate, the
  state machine, when a delivery stands, and every schema. The dated rehearsal keeps its
  files.
- **Tests.** `supervised-agent/tests/test_pilot_export_folders.py` holds two and three
  packages for one version, the route while the second stands and after it was accepted,
  the integrity check, the export tree of the three scripts against the dated rehearsal,
  a store with two manifests for one folder, each kind of folder that is refused, and
  internal review exports.

Note (2026-11-30): the id of a matter is asked as text before an export is written. The
note above says that an export for a matter whose id is not one folder name is refused.
As first built on that day, the guard asked the path that the id resolves to. `PM-A/`,
`./PM-A`, `PM-A/.`, `PM-A//` and `x/../PM-A` all resolve to the folder of matter `PM-A`,
which lies directly under the export root, so the guard let them pass. An export for a
matter with such an id was written into the folder of matter `PM-A`, over the files that a
stored manifest of that matter names, and both matters then had a manifest that names
that folder. A review on the same day found it.

- **The guard.** The id itself is asked first: it has to be one folder name, and `.` and
  `..` are none. The export of a matter with another id is refused, and nothing is
  written.
- **Reach.** Until 2026-12-01 the API opened a matter under such an id (the note of that
  day). No route of the API reaches a matter with a slash in its id afterwards, so such
  an export is asked on the service and not over the API.
- **Tests.** `supervised-agent/tests/test_pilot_export_folders.py` holds the five ids.

Note (2026-11-30): what is said of an approval of a store written before that day that
no longer counts. The Consequences say that a final approval given on a matter in which a
comment had been reopened no longer counts, and that a package prepared from it is no
longer offered. Nothing in such a matter has to have changed after the approval. As first
built, the room, the package route and the requester's status named a change all the same
("the matter changed after it was prepared"), and the export gate said that the approval
"predates a later change decision or comment resolution". A review on the same day found
it.

- **What is said now.** For such a matter that is `ready_for_delivery`, the room and the
  package route say "The package prepared earlier is no longer approved as the matter
  stands now." Its requester reads an explanation that begins with that sentence (ADR
  0011, the note of 2026-11-30 on a delivery that ended without a change). The export
  gate says of the approval that it "is bound to the reviewed state as it was computed
  until 2026-11-30, without the count of how often a comment was reopened; it has to be
  given again", also where the matter is `approved` or closed.
- **How it is told apart.** `PilotService._bound_by_the_earlier_recipe` asks whether the
  recipe in use until 2026-11-30 gives the stored hash for the matter as it is, and
  whether no comment was reopened after the event that recorded the approval or the
  package. Both recipes give one hash while no comment was ever reopened, so the hash
  alone does not tell an approval of the earlier recipe from one of today's after which a
  comment was resolved and reopened. That second matter did change, and it is told so:
  the room says that the matter changed after the package was prepared, and the gate that
  the approval predates a later change decision or comment resolution.
- **What does not change.** Which approval counts and which package is offered. The
  earlier recipe is computed to choose a sentence and for nothing else.
- **Corrected in place.** The Consequences said: "Unchanged: the stored state, the state
  machine, the export gate's checks and their wording, the events,
  `legal-workflow-controls.v1` and every schema." The gate has the one new wording named
  here, and its checks are unchanged.
- **Tests.** `supervised-agent/tests/test_pilot_package_standing.py` holds an approval, a
  package and an accepted package as a store written before the change holds them, the
  same package after a later reopening, and an approval of today's recipe after which a
  comment was resolved and reopened. `supervised-agent/tests/test_export_gate.py` holds
  the gate's two wordings.

Note (2026-12-01): a matter is opened only under an id that is one folder name. The owner
decided it on 2026-12-01. The notes of 2026-11-30 refuse an export for a matter whose id
is not one folder name. Such a matter could still be opened: the API took any text as the
id of a new matter, and the matter could then never be exported.

- **The rule.** The id of a new matter is one folder name of 1 to 64 characters, made of
  the letters A to Z and a to z, the digits, the hyphen, the underscore and the dot. It
  begins with a letter or a digit and does not end with a dot. An id that is left out or
  empty is made by the service, as before (`PM-` and eight characters).
- **Why it asks more than one folder name.** The folder has to be the same folder on
  every file system the pilot runs on and its back-up is copied to. A backslash or a
  colon is part of a folder name on one platform and separates folders or drives on
  another. A control character cannot be shown in a report or typed again. A file system
  can store a letter outside A to Z in two forms and take two spellings for one name. A
  dot or a space at the end is dropped by some, so two ids would name one folder. A name
  that begins with a dot is hidden, and one that begins with a hyphen reads as an option
  on a command line. A file system limits the length of a folder name: an id of 300
  characters opened a matter whose export then failed with an error of the operating
  system that nothing caught, and 64 characters are well inside every such limit.
- **Upper and lower case.** An id that differs from the id of a matter in the store only
  in upper and lower case is refused as an id that exists is (422 `invalid_command`).
  Where the file system ignores case the two would share one export folder, and the
  export of one matter would be written over the files a manifest of the other names.
- **One place.** `is_one_folder_name` in `supervised-agent/src/pilot/service.py` is what
  the export guard asks of the id as text. `new_matter_id_problem` beside it asks that
  and the rest of the rule of the id of a new matter. `PilotService.create_matter` is the
  one way a matter is opened: the route of the API, the script runner and the command
  line that runs a script all open a matter through it.
- **The answer.** 400 `pilot_error`, the answer to a request body the route cannot take
  as it is, with a message that says the rule and repeats nothing of the id. It is given
  before the actor is looked up, and nothing is written. A value that is not text is
  answered so too. Until this day a number was stored as text and broke the event chain
  of the new matter, and a list or an object raised an error that nothing caught.
- **A store written before 2026-12-01** keeps a matter it holds under another id. The
  matter is listed, read and worked on as before. The export guard asks what it asked:
  an export for a matter whose id is not one folder name stays refused, and a matter
  whose id is one folder name, though not one a new matter may have, is exported as
  before.
- **Not refused.** A name that only Windows reserves, such as `CON` or `NUL`. The
  runbook runs the pilot from a POSIX shell, where these are ordinary folder names.
- **Corrected in place.** The note of 2026-11-30 on the id said under Reach: "The API
  opens a matter under such an id, as before." It now says that the API did so until
  2026-12-01.
- **Unchanged.** The export guard, the folder of every export, every stored matter, the
  ids of the three scripts and of the room, the state machine and every schema.
- **Tests.** `supervised-agent/tests/test_pilot_matter_ids.py` holds each kind of id that
  is refused, by every way a matter is opened, the ids that are taken, the rule on upper
  and lower case and a store that already holds such a matter.

Note (2026-12-01): a command writes nothing where a stored row it relies on cannot be
read, and a file a manifest lists is one plain file name in the folder of the manifest.
The owner decided both on 2026-12-01. The first note of 2026-11-30 reads the folder with
the manifest and stops the two exports before anything is written. Two things were left.
A command was committed before its answer was read, so `accept_delivery` on a matter
whose stored delivery manifest could not be read recorded the acceptance and closed the
matter, and then answered 422. And the rehearsal's integrity check joined the names a
stored manifest lists to its folder as they were stored, and it and the package route
followed a link inside a package folder to a file outside it.

- **A command is answered before it is committed.** The answer to a command is the matter
  as its actor sees it afterwards. The service reads that view on the connection of the
  command, after its writes and before they are committed. A stored row the view cannot
  read stops the command with the error that names the row, and nothing is written: no
  event, no decision, no revision and no change of state. This holds for every command,
  a withdrawal and a revision request among them. A row that the view of the actor does
  not read stops no command of that actor: a requester withdraws a matter one of whose
  findings cannot be read.
- **The acceptance asks the package as the route does.** `PilotService._standing_manifest`
  is the one place that asks whether the package that is offered can be opened. The route
  asks there before it opens the page and `accept_delivery` before it records the
  acceptance, and both refuse in the same words.
- **The files a manifest lists.** Each is listed by one plain file name in the folder of
  the manifest, with its hash. A list that holds anything else, such as a path, `..` or
  an entry that is no object, is a problem in the field `files`, answered in the words of
  a stored row that cannot be read. The route, the acceptance and the integrity check
  read the list so. A view of the matter opens no file. A reviewer's view passes the list
  on as it is stored, and since 2026-12-08 no view offers a package whose manifest cannot
  be read so (the second note of 2026-12-08).
- **No link out of the folder.** A package page that is a link to a file outside the
  folder of its manifest is answered by the route and the acceptance in the same words,
  and the route serves nothing. The integrity check follows no such link for any file a
  manifest lists, nor for the reviewed document it reads. A link to a file in the same
  folder stays inside it and is followed.
- **The integrity check reports and does not stop.** For a manifest that lists such a
  name or such a link, the check "package files match the stored manifest" fails and its
  detail names the manifest by its number and its folder. A reviewed document that is
  such a link fails the check on the tracked changes in the same way, and so does one
  that is gone, where the check stopped with an error of the operating system until this
  day. A manifest that cannot be read as a whole still stops the check, as before.
- **Unchanged.** What a healthy store answers and writes, the report of a rehearsal whose
  packages are as they were written, the fields of a manifest, the views, when a delivery
  stands, the answer 404 for a package page that is gone, the state machine and every
  schema.
- **Tests.** `supervised-agent/tests/test_pilot_package_files.py` holds each damaged
  manifest for the acceptance, six commands on a matter with a row their answer cannot
  read, the command of an actor who reads no such row, each kind of listed name, a link
  out of the folder and one that stays in it, and a package file that is gone.

Note (2026-12-07): a reviewer can reopen the review of an approved matter directly. The
owner decided it on 2026-12-01, and [ADR 0014](0014-reopen-review.md) records the command,
`reopen_review`. This record ends an approval for good once the state of a comment changed
after it, and it named a revision request as the way to a new one. A revision request has
to name an open comment and sends the matter through `revision_requested`, the matter
owner's answer and `submit_revision`, and `resume_review`. Where nothing has to be
revised, for example after a note was resolved once the approval was given, a reviewer had
to reopen a comment or write one first.

- **The way to a new approval.** A reviewer runs `reopen_review` with a reason, from
  `approved` or from `ready_for_delivery`, and the matter is in `review`. The final
  approval is given there, and `prepare_delivery` follows. No comment has to be open, and
  the matter owner has nothing to answer or submit. A revision request stays the way
  where something has to be revised.
- **What does not change.** Which approval counts, what the reviewed state covers, and
  that a comment's change of state ends an approval for good. `reopen_review` brings no
  approval back. It cancels every final approval of the matter in the decision record, as
  a revision request does, so every way back to a state in which `approve` is open still
  cancels the approvals before it, and the approval that follows is a new one.
- **The package.** A package that was prepared before the reopening stays stored and is
  no longer offered. The room and the package route say "The package prepared earlier is
  no longer approved: the review was reopened after it was prepared." The new package of
  the same version is written into a folder of its own, as the first note of 2026-11-30
  says.
- **Corrected in place.** The Context said: "An approved matter gets there only through a
  revision request or a new version, and each of them cancels the final approval in the
  decision record." The Consequences said: "A reviewer requests a revision that names an
  open comment, the matter owner answers it and submits the revision, and a new final
  approval and a new package follow." Both now name the reopened review. The runbook said
  in section 7 that from a matter that stays `ready_for_delivery` "a reviewer requests a
  revision", and in three rows of section 9 that a reviewer runs or starts with
  `request_revision`. One of those rows added: "Where no comment is open, a reviewer
  reopens one or writes one first." Each of these places now gives `reopen_review` first,
  and all but the row on a store written before 2026-11-30 keep the revision request for a
  matter in which something has to be revised.
- **Tests.** `supervised-agent/tests/test_pilot_reopen_review.py` holds a note resolved
  after the approval, for an approved matter and for one that is ready for delivery, the
  one command that leads to the new approval, and the package line.

Note (2026-12-08): an export writes no file where the view it answers with cannot be read.
The second note of 2026-12-01 records the owner's decision of that day: a command writes
nothing where a stored row it relies on cannot be read. A command whose answer cannot be
read is rolled back, and its rows with it. The files of an export are not rows, and no
rollback takes a file back. An independent review of 2026-12-07 found the case.
`export_internal_review` on a matter in `revision_requested` whose latest revision request
could not be read wrote the three files of a draft into a folder of their own and was then
answered 422. No manifest and no event recorded the files.

- **The exports read their answer first.** `prepare_delivery` and `export_internal_review`
  read the view of their actor once they are allowed and before they write a file
  (`PilotService._read_the_answer_before_a_file_is_written`). A stored row that view
  cannot read is answered with the error that names it, and no file and no folder is
  written.
- **The same rows.** The view read before the export is the one of the matter as it is
  then. The view read afterwards, which is the answer, reads the same stored rows and the
  two the export wrote, its manifest and its event.
- **A store that holds such a folder.** No manifest names the folder that was left. The
  next export of that kind for the version is written into it.
- **Unchanged.** What a healthy store answers and writes, the refusals of an export that
  is not allowed, which are answered before the view is read, the fields of a manifest and
  every schema.
- **Tests.** `supervised-agent/tests/test_pilot_package_files.py` exports a draft as each
  of the three reviewers over a revision request that cannot be read, runs both exports
  under a view that cannot be read, and compares the store and the export folder before
  and after.

Note (2026-12-08): no view offers a package that the package route refuses to open. The
second note of 2026-12-01 has the route and `accept_delivery` ask in one place whether the
package that is offered can be opened. Both answer a manifest that lists a file by
something that is not one plain file name, and a package page that is a link out of its
folder, as a manifest that cannot be read. A view of the matter did not ask there. It went
by the delivery alone, so every view said of such a package that it may be opened, and the
requester of a matter in `ready_for_delivery` read "Ready for you" and "Accept delivery."
while the route and the acceptance answered 422. An independent review of 2026-12-07 found
it.

- **Every view asks there too.** `PilotService._read_for_view`, which every view of a
  matter and the requester's matter list go through, asks
  `PilotService._standing_manifest` before it offers the package of a delivery that
  stands.
- **A reviewer's view still answers.** Its `package` says that the package may not be
  opened and gives the message of the route as the reason, and the room shows that message
  where the link was. Its `manifests` lists the manifest as it is stored.
- **The requester's view is answered the message**, 422 `invalid_command`, because it
  would hand that manifest on as `delivery` and tell the requester to accept. The
  requester's matter list keeps the matter and carries the message in place of a label, as
  for every row of a matter that cannot be read.
- **Once that delivery has ended** the manifest is a stored record that no view asks to
  open. A reviewer can reopen the review from the room. The requester's view then answers
  again, and a new final approval and `prepare_delivery` write a new package into a folder
  of its own.
- **A package that was accepted** is asked in the same way. A closed matter takes no
  command.
- **Corrected in place.** The second note of 2026-12-01 said: "A view of the matter opens
  no file and passes the list on as it is stored." It now says that a view opens no file,
  that a reviewer's view passes the list on as it is stored, and that no view offers a
  package whose manifest cannot be read so. The changelog entry of that change, the
  runbook and the API guide said the same and are corrected in the same way.
- **Unchanged.** What a healthy store answers, when a delivery stands, the answers of the
  route and of `accept_delivery`, the integrity check, which reports and does not stop,
  the answer 404 for a package page that is gone, and every schema.
- **Tests.** `supervised-agent/tests/test_pilot_package_files.py` asks every view and the
  requester's list for each kind of listed name and for a link out of the folder, reopens
  the review of such a matter up to a new package that is accepted, and changes the
  manifest of an accepted delivery.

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
