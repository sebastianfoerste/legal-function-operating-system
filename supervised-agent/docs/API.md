# API Reference: LegalOps Agent MCP Tools

The repository exposes a local MCP-style surface through `src/mcp_tools.py` and
the runtime canary. Tool calls are designed for synthetic or approved local
matter data only.

## Global safety limits

- No client, candidate, privileged, confidential or personal data.
- No external delivery or publication.
- No legal advice or filing-ready output.
- Export remains blocked until a documented human decision is applied.
- `client:`, `candidate:`, `privileged:` and `confidential:` source prefixes
  are blocker findings.
- Public references are classified locally; the tool does not fetch external
  source text.

## `legal.matter.assess`

Purpose: validate a `MatterIntake`, generate deterministic findings, source
checks, reviewer routing, controls and audit events.

Input schema: `MatterIntake.model_json_schema()`.

Output schema: `LegalOpsAssessment.model_json_schema()`.

Example call:

```json
{
  "name": "legal.matter.assess",
  "arguments": {
    "title": "SaaS MSA deviation review",
    "requester": "Revenue Operations",
    "business_unit": "Enterprise Sales",
    "matter_type": "contract",
    "jurisdiction": "EU and United States",
    "summary": "Synthetic MSA deviation with higher liability cap and audit rights.",
    "urgency": "high",
    "source_refs": ["synthetic:saas-msa-deviation-example"]
  }
}
```

### Matter documents

An intake may name the matter it belongs to and reference its documents in place.
All three fields are optional, and an intake without them serialises exactly as
before, so its assessment id is unchanged.

| Field | Meaning |
|---|---|
| `matter_id`, `round_id` | The matter and the point in its history this intake describes |
| `documents[].document_id`, `.kind`, `.title` | Identity of one document; `kind` is free, for example `contract` or `playbook` |
| `documents[].path` | Relative to a documents root given at run time. Absolute paths and `..` are refused |
| `documents[].sha256` | Hash of the exact version the intake refers to |
| `documents[].source_ref` | Source-boundary reference, checked like `source_refs` |
| `documents[].introduced_in` | Optional. The round in which the document entered the matter |

The assessment returns one `document_verifications` record per document, with status
`verified`, `mismatch`, `missing`, `refused` (the path leaves the root) or
`not_checked`. MCP tools take no documents root, so through them every document is
`not_checked`. A `mismatch`, `missing` or `refused` document is a blocker finding. An
assessment whose documents are not all `verified` cannot reach `export_allowed`, even
after approval. The command line checks hashes with `python -m src.cli --documents-root <dir>`.

Audit events may carry a `details` object. It enters the event hash only when present,
so chains written before it existed verify unchanged.

## `legal.review.decide`

Purpose: apply a human review decision to an assessment.

Input schema: object with `assessment` (`LegalOpsAssessment`) and `decision`
(`ReviewDecision`).

Output schema: `LegalOpsAssessment.model_json_schema()`.

Safety limit: an approval note is mandatory. Export is still blocked if blocker
findings remain.

Example call:

```json
{
  "name": "legal.review.decide",
  "arguments": {
    "assessment": "<LegalOpsAssessment JSON>",
    "decision": {
      "reviewer": "General Counsel",
      "state": "approved",
      "note": "Approved after review of the synthetic matter facts and controls."
    }
  }
}
```

## `legal.review.packet`

Purpose: render a markdown review packet from an assessment.

Input schema: `LegalOpsAssessment.model_json_schema()`.

Output schema:

```json
{
  "type": "object",
  "properties": {
    "markdown": { "type": "string" }
  },
  "required": ["markdown"]
}
```

Safety limit: packets are reviewer drafts. They are not legal advice and do not
override the export gate.

## `legal.review.packet.run`

Purpose: assess a `MatterIntake` and return one source-verified runner payload
with risk triage, safe source manifest, policy envelope, review state and
Markdown packet.

Input schema: `MatterIntake.model_json_schema()`.

Output schema: `SourceVerifiedReviewPacketRun.model_json_schema()`.

Safety limits:

1. The runner has no external effects.
2. External delivery, publication, filing and outreach remain blocked.
3. Blocked sensitive source identifiers are redacted inside the runner payload.
4. The Markdown packet remains a draft for human review.

