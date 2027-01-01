# Request input format

`legal-function-os --input requests.json` reads a JSON array of legal requests. Each
request is one object. The machine-readable contract is
[`contracts/legal-request.v1.schema.json`](../contracts/legal-request.v1.schema.json)
(JSON Schema 2020-12). The bundled synthetic set,
[`src/legal_function_os/data/sample_requests.json`](../src/legal_function_os/data/sample_requests.json),
is a complete example.

```json
[
  {
    "id": "REQ-1001",
    "title": "Enterprise MSA: Globex (synthetic)",
    "type": "commercial_contract",
    "counterparty": "Globex Inc. (synthetic)",
    "value_band": ">1m",
    "personal_data": true,
    "non_eea_transfer": false,
    "uncapped_liability": true,
    "urgency": "high",
    "requested_by": "sales"
  }
]
```

Every input is checked before any decision is made. Use `--input -` to read the
array from standard input. A requester can also prepare one request in a browser with
the intake page (`legal-function-os intake-page`, [Your own intake questions](CUSTOMIZE.md#your-own-intake-questions)):
it saves a file in this format with the id `REQ-DRAFT`, which legal renumbers. A request log kept in a spreadsheet works too: save it
as CSV ([Spreadsheets (CSV)](#spreadsheets-csv)). Requests written as messages in a chat
channel or a shared mailbox can be saved as a synthetic message export and turned into
drafts for legal to complete ([From a message export](#from-a-message-export-drafts)). An
export of a form or a ticketing tool can be turned into a request CSV with a review
([From a form or ticket export](#from-a-form-or-ticket-export)).

## Fields

Only `id` and `title` are required. An omitted optional field, or `null`, takes its
default.

| Field | Type | Default | What it drives |
| --- | --- | --- | --- |
| `id` | string, unique in the file | required | The request register and every cross-reference |
| `title` | string | required | The board pack and register |
| `type` | string | none | Owning queue and type-specific rules (see below) |
| `counterparty` | string | none | Register only; not used in decisions |
| `value_band` | one of `none`, `<50k`, `50k-250k`, `250k-1m`, `>1m` | `none` | Risk, approval chain, litigation referral, board attention |
| `personal_data` | `true` / `false` | `false` | MEDIUM risk; HIGH risk together with `non_eea_transfer` |
| `non_eea_transfer` | `true` / `false` | `false` | Routes to Privacy whatever the type; HIGH risk with `personal_data` |
| `uncapped_liability` | `true` / `false` | `false` | HIGH risk. True when our side's liability is or would be uncapped: the other party asks for it, the draft sets no cap, or some claims have no cap. A separate higher cap is not uncapped, and the usual exceptions (fraud, wilful misconduct, death or personal injury, payment of the agreed price) do not count |
| `urgency` | one of `blocker`, `high`, `standard`, `low` | `standard` | Priority and therefore the SLA |
| `requested_by` | string | none | Register only |
| `sla_breached` | `true` / `false` | `false` | SLA escalation; `--fail-on-breach` exits 1 |

Values are matched exactly. `">1m"` is a value band; `">1M"` is rejected with a
suggestion, because it used to be read as "no value" and turned a board-level
matter into a low-risk one. Booleans are JSON `true` and `false`, not the strings
`"yes"` or `"false"`.

The value bands, request types, queues and thresholds below are the bundled
default policy. A policy file can set your own; requests are then checked against
it. See [Make the rules your own](CUSTOMIZE.md).

### Value bands

A band is the value without VAT. For anything that runs longer than a year or has no
end date, use the highest yearly value; otherwise use the total; for a claim, use the
amount claimed; for a loan or an investment, use the amount lent or invested. A figure on a boundary goes in the band that starts there: exactly
EUR 50,000 is `50k-250k` and exactly EUR 250,000 is `250k-1m`. `>1m` means over
EUR 1 million, so exactly EUR 1 million is `250k-1m`. The
yearly basis matches the pilot's `annual_contract_value_eur` fact; give the total and
the term in the description, where legal can raise the band.

With the shipped thresholds (illustrative, not a recommendation):

| Band | Effect |
| --- | --- |
| `none`, `<50k` | Reviewer only, unless the risk is HIGH |
| `50k-250k` | Adds Legal Ops Lead to the approval chain |
| `250k-1m` | Adds General Counsel; MEDIUM risk. A dispute at this value or above is HIGH risk, goes to external litigation counsel and gets board attention |
| `>1m` | HIGH risk; adds a Board note; board awareness escalation |

A HIGH-risk request always needs General Counsel, whatever its value.

### Request types and queues

| `type` | Queue | Type-specific rules |
| --- | --- | --- |
| `commercial_contract` | Commercial | |
| `vendor_review` | Commercial | |
| `ip` | Commercial | |
| `dpa` | Privacy | |
| `privacy_query` | Privacy | |
| `ai_governance` | Legal Ops (AI) | MEDIUM baseline risk; with a non-EEA transfer, external cross-border AI/privacy specialist |
| `corporate` | Corporate / GC | MEDIUM baseline risk; external corporate counsel |
| `fundraising` | Corporate / GC | MEDIUM baseline risk; external corporate counsel |
| `employment` | Employment | |
| `dispute` | Litigation | General Counsel is notified; see the value bands above |

A missing or unknown type is not an error. The request goes to the General queue
(or Privacy, for a non-EEA transfer), the run prints a warning, and the decision's
rationale says the request needs manual triage. A type that is left out, `null` or empty is
the same: the decision gives it as `unknown`, and the board pack counts such requests in one
row.

### Urgency and priority

| Urgency | Priority |
| --- | --- |
| `blocker` | P1_blocker |
| `high`, or any HIGH-risk request | P2_high |
| `low`, when the risk is LOW | P4_low |
| anything else | P3_standard |

## Other fields

Fields not listed above pass through unchanged. The optional workspace,
agent-run and shared-space outputs read six more, which never change a decision:

| Field | Type |
| --- | --- |
| `description`, `summary` | string |
| `deadline` | string, for example `2026-12-01` |
| `facts` | array of strings |
| `dependencies` | array, for example of request ids |
| `awaiting_business_input` | `true` / `false` |

They are checked like the request fields, because a wrong type would be misread
there: the string `"no"` would count as true, and a single string of facts would be
split into characters.

The shared space releases `deadline` and `awaiting_business_input` to the requester, so a
[share approval](CLI.md#share-approvals) covers both: once one of them changes, the approval
no longer matches the request and releases nothing.

A field whose name is close to a request field, such as `valueBand` or
`uncapped_liabilty`, is rejected, because its value would otherwise be ignored
without a word. Prefix your own fields with `x_` (for example `x_matter_number`) to
keep them out of that check.

## Spreadsheets (CSV)

Save the sheet as CSV and pass the file: `legal-function-os --input requests.csv`.
A file ending in `.csv` or `.tsv` is read as a table with one request per row.
[`examples/requests-template.csv`](../examples/requests-template.csv) holds the
bundled synthetic requests and gives the same board pack as the JSON set.

| Part of the sheet | How it is read |
| --- | --- |
| Header row | Names the fields. Spelling is relaxed: `Value band`, `value-band` and `valueBand` all mean `value_band`, and `Request ID`, `Request type` and `Requester` mean `id`, `type` and `requested_by` |
| Empty cell | The field was not given, so its default applies |
| Yes/no columns | `personal_data`, `non_eea_transfer`, `uncapped_liability`, `sla_breached` and `awaiting_business_input` accept yes/no, y/n, true/false, ja/nein, wahr/falsch, 1/0 and x, in any case |
| `facts`, `dependencies` | One item per line of the cell (Alt+Enter in Excel) |
| Every other cell | Text, checked exactly as in JSON, so `>1M` is still rejected |
| Delimiter | Comma, semicolon or tab, recognised from the header row. Excel in a German locale writes semicolons |
| Encoding | UTF-8 with or without a byte order mark, or UTF-16 with one. Anything else is read as Windows-1252, Excel's plain CSV default, and the run says so |

Problems name the row a spreadsheet shows, counting the header as row 1:

```text
error: row 3 (REQ-2): value_band: '>1M' is not a value band (did you mean '>1m'?); use one of none, <50k, 50k-250k, 250k-1m, >1m
```

A header that looks like a misspelled field, such as `Value bnad`, stops the run
with one message for the column. Any other column, such as `Notes`, is carried
along unused, and the run prints a note naming it, so a column like
`Value band (EUR)` is never ignored without a word. Prefix your own columns with
`x_` to leave them out of the note. Workbooks (`.xlsx`, `.ods`, `.numbers`) are
not read: save the sheet as CSV first (in Excel, *CSV UTF-8*).

## From a message export (drafts)

`legal-function-os message-drafts --input export.jsonl --out drafts` reads a message
export and writes `drafts/message-drafts.json`, a request file of drafts, and
`drafts/message-drafts.md`, which shows for each message what was copied, what is blank
and what was noted. It reads a file you saved. It connects to no chat or mail service,
captures nothing live, replies to no one and decides nothing
([ADR 0009](adr/0009-message-drafts.md)). Without `--input` it reads the bundled
synthetic export,
[`src/legal_function_os/data/sample_messages.jsonl`](../src/legal_function_os/data/sample_messages.jsonl),
whose drafts are committed as [`examples/message-drafts.md`](../examples/message-drafts.md).

The export is JSON lines: one message object per line, UTF-8, blank lines allowed.

```json
{"message_id": "syn-msg-0002", "sender": "syn-product-ben", "channel": "legal-requests (synthetic mailbox)", "sent_at": "2026-11-16T10:40:00Z", "subject": "DPA: support tool sub-processor (synthetic)", "text": "Type: dpa\nCounterparty: Support Tools LLC (synthetic)\nPersonal data: ja\nDeadline: 2026-12-04\nWe are not sure where their support staff sit."}
```

| Key | Required | What it is |
| --- | --- | --- |
| `message_id` | yes | The message's id in the export, unique in the file. The draft keeps it in `x_message_id` |
| `sender` | yes | A synthetic handle: `syn-` followed by lower-case letters, digits or hyphens |
| `text` | yes | The message. Labelled lines are copied; the whole text becomes the `description` |
| `subject` | no | Becomes the `title` |
| `channel`, `sent_at` | no | Shown in the Markdown, not copied into the draft |

Keys starting with `x_` or `_` are ignored. Any other key, a line that is not a JSON
object or is nested too deeply to read, a missing or blank required key, a value that
is not a string, a repeated `message_id` or a sender that is not a `syn-` handle stops
the run with exit status 2, one line per problem naming the line, and nothing is
written. A JSON array is refused: requests go to `validate` or `triage`, not here. The
`syn-` check marks the export as synthetic data; it says nothing about who sent a
message, and senders are not verified.

How each request field reaches a draft:

| Field | In the draft |
| --- | --- |
| `id` | `REQ-DRAFT-1`, `REQ-DRAFT-2` and so on, in message order; legal renumbers |
| `title` | The subject, else a `Title:` line, else blank (`""`) |
| `type`, `value_band`, `personal_data`, `non_eea_transfer`, `uncapped_liability`, `urgency` | Copied from a labelled line, else blank (`""`) |
| `counterparty`, `requested_by`, `deadline` | Copied from a labelled line, else left out |
| `description` | The whole text |
| `sla_breached`, `awaiting_business_input`, `summary`, `dependencies`, `facts` | Never set: legal sets them |

Labelled lines:

- A label starts the line and ends at the first colon: `Value band: <50k`. It is matched
  like a CSV header, so `Value band`, `value-band` and `valueBand` mean `value_band`, and
  `Request type` and `Requester` mean `type` and `requested_by`.
- Yes/no answers are read with the CSV words (yes/no, y/n, true/false, ja/nein,
  wahr/falsch, 1/0 and x). Any other value is copied as written, so `>1M` stays `>1M`,
  and the drafts' check names it.
- A quoted reply (`> Value band: >1m`), a list item and the rest of the text are not
  read. Nothing is inferred from prose: "they want uncapped liability" leaves
  `uncapped_liability` blank.
- A label for a field legal sets, such as `SLA breached`, or one that looks like a
  misspelled field, such as `Value bnad`, is noted and not copied. So is a field given two
  different ways, such as `Urgency: high` and `Urgency: low`. An empty value counts as not
  given.

A blank decision field is `""`. `validate` and `triage` refuse each blank but `type`,
naming the field. A blank `type` is only a warning, as a missing one is: a draft whose
only blank is `type` validates, and `triage` decides it, marked for manual triage, without the type's own
rules, which can lower the risk:

```text
error: request 3 (REQ-DRAFT-3): title: missing; every request needs one
warning: request 3 (REQ-DRAFT-3): type: missing; the request needs manual triage
error: request 3 (REQ-DRAFT-3): value_band: '' is not a value band; use one of none, <50k, 50k-250k, 250k-1m, >1m
error: request 3 (REQ-DRAFT-3): urgency: '' is not an urgency; use one of blocker, high, standard, low
error: request 3 (REQ-DRAFT-3): personal_data: expected true or false, got ''
```

Fill every blank from the message, or by asking its sender, `type` included. **Do not
delete a blank field**: a field left out takes its default (false or none), which can
lower the risk. Then give each draft a register number and run `validate`, then `triage`.

## From a form or ticket export

`legal-function-os request-import --input tickets.csv --out import` reads an export of a form
or a ticketing tool and writes `imported-requests.csv`, a request file in the
[CSV format](#spreadsheets-csv), and a review as `import-review.md` and `import-review.json`.
The review lists for each request what was copied from which column, what was not mapped, what
is ambiguous and what a person has to fill. It reads a file you saved: it connects to no
service, sends nothing and decides nothing. Without `--input` it reads the bundled synthetic
export, [`sample_ticket_export.csv`](../src/legal_function_os/data/sample_ticket_export.csv);
its review is [`examples/import-review.md`](../examples/import-review.md).

The export is a `.csv` or `.tsv` file with a header row, read with the delimiters and encodings
of [Spreadsheets (CSV)](#spreadsheets-csv), or a JSON array with one object per request:

```json
[
  {"title": "DPA: new support tool (synthetic)", "description": "The vendor sent its own agreement.",
   "requester_role": "Product team", "received_date": "2026-12-02", "personal_data": true}
]
```

Column names are matched like CSV headers, so `Requester role` is `requester_role`:

| Request field | Columns read |
| --- | --- |
| `title` | `title`, `subject` |
| `description` | `description`, `details` |
| `requested_by` | `requester_role`, `requester_team`, `requested_by`. A role or a team, not a person: a value with an `@` is not copied |
| `x_received_date` | `received_date`, `received`, `received_on`, `received_at`, `created`, `created_on`, `created_at` |
| `x_source_reference` | `reference`, `ticket`, `ticket_id`, `ticket_number`, `request_id`, `id` |
| `type` | `type`, `request_type` |
| The same field | `counterparty`, `value_band`, `personal_data`, `non_eea_transfer`, `uncapped_liability`, `urgency`, `deadline`, and your own `x_` columns |

Every other column is listed as not mapped, with its values. Some look like a request field and
are left to a person on purpose: `priority` (not the urgency), `requester` (it can name a
person), `value`, `amount` and `contract_value` (an amount is not a band), `due_date` (it can be
the ticket's) and `summary` (a title or a description). So are the fields legal sets and
headers that look misspelled.

What happens to a value:

- It is copied as written. `>1M` stays `>1M`, and the review repeats what `validate` says of it.
  Nothing is read from a title or a description. Only the form can differ: white space at either
  end is cut, every line break is a line feed, and a JSON number can be spelled another way, such
  as `1.1` for `1.10`.
- A character that cannot be kept becomes U+FFFD, and the review lists each value with one. That
  is a NUL, half of a character (an unpaired surrogate) in a JSON export, and a byte that has no
  character in Windows-1252. In the name of a column it is replaced too, and a note says so. A
  value that would be copied, or the name of an `x_` column, of more than 131,072 characters is
  refused.
- A field that is given in two different ways, or as a list, is copied nowhere and listed as
  ambiguous with every value. Two columns can do that, and so can a key that a JSON object
  repeats.
- A date is a real day written `YYYY-MM-DD`. A complete time can follow it after a `T` or a
  space: hours and minutes, then if given the seconds with a fraction, and `Z` or an offset, as
  in `2026-12-01T09:12:00.5+01:00`. Any other value in a date field is copied and listed:
  `03/04/2026` can be March or April.
- A decision field the export does not state is written as `TO CHECK`. An empty cell would take
  the default (false or none), which can lower the risk without a word. `validate` and `triage`
  refuse `TO CHECK` in every such field but `type`, where it is a warning, as an unknown type
  is: fill `type` before triage. A missing title stays empty, which both refuse.
- `sla_breached` is set by legal. It is copied from no column and never marked, which
  `import-review.md` says for every export. Where a service level was missed, add a column
  `sla_breached` with `yes` to the request file by hand. Without it the decision has no
  escalation for the missed level.
- A cell that starts with `=`, `+`, `-` or `@` gets an apostrophe in front, because a spreadsheet
  would run it as a formula. The review names it.
- The review also names a value in which one of the four follows a semicolon or a tab, or `=` or
  `@` follows a line break. A spreadsheet that splits the file at semicolons, as Excel does in a
  German locale, starts a new cell there. The value is copied as it is, so open the request file
  as comma-separated.
- Requests are numbered `REQ-DRAFT-1` and so on; legal gives the register number.

The review and the request file repeat what the export holds, so take personal data out of the
export first. Save the completed file under another name: another import overwrites it.

## What happens on bad input

Problems are reported together on standard error, one line each, naming the
request, its id and the field. For this input:

```json
[
  {"id": "REQ-1", "title": "Enterprise MSA", "type": "commercial_contract", "value_band": ">1M", "personal_data": "no"},
  {"id": "REQ-2", "title": "New licence question", "type": "regulatory"}
]
```

the run stops with:

```text
error: request 1 (REQ-1): value_band: '>1M' is not a value band (did you mean '>1m'?); use one of none, <50k, 50k-250k, 250k-1m, >1m
error: request 1 (REQ-1): personal_data: expected true or false, got 'no' (write false, without quotes)
warning: request 2 (REQ-2): type: 'regulatory' is not a request type in the routing table; the request needs manual triage
2 errors, 1 warning in 2 requests. Nothing was written. Request format: https://github.com/sebastianfoerste/legal-function-operating-system/blob/main/docs/INPUT_FORMAT.md
```

| Situation | Result |
| --- | --- |
| Any error | Exit status 2; nothing is written |
| Warnings only | Warnings on standard error; the run continues |
| Valid input | Normal output |

Errors are: a missing `id` or `title`, a duplicate `id`, an unknown `value_band` or
`urgency`, a value of the wrong type, a misspelled field name, and text with an unpaired
surrogate (half of a character, which cannot be written to a file), in `dependencies` at any
depth. Warnings are a missing or unknown `type` and an empty input. A JSON file nested more
than 500 levels deep, or with a whole number of more than 4,300 digits, is not read at all:
the message names the file, with exit status 2.

Neither is a JSON file in which one object gives a key more than once, also where both values
are the same. Python would read the last value only, and a contract above 1m could pass as a
small one. The message names the place:

```text
error: requests.json: request 2: the key 'value_band' is given more than once
```

This holds for every JSON file that a command reads, such as a policy, an approvals file or a
deal. There is one exception: `request-import` shows both values in its review and copies
neither where they differ; an empty one counts as not given. The MCP tools get values and not
the text of a file, so they cannot see a repeated key.
