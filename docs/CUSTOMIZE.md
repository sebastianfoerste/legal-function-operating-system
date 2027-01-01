# Make the rules your own

The value bands, queues, service levels and approval thresholds are not Python
constants any more. They live in a policy file, a small JSON document that a
legal-ops lead can read, change and keep under version control:

- `legal-function-os init` writes one from a short interview.
- `--policy policy.json` applies it to every command that reads requests.

Without `--policy`, the bundled default policy applies
([`src/legal_function_os/data/default_policy.json`](../src/legal_function_os/data/default_policy.json)).
It holds exactly the values the rules shipped with. Those values are illustrative
guardrails for synthetic requests, not a recommendation. The thresholds you set
are your legal team's judgement.

## In five minutes

```bash
legal-function-os init                                     # answer the questions, writes policy.json
legal-function-os validate --policy policy.json --input requests.csv
legal-function-os triage --policy policy.json --input requests.csv
legal-function-os board-pack --policy policy.json --input requests.csv --out reports
```

Each question shows the current answer in brackets, and Enter keeps it. Pressing
Enter throughout writes the default values under your team's name, and
`init --defaults` does that without asking. `init` will not overwrite an existing
file unless you pass `--force`. The interview asks for:

1. The team or company name, shown when the policy is applied.
2. Your value bands, lowest first (default `none, <50k, 50k-250k, 250k-1m, >1m`).
3. The band from which the Legal Ops Lead signs off.
4. The band from which General Counsel signs off. Requests from this band are at
   least medium risk, and General Counsel also signs off on every high-risk request.
5. The band from which a request is high risk and needs a board note and a
   board-awareness escalation.
6. The band from which a dispute is high risk, flagged for board attention and sent
   to external litigation counsel.
7. Changes to the routing table, written as `type=Queue` (a new type adds a row,
   `type=` removes one).
8. The queue for a request whose type is not in the table.
9. The queue for any request with a non-EEA data transfer.
10. to 13. Response hours and resolution days for each priority, P1 to P4.

Answers are checked as you give them. A band you did not list, an approval tier
below the one before it, or a service level that is not a whole number is asked
again.

## What a policy controls

The file format is published as
[`contracts/legal-function-policy.v1.schema.json`](../contracts/legal-function-policy.v1.schema.json)
(JSON Schema 2020-12).