## `legal.review.trust_cockpit`

Purpose: assess a `MatterIntake` and return a reviewer-facing trust cockpit
with decision state, source boundary, review gate, customer commitments, local
artifact evidence fields and next actions.

Input schema: `MatterIntake.model_json_schema()`.

Output schema: `LegalOpsTrustCockpit.model_json_schema()`.

Safety limits:

1. The cockpit has no external effects.
2. External delivery, publication, filing and outreach remain blocked.
3. Blocked sensitive source identifiers are redacted inside source and commitment fields.
4. The output is a reviewer evidence surface for local evaluation.

Example call:

```json
{
  "name": "legal.review.trust_cockpit",
  "arguments": {
    "title": "SaaS MSA deviation review",
    "requester": "Revenue Operations",
    "business_unit": "Enterprise Sales",
    "matter_type": "contract",
    "jurisdiction": "EU and United States",
    "summary": "Synthetic MSA deviation with higher liability cap and audit rights.",
    "urgency": "high",
    "source_refs": ["synthetic:saas-msa-deviation-example"]
  }
}
```

## `legal.audit.verify`

Purpose: verify the tamper-evident hash chain on an assessment's audit trail.

Input schema: `LegalOpsAssessment.model_json_schema()`.

Output schema: `AuditChainVerification.model_json_schema()`.

Safety limits:

1. The tool only recomputes hashes over the supplied assessment; it has no external effects.
2. A broken or empty chain reports `verified: false` with a `reason` and `broken_at_seq`.
3. The same check runs inside the export gate: an assessment cannot carry `export_allowed: true` over an unverified chain.

Example call:

```json
{
  "name": "legal.audit.verify",
  "arguments": "<LegalOpsAssessment JSON>"
}
```

## `legal.sources.verify`

Purpose: classify source references without fetching external content.

Input schema:

```json
{
  "type": "object",
  "properties": {
    "source_refs": {
      "type": "array",
      "items": { "type": "string" }
    }
  },
  "required": ["source_refs"]
}
```

Output schema: object containing `source_verifications` and
`public_regulatory_domains`.

Example call:

```json
{
  "name": "legal.sources.verify",
  "arguments": {
    "source_refs": [
      "synthetic:dpa-review-example",
      "public:https://www.esma.europa.eu/",
      "privileged:board-advice"
    ]
  }
}
```

## `legal.sources.list`

Purpose: show the public demo boundary.

Input schema: empty object.

Output schema:

```json
{
  "type": "object",
  "properties": {
    "allowed_sources": { "type": "array", "items": { "type": "string" } },
    "blocked_sources": { "type": "array", "items": { "type": "string" } },
    "external_processing": { "type": "string" }
  },
  "required": ["allowed_sources", "blocked_sources", "external_processing"]
}
```

## Pilot review-room API

Served by `runtime_agent/app.py` under `/pilot` on `127.0.0.1`. Every data route needs the
`X-Pilot-Actor` header naming a registered synthetic actor. The header selects a simulated
local role. It is not authentication; see `docs/pilot/IDENTITY_CONTROLS.md`. A request
whose `Origin` header is not this server's own is refused: the header, when sent, must be
`http://` with the host and port of the `Host` header. Browsers send it on every POST and
every CORS-mode fetch, but not on a GET navigation or an image or script load, so such a
GET from another origin is still answered. That origin can neither read nor embed the response
(same-origin policy, `Cross-Origin-Resource-Policy`, no framing), and a data route also
needs `X-Pilot-Actor`.

| Method and path | Purpose |
| --- | --- |
| `GET /pilot` | The review room page |
| `GET /pilot/api/actors` | Synthetic actors, onboarding tasks and scenario fixtures |
| `GET /pilot/api/matters` | Matters the actor is assigned to, plus the unclaimed triage queue for matter owners |
| `POST /pilot/api/matters` | Open a matter from `{"scenario_id"}` or from `{"intake", "document_name", "document_base64"}` |
| `GET /pilot/api/matters/{id}` | The matter as that role may see it |
| `GET /pilot/api/matters/{id}/history` | Versions, events and chain verification |
| `GET /pilot/api/matters/{id}/package` | The approved customer package, while its delivery stands |
| `POST /pilot/api/matters/{id}/commands` | `{"command", "expected_revision", "args", "effort_minutes"}` |

`POST /pilot/api/matters` takes an optional `matter_id`. Where it is left out or empty,
the service makes the id (`PM-` and eight characters). An id that is given has to be one
folder name, because the exports of the matter are written into the folder by that name
under the export root: 1 to 64 characters from the letters A to Z and a to z, the digits,
the hyphen, the underscore and the dot, beginning with a letter or a digit and not ending
with a dot. Any other id is answered 400 `pilot_error` with a message that says this rule
and repeats nothing of the id, before the actor is looked up, and no matter is opened:
`..`, an id with a slash, a backslash, a colon, a space, a control character or a letter
outside A to Z, an id of more than 64 characters, and a value that is not text. An id that
differs from the id of a matter in the store only in upper and lower case is answered 422
`invalid_command`, as an id that exists is: the two would share one export folder where
the file system ignores case. A store written before 2026-12-01 can hold a matter under
another id. It keeps the matter, and an export for a matter whose id is not one folder
name stays refused.

The package is served only while its delivery stands: the matter is `ready_for_delivery`
and the evidence `delivery_manifest_current` passes, or the matter is `closed` with the
outcome `delivered_locally_and_accepted`. A withdrawal, a revision request, a reopened
review, a new version, a comment written, resolved or reopened after the package was
prepared (any change to the state of a comment) or another final approver assigned in
place of the one who approved ends the delivery. The route then answers 403
`permission_denied` with a sentence that says why, and the stored manifest and its files
are kept. In three cases nothing has to have changed in the matter after the package was
prepared, and the sentence names no cause: a package of a store written before 2026-11-30
whose approval has to be given again, a matter that is held because the store lost one of
its comments while its reviewed state is the one the package was prepared on, and a matter
whose document was not read, which until 2026-12-31 did not hold a package. It then reads "The package prepared earlier is no longer approved as the matter stands
now.", and the explanation in `requester_status` begins with it. A change to the state of
a comment ends the delivery for good: the reviewed
state also counts how often a comment was reopened, so a comment put back into the state
it had does not bring the delivery back, and a new final approval and a new
`prepare_delivery` are needed. The earlier approver assigned again is the one step that
brings a delivery back, where it ended because another approver was assigned. The matter
view (`GET /pilot/api/matters/{id}`) carries the same answer for both
kinds of reader as `package`: `{"may_open": true, "reason": null}` while the package may
be opened, `{"may_open": false, "reason": null}` when none was ever prepared, and
`{"may_open": false, "reason": "<sentence>"}` when one was prepared and its delivery has
ended. The review room shows the link or the sentence from that field, and offers the
requester "Accept delivery" only while `may_open` is true. The requester's
`requester_status` goes by the same answer: a matter that is `ready_for_delivery` while
`may_open` is false has the stage `in_review` and, unless a question to the requester is
open, the next step "No action needed from you.", not `ready` and "Accept delivery.". If
the delivery stands but its
`customer-package.html` is missing from the export folder, the route answers 404
`not_found` and names the missing file. A package whose stored manifest lists a file by
something that is not one plain file name, or whose page is a link out of its folder, is
not offered either: the paragraph above the table of answers says what the route and each
view answer.

The route opens the file from the folder the manifest of that delivery names. The first
package of a version is in `<matter>/v<n>/delivery`. A later package for the same version
has a folder of its own beside it (`delivery-2`, then `delivery-3`), so an earlier package
of the version is never written over, and the route serves the one that stands. A folder
that a stored manifest names has to be a folder of its matter under the export root. A
manifest that names another folder, outside the export root or of another matter, is
answered 422 `invalid_command` as a manifest that cannot be read, with the problem in the
field `folder`, by the package route and by every view of the matter, and no file is
served.