| Key | Default | What it drives |
| --- | --- | --- |
| `name`, `description` | Default illustrative policy | The name is shown when the policy is applied and in the outputs that give the [policy digest](#sign-off-and-the-policy-digest); `policy show` prints both |
| `value_bands` | `none`, `<50k`, `50k-250k`, `250k-1m`, `>1m` | The values a request's `value_band` may take, lowest first. A request without one is in the first band |
| `routing.by_type` | 10 request types (see [Request types and queues](INPUT_FORMAT.md#request-types-and-queues)) | The queue that owns each request type. A type not in the table is flagged for manual triage |
| `routing.unknown_type` | `General` | The queue for a missing or unknown type |
| `routing.non_eea_transfer` | `Privacy` | The queue for any request with a non-EEA transfer, whatever its type |
| `sla.P1_blocker` … `sla.P4_low` | 4h/1d, 8h/3d, 16h/5d, 40h/10d | Business hours to respond and business days to resolve, by priority |
| `approval.legal_ops_lead_from` | `50k-250k` | Legal Ops Lead joins the approval chain from this band |
| `approval.general_counsel_from` | `250k-1m` | General Counsel joins from this band (and on every high-risk request) |
| `approval.board_note_from` | `>1m` | A board note is required from this band |
| `risk.high_from` | `>1m` | A request at or above this band is high risk |
| `risk.medium_from` | `250k-1m` | A request at or above this band is at least medium risk |
| `risk.dispute_high_from` | `250k-1m` | A dispute at or above this band is high risk |
| `risk.elevated_types` | `corporate`, `fundraising`, `ai_governance` | Request types that are at least medium risk |
| `external_counsel.dispute_from` | `250k-1m` | A dispute at or above this band goes to external litigation counsel |
| `escalation.board_awareness_from` | `>1m` | A request at or above this band is escalated to the board's awareness list |
| `escalation.dispute_board_attention_from` | `250k-1m` | A dispute at or above this band is flagged for board attention |

The three `risk` thresholds and `escalation.board_awareness_from` also carry the
sentence a decision gives when they apply (`reason` or `message`), for example
`"Value over EUR 1 million."`. These sentences appear in the rationale and the
escalations, so change them together with the band. `init` writes them for you.

A policy changes numbers and names, not the shape of the rules. The following stay
in code, where the tests pin them:

- The fixed risk signals: personal data sent outside the EEA and uncapped
  liability are always high risk, and personal data is at least medium risk.
- How urgency and risk give the priority
  ([Urgency and priority](INPUT_FORMAT.md#urgency-and-priority)).
- The approval roles and their order: Reviewer, Legal Ops Lead, General Counsel,
  Board note. The chain always starts with a human reviewer.
- External corporate counsel for `corporate` and `fundraising` requests, and a
  cross-border AI/privacy specialist for `ai_governance` with a non-EEA transfer.
- The escalations for a missed SLA, a high-risk blocker and an active dispute.

`legal-function-os policy show` lists them with the values of your policy. They carry a
version number, which goes up when one of them changes.

## Sign-off and the policy digest

`legal-function-os policy show --policy policy.json` prints everything the policy decides in
one table: who signs off from which value, what sets the risk and the priority, the service
levels, the routing table, the referrals, the escalations, and the rules that stay in code.
[`examples/decision-table.md`](../examples/decision-table.md) shows the default policy. Give
it to the person who approves your thresholds.

The table prints each name of the policy as the rules match it. A text that would not read as
itself is put in quotation marks with the character spelled out as an escape: white space at
either end, a run of white space, a tab, a line break or any other white space than a plain
space, a control character or an invisible one. The type `dispute` with a space behind it is
another type than `dispute`, and the table shows it as `"dispute\u0020"`. What a Markdown
renderer would take for markup gets a backslash: a queue named `<open>` prints as `\<open>` and
shows as `<open>` on the rendered page. The report of `validate --coverage` does the same.
The JSON of both holds every text exactly.

The table carries the policy digest, a SHA-256 over every value the policy sets. The same
digest is printed by `triage`, `board-pack` and `validate --coverage`, so an output can be
traced to the thresholds that were approved. Any change to a value, a queue name or a
sentence gives another digest. The order of the keys, the layout of the file, `$schema` and
your own `x_` and `_` keys do not. The exception is `routing.by_type`: every key there is a
request type, also one that starts with `x_` or `_`, so a note there would become a route and
change the digest. The person who signs off can record it at the top level of the file:

```json
"x_approved_by": "Kim Example, 2026-12-01, policy digest f4a1617d0d02…"
```

Nothing checks such a note. The same digest shows that the values are the ones the note was
written for, and another one that they differ. Anyone who can edit the file can write a note.
[ADR 0016](adr/0016-digests-and-share-approvals.md) defines the digest.

## Which outcomes a policy can reach

`legal-function-os validate --policy policy.json --coverage` decides every combination of
request type, value band, personal data, non-EEA transfer, uncapped liability, missed SLA
and urgency under the policy (3,520 for the default one) and lists each queue, approval
tier, referral and escalation that none of them reaches. The default policy reaches all of
them. With the `dispute` row removed from the routing table, it reports:

```text
## Not reached: 2 of 17 outcomes

- External counsel "External: litigation counsel": It needs a request of type "dispute", which the routing table does not have. The rules still give it to a request that names the type. That request goes to the queue "General" for unknown types, unless it has a non-EEA transfer, and is flagged for manual triage.
- Escalation "Active dispute: notify General Counsel.": It needs a request of type "dispute", which the routing table does not have. The rules still give it to a request that names the type. That request goes to the queue "General" for unknown types, unless it has a non-EEA transfer, and is flagged for manual triage.
```

The request types are the ones of the routing table and one that is not in it, so "not
reached" means that no request of a type you listed gets there. An outcome that is not
reached can be what you want: a team without corporate work needs no corporate counsel. It
is reported and does not fail the run. Without `--input` only the policy is checked.

## How a policy is checked

A policy is checked in full before anything is decided or written. Every problem is
reported with its place in the file, and the run stops with exit status 2:

```text
error: policy.json: approval.general_counsel_from: '250k-1M' is not one of the value bands (did you mean '250k-1m'?); use one of none, <50k, 50k-250k, 250k-1m, >1m
error: policy.json: risk.hgh_from: unknown key (did you mean 'high_from'?); prefix your own keys with x_
error: policy.json: risk.high_from: missing
The policy cannot be applied. Nothing was written.
```

- Every key is required except `description`. A misspelled key is an error, not
  ignored, because a threshold you think you set would silently keep its default.
- A key given twice in one object is an error, because only the last value would count. It
  is reported before anything else is checked.
- Every threshold must name one of the file's own `value_bands`.
- The approval tiers must rise in order: Legal Ops Lead, then General Counsel, then
  the board note. `risk.medium_from` may not be above `risk.high_from`.
- Service levels are whole numbers above zero.
- Every value must have a digest that another program computes the same way: no unpaired
  surrogate in a text, no request type with a character above U+FFFF (an emoji, for
  example) as a key of `routing.by_type` and no whole number beyond 9007199254740991. Such a
  request type in `risk.elevated_types` is accepted.
- A request type in `routing.by_type` or `risk.elevated_types` that would not read as itself
  ([which ones](#sign-off-and-the-policy-digest)) is accepted and matched exactly. Because it
  is seldom meant, a note on standard error names it: `note: policy.json: routing.by_type: "dispute\u0020" has white
  space or an invisible character, shown here as an escape; the rules match a request type
  exactly, so a request needs the same characters in its type`.
- Keys starting with `x_` or `_` are yours (for example `"x_approved_by": "GC, 2026-10-01"`),
  and `"$schema"` may point an editor at the published schema.

Requests are then checked against the policy: with your own value bands, a request
must use one of them, and a type that is not in your routing table gets the
manual-triage warning. The bundled synthetic requests use the default bands, so
they will not pass a policy with different ones.

## Where a policy applies

`--policy` works with `triage`, `board-pack`, `validate`, `capacity`,
`control-tower`, `approval-matrix`, `policy show` and `intake-page`, and with the original all-in-one flags
(`legal-function-os --policy policy.json --input requests.json --out reports`), where
it applies to every output they write. `legal-function-os approval-matrix --policy
policy.json --out reports` shows who must sign off under your thresholds; without
`--input` it places no request. A [share approval](CLI.md#share-approvals) covers the policy
too, so `triage`, which prints the digest it records, and the command that reads the approvals
need the same `--policy`; otherwise the approval does not match. Run `legal-function-os --help`
for every command.

Treat the file like code. Keep it under version control, review a change before it
is applied, and record who approved the thresholds in an `x_` field. A CI job can
run `legal-function-os validate --policy policy.json --input requests.csv` to stop a
broken policy or request log before a report is built, and `policy show --policy
policy.json --format json` gives it the digest to compare with the one that was approved.

## Your own intake questions

`legal-function-os intake-page --policy policy.json --out reports` writes
`reports/intake-page.html`: a page a business requester opens in a browser to prepare
a request. It asks the request fields, offers your value bands and request types, and
asks a few more questions for the chosen type. It checks the answers, shows the exact
file, and saves it on the requester's device as a request file that `validate` and
`triage` read. It sends nothing and decides nothing: the requester gives the file to
legal. Every file has the id `REQ-DRAFT`, so give each one a register number before you
combine files; `validate` reports a duplicate id otherwise.

The questions come from
[`intake_questions.json`](../src/legal_function_os/data/intake_questions.json). Copy it,
change it and pass it with `--questions questions.json`. Run `legal-function-os
intake-page --questions questions.json` without `--out` to print the question sheet,
which is easier to review than the JSON. The format is described in
[ADR 0006](adr/0006-intake-question-files.md):

- `fields` words the request fields: `label`, `hint` and `error` for each. The decision
  fields (title, type, value band, the three flags and urgency) are always asked and
  required. `counterparty`, `requested_by`, `description` and `deadline` are asked when
  you word them, and `"required": true` makes one required. `value_band` and `urgency`
  take `options`, a label for each value. `type` needs `not_sure`, the label of the
  answer that leaves the type out.
- `types` has one entry per request type of your policy: a `label`, an optional
  `also_required` list (for example `["counterparty"]` for contracts) and `questions`.
- A question has a `key` (lower case, digits and `_`), a `label`, a `kind` (`text`,
  `textarea`, `yes_no` or `choice` with `options`), and optionally `hint`, `error` and
  `"required": false` (questions are required by default). The answers are saved in
  `facts` as `"key: value"`.
- `"show_if": {"field": "non_eea_transfer", "in": [true]}` shows a question only for some
  answers. It can name the value band, one of the three yes/no flags, the urgency, or a
  yes/no or choice question earlier in the same type, never a later one and never the
  request type (put the question under the type instead). A value-band condition must
  use your policy's bands.

Every problem in the file is reported with its place, for example
`types.dpa.questions[1].show_if.field: "sub_processors" is asked later (questions[3])`,
and nothing is written. A type your policy does not have, or a policy type with no
questions, is a note. Keys that start with `x_` are ignored. A key given twice in one object
is an error, here and in a guidance file, and its place is counted from 1:
`types: dpa: question 2` is `types.dpa.questions[1]`.

## Guidance from legal on the intake page

The page can show short guidance from legal for a request type, such as where to find
the template for that kind of request, above that type's questions. None is bundled,
so without a guidance file the page shows none. Pass your own with `--guidance`:

```bash
legal-function-os intake-page --policy policy.json --guidance guidance.json --out reports
```

A guidance file looks like this (synthetic names; the digest is the one the check
names, see below):

```json
{
  "schema": "legal-function-os.intake-guidance.v1",
  "name": "Contracts team guidance",
  "resources": [
    {
      "id": "dpa-template",
      "type": "dpa",
      "title": "Start from the DPA template",
      "passage": "Use the DPA template from the contracts page and mark every change you need.",
      "source_ref": "Contracts playbook, section 4",
      "prepared_by": "Alex Example",
      "approval": {"by": "Sam Example", "on": "2026-11-19", "text_sha256": "<the digest>"}
    }
  ]
}
```

- `type` is a request type of your policy. A resource without one, or with a type your
  policy does not have, is a note and is not shown. A type takes at most three
  resources, a passage is at most 800 characters, and no text may hold a link.
- `prepared_by` names who wrote the text, and `approval` records who reviewed it for
  requesters (`by`) and when (`on`, as `YYYY-MM-DD`). They must be different people;
  the names are compared ignoring case, spacing and invisible characters.
- `approval.text_sha256` ties the review to the text. Leave it out at first and run
  `legal-function-os intake-page --guidance guidance.json`: the check names the digest
  of the text as it stands (`resources[0].approval.text_sha256: missing; the text now
  has the digest …`). The reviewer reads that text and records the digest. When the
  `type`, `title`, `passage` or `source_ref` changes, the digest no longer matches, the
  check names the new one, and nothing is written until a review of the new text is
  recorded. `id`, `prepared_by` and keys starting with `x_` can change without one.

A requester who chooses the type sees, at the top of its questions, "Guidance from
legal for this kind of request", the line "General information, not legal advice about
your request. Reading it is optional: you can still answer the questions and save a
request file for legal.", and each text with "Source: … Legal's guidance file records
that … reviewed this text for requesters on …". The guidance has no link or control.
The page never matches it against the requester's answers, and the file the requester
saves is the same with and without it. Without `--out`, the command prints the question
sheet with each type's guidance under its questions, for review in one place.

A review record is a line in a file, not authentication: anyone who can edit the file
can type a name and copy a digest. Keep the file under version control and review each
change, as you would a policy. The page shows the review date but does not judge its
age, so decide when your team reviews its guidance again. The format and its rules are
[ADR 0012](adr/0012-intake-guidance.md). Every problem is reported with its place, and
nothing is written.