`requester_status` also goes by whether a package can be prepared. A matter that is
`approved` while `prepare_delivery` would be refused has the stage `in_review` and the
label "In review", not `approved` and "Approved". Its explanation is "The review was
approved, but a package for the customer cannot be prepared from that approval as the
matter stands now. Legal has to work on the matter again before a package is ready for
you." and, unless a question to the requester is open, its next step is "No action needed
from you.". The service asks the evidence that transition needs (`export_gate_passes`)
once, for the requester's view and for their matter list. The explanation names no cause,
and the requester's view carries none of the gate's checks or reasons. A reviewer's view
is unchanged: it lists `prepare_delivery` under `allowed` with that evidence, and the
gate's checks under `eligibility`. An approval that ended because a comment was resolved
or reopened after it stays ended whatever state the comment is put into afterwards, so
such a matter keeps the stage `in_review` until a new final approval is given.

`approve` answers 409 `transition_blocked` for a matter from whose approval no package
could be prepared. Since 2026-11-30 its evidence includes `pilot_scope_met` and
`listed_documents_checked`. The first fails while a pilot scope hold applies, with the
charter exclusion as its `detail`. The second fails while the intake lists a matter
document that was not checked against its recorded hash, and its `detail` names the
document. A reviewer's view lists both under `allowed`, in the evidence of `approve`,
before the command is sent. A store written before that day can hold a matter that was
approved in such a case. It stays `approved`, with the stage `in_review` for its
requester, until it is amended, sent back with `request_revision` or withdrawn.

`complete_triage` answers 409 `transition_blocked` for a matter that lists a matter
document (`documents` in the `matter` of the intake). Since 2026-12-07 a listed matter
document is a charter exclusion of the pilot, which is given no folder to check such a
document in. A reviewer's view carries the exclusion in `version.scope_exclusions`, and
`pilot_scope_met` fails with it as its `detail`: "a listed matter document is outside the
pilot, which does not check listed documents". `decline` and `withdraw` close such a
matter, and `amend_matter` with `{"matter_fields": {"documents": []}}` makes a version
that lists none. A matter amended after triage to list a document moves to `revised`, and
`approve` then fails both `pilot_scope_met` and `listed_documents_checked`. A version
built before that day stores no exclusion for a document it lists. Since 2026-12-08 the
exclusion is asked of the intake of such a version as well, so `version.scope_exclusions`
carries it and `complete_triage` and `approve` refuse that matter too. The owner decided
the change on 2026-12-01.

`reopen_review` takes `{"reason"}` and moves a matter from `approved` or from
`ready_for_delivery` to `review`. It exists since 2026-12-07; the owner decided it on
2026-12-01. It is open to the matter owner, a specialist reviewer and the final approver
of the matter, whether or not the approval still counts. The reason needs at least 20
visible characters: a shorter one is answered 409 `transition_blocked` with the evidence
`reopening_reason_recorded`, and a command without `reason` 422 `invalid_command`. Since
2026-12-08 the count leaves out the characters nobody can read as well: a control
character other than tab, line feed and carriage return, a blank Braille pattern (U+2800),
an object replacement character (U+FFFC) and a private-use code point. The same count is
asked of the reasons of `decline`, `mark_duplicate`, `withdraw` and `snooze`, of the
question of a snooze and the answer to it, and of a clarification question of
`decide_change`; section 4 of the runbook has the code points. The
command cancels every final approval of the matter in the decision record, with
"review reopened by" and the actor as `invalidated_reason`. It leaves the specialist
sign-offs, and it records a review decision on the assessment, whose `review_state` is
then `needs_review`. It writes one event, `review_reopened`, and no version, comment or
assignment. A package that was prepared is no longer offered: `package` is
`{"may_open": false, "reason": "The package prepared earlier is no longer approved: the
review was reopened after it was prepared."}`, and the package route answers 403 with
that sentence. The requester's `requester_status` has the stage `in_review` and does not
carry the reason. From `review` the existing commands apply, and `approve` and
`prepare_delivery` give a new approval and a new package. In every other state the
command is answered 409 `transition_blocked` to an actor who is on the matter, its
requester included. An actor who is not on the matter is answered 403 `permission_denied`
in every state, and so is the requester in `approved` and `ready_for_delivery`.

`package` is the answer to whether a package may be opened. The lists of manifests in the
matter view do not say it. In a requester's view, `delivery` holds the manifest of the
package that may be opened now and nothing else: one manifest while `package.may_open` is
true, and an empty list when no package was prepared or its delivery has ended. An earlier
package of the same matter is not listed. A reviewer's view has no `delivery`. Its
`manifests` holds every manifest stored for the matter, internal review drafts and
packages whose delivery has ended included, as the record of what was written.

`GET /pilot/api/matters` gives each matter as `matter_id`, `title`, `state`,
`current_version`, `revision` and `closed_outcome`. `state` is the pilot state, for every
role. For a business requester each entry also carries `requester_status_label`, the
`label` of the `requester_status` in their view of that matter, for example "In review"
for a matter that is `ready_for_delivery` after its delivery ended and "Closed: withdrawn
without delivery" for a withdrawn one. The service puts both together in one place, so
the list and the view cannot differ. The review room shows a requester that label in the
list and every other role the pilot state. No other role's entry has the key. The label is
built from the stored rows of the matter, the current version first. If the store holds a
current version that cannot be read, that matter's own view answers 422 `invalid_command`
and "version N of matter X cannot be read from the store". A requester's list still
answers 200 and keeps the matter. The entry of that matter has no
`requester_status_label`. It carries `requester_status_error` instead, the message of that
view, so no label is made up for the matter and the matter is not left out. Every other
entry keeps its label. The same holds for a matter whose current version row is missing,
with the view's message "matter X has no version N". The review room shows "Cannot be
read" in the pill of such an entry, which is none of the six stages and never the pilot
state, and the error of the view when the entry is opened. A fault that is not one
matter's still stops the list: an unknown actor, or the record of the actor who asks when
it cannot be read. The review room then shows "The matter list could not be loaded." and
the server's message where the list was. It says "No matter is visible to this role." only
for a list that loaded and is empty.

The status also reads the matter's comments and its manifests, in every state, and it asks
the export gate while the matter is `approved` or `ready_for_delivery`. The gate reads the
proposed changes of the current version and the records of the actors who signed off or
approved. If one of these rows cannot be read, the requester's view answers, and their
list carries in the entry of the matter, "a comment on matter X", "a proposed change of
version N of matter X", "the record of an actor who decided on matter X" or "a manifest of
matter X", followed by "cannot be read from the store". The message
names the matter and the kind of row, says how many problems the stored text has and in
which field the first one is, and repeats nothing of that text; the third names no actor. A
request whose own actor record cannot be read answers "the record of actor A cannot be read
from the store". The same message names the actor a matter owner names in `assign` and, to
a reviewer, an actor assigned to the matter. For an assigned actor who has signed off or
approved, a reviewer can be answered with the message on an actor who decided instead.

Every other stored row the pilot reads answers in the same words, and none answers with
the validation library's own message or a JSON decoder's. A finding of the current
version, which no requester's view reads, is named "a finding of version N of matter X". A
stored manifest is named "a manifest of matter X": every view of the matter reads every
manifest of it, and the package route reads the manifest of the package it opens. A
manifest is read at its top level: each field the application writes has to be there with
its JSON type, and a key the application does not write is not passed on. The stored
revision request, which `submit_revision` and a reviewer's view of a matter in
`revision_requested` read, is named "the latest revision request on matter X". Where every
actor record is read at once, the message names the record that cannot be read, "the
record of actor A". `GET /pilot/api/actors` stops with it and gives no actors, because an
actor record is installation data and the fault must be seen. The review room then shows
"The actors could not be loaded." and that message, and loads nothing else.
`prepare_delivery` and `export_internal_review`, which read every actor record for the
names in the files they write, stop with it too and write nothing; for the record of an
actor who signed off or approved they are answered with the message on an actor who
decided, which the gate gives first. Both commands also read every stored manifest of the
matter, for the folders that are taken, and stop on one that cannot be read before they
write anything.

A command writes nothing where a stored row it relies on cannot be read. The answer to a
command is the matter as its actor sees it afterwards, and the service reads that view
before the command is committed. A row the view cannot read stops the command with the 422
`invalid_command` of that row, and no event, decision or revision is written and no state
changes. Until 2026-12-01 the command was committed first and the caller was then answered
the error: an acceptance or a withdrawal closed the matter all the same.
`prepare_delivery` and `export_internal_review` write files, which a command that is
stopped does not take back, so they read that view once before they write a file, and no
file is written either. Until 2026-12-08 `export_internal_review` on a matter in
`revision_requested` whose latest revision request could not be read wrote the files of a
draft before it was answered the error. A row that the view of the actor does not read,
such as a finding for a requester, stops no command of that actor. `accept_delivery` also
asks the package as the package route does, before it records the acceptance. The route
and that command read the files the manifest of the package lists: each has to be listed
by one plain file name with its hash, and the package page must not be a link that leads
out of the folder of the manifest. Otherwise both answer 422 `invalid_command`, "a
manifest of matter X cannot be read from the store" with the problem in the field `files`,
the route serves nothing and the acceptance is not recorded. Since 2026-12-08 no view
offers such a package either. A reviewer's view of the matter still answers: its `package`
is `{"may_open": false, "reason": "<that message>"}`, and its `manifests` lists the
manifest as it is stored. The requester's view is answered the same 422, and the
requester's list keeps the matter and carries the message as `requester_status_error`.
Until that day every view said `"may_open": true` for such a package, and the requester of
a matter in `ready_for_delivery` read "Ready for you" and "Accept delivery." A view opens
no file.

Answers to a refused request or command:

| Status | `error` | Meaning |
| --- | --- | --- |
| 400 | `pilot_error` | A request body the route cannot take as it is: a command whose `command` is not text, whose `expected_revision` is not an integer (`true` and `false` are not integers here) or whose `args` is not an object (a command without arguments may leave `args` out or send `null`); a matter opened with an unknown `scenario_id`, with `facts` that do not map required fact names to text, with a `document_base64` that is not base64, or with a `matter_id` that is not one a new matter may have; or a presence check-in whose `revision` is not an integer from 0 to the matter's current revision. A command is answered so before the actor is looked up, and nothing is written |
| 401 | `actor_required` | No actor header |
| 403 | `host_not_allowed` | The `Host` header is not this server |
| 403 | `origin_not_allowed` | The `Origin` header names another origin |
| 403 | `permission_denied` | Unknown actor, wrong role, not assigned to the matter, or no approved package may be opened |
| 404 | `not_found` | Unknown route, matter, version, comment or change, or the package file of a delivery that stands is missing |
| 409 | `stale_submission` | The matter changed; `current_revision` is returned |
| 409 | `transition_blocked` | Evidence is missing; `evidence` lists each item |
| 409 | `export_blocked` | The export gate refused; `checks` lists each condition |
| 422 | `invalid_command` | Unknown command or invalid arguments, or a stored row that cannot be read. For such a row the message says what the row is, naming the matter, or the actor for an actor record, says how many problems the stored text has and in which field the first one is, and repeats nothing of the stored text |

The server refuses a POST that it cannot read before the pilot API sees it, with `error`
alone: 415 `unsupported_media_type` unless the content type is `application/json`, 400
`invalid_content_length`, 413 `payload_too_large` for a body above 1 MiB, and 400
`invalid_json` for a body that is not a JSON object.
That includes a body with a whole number of more than 4,300 digits and one nested too deeply to
be read.

An argument of another JSON type than the command needs is answered 422 `invalid_command` with
the type it has to be, for example `facts must be an object of texts`, and so is a body with half
of a character (an unpaired surrogate) in any text. `source_support_confirmed` has to be `true` or
`false`. Nothing is written. Only `reopen_review` counts a reason that is no text as no reason.

The fact `signature_target_date` is a date written as `2026-10-15`. Any other text is refused
with `invalid_command` where a matter is opened and where the date is changed. It may be
empty until the request is submitted.

`effort_minutes` is recorded with the event of a command, and with the event of a matter
that is opened, where it is an integer from 0 to 1440. Any other value is left out and the
request is served without it, `true` and `false` among them, which are not integers here
either. Scripted fixture timestamps cannot be set through this API.

## `document.change-set.v2`

`document.change-set.v1` carried an `exportAllowed` flag that became true once every change
was decided. Version 2 removes it. The change set records `assessment_id`,
`allChangesDecided` and `coverageProblems`; whether an export is allowed is answered only by
`src/export_gate.py`. `render_annotated_docx` takes the parent assessment as a required
keyword argument.
