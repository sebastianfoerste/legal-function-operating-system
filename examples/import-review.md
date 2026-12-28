# Request import: review before intake

Source: bundled synthetic ticket export. Policy: Default illustrative policy. 4 requests imported; 3 with something to check before intake.

Nothing was sent and nothing was decided. Values were copied by column name and as written; nothing was read from a title or a description. Not legal advice.

## Columns

| Column | Request field | Why not |
| --- | --- | --- |
| Ticket ID | `x_source_reference` |  |
| Title | `title` |  |
| Description | `description` |  |
| Requester role | `requested_by` |  |
| Received date | `x_received_date` |  |
| Request type | `type` |  |
| Counterparty | `counterparty` |  |
| Value band | `value_band` |  |
| Personal data | `personal_data` |  |
| Non-EEA transfer | `non_eea_transfer` |  |
| Uncapped liability | `uncapped_liability` |  |
| Urgency | `urgency` |  |
| Deadline | `deadline` |  |
| Priority | none | the priority of the other tool is not the urgency of a request; set urgency by hand |
| Status | none | not a request field |

## REQ-DRAFT-1 (row 2): NDA: design agency (synthetic)

Mapped:

| Field | Column | Value |
| --- | --- | --- |
| `x_source_reference` | Ticket ID | TICKET-001 |
| `title` | Title | NDA: design agency (synthetic) |
| `description` | Description | Standard NDA before a first workshop. |
| `requested_by` | Requester role | Sales team |
| `x_received_date` | Received date | 2026-12-01 |
| `type` | Request type | commercial_contract |
| `counterparty` | Counterparty | Agency A (synthetic) |
| `value_band` | Value band | <50k |
| `personal_data` | Personal data | no (read as false) |
| `non_eea_transfer` | Non-EEA transfer | no (read as false) |
| `uncapped_liability` | Uncapped liability | no (read as false) |
| `urgency` | Urgency | low |
| `deadline` | Deadline | 2026-12-18 |

## REQ-DRAFT-2 (row 3): DPA: new support tool (synthetic)

**To fill, not stated in the export:** `type`, `value_band`, `non_eea_transfer`, `uncapped_liability`, `urgency`.

**Not mapped, so not in the request file:**

| Column | Value | Why |
| --- | --- | --- |
| Priority | P3 | the priority of the other tool is not the urgency of a request; set urgency by hand |
| Status | Open | not a request field |

Mapped:

| Field | Column | Value |
| --- | --- | --- |
| `x_source_reference` | Ticket ID | TICKET-002 |
| `title` | Title | DPA: new support tool (synthetic) |
| `description` | Description | The vendor sent its own processing agreement. We do not know where its support staff sit. |
| `requested_by` | Requester role | Product team |
| `x_received_date` | Received date | 2026-12-02 |
| `counterparty` | Counterparty | Vendor B (synthetic) |
| `personal_data` | Personal data | yes (read as true) |

## REQ-DRAFT-3 (row 4): Renewal: analytics vendor (synthetic)

**Ambiguous:**

| Field | Column | Value | Why | In the request file |
| --- | --- | --- | --- | --- |
| `x_received_date` | Received date | 03/12/2026 | not a date written YYYY-MM-DD; check the day and the month | yes |
| `deadline` | Deadline | end of the month | not a date written YYYY-MM-DD; check the day and the month | yes |

**Not mapped, so not in the request file:**

| Column | Value | Why |
| --- | --- | --- |
| Priority | P1 | the priority of the other tool is not the urgency of a request; set urgency by hand |
| Status | Waiting | not a request field |

**What `validate` says of the copied values:**

- error: `value_band`: '>1M' is not a value band (did you mean '>1m'?); use one of none, <50k, 50k-250k, 250k-1m, >1m
- error: `urgency`: 'soon' is not an urgency; use one of blocker, high, standard, low
- error: `personal_data`: expected true or false, got 'unsure'

Mapped:

| Field | Column | Value |
| --- | --- | --- |
| `x_source_reference` | Ticket ID | TICKET-003 |
| `title` | Title | Renewal: analytics vendor (synthetic) |
| `description` | Description | They ask for a higher liability cap. |
| `requested_by` | Requester role | Finance team |
| `x_received_date` | Received date | 03/12/2026 |
| `type` | Request type | vendor_review |
| `counterparty` | Counterparty | Vendor C (synthetic) |
| `value_band` | Value band | >1M |
| `personal_data` | Personal data | unsure |
| `non_eea_transfer` | Non-EEA transfer | no (read as false) |
| `uncapped_liability` | Uncapped liability | no (read as false) |
| `urgency` | Urgency | soon |
| `deadline` | Deadline | end of the month |

## REQ-DRAFT-4 (row 5): (no title)

**To fill, not stated in the export:** `title`.

**Not mapped, so not in the request file:**

| Column | Value | Why |
| --- | --- | --- |
| Priority | P2 | the priority of the other tool is not the urgency of a request; set urgency by hand |
| Status | Open | not a request field |

Mapped:

| Field | Column | Value |
| --- | --- | --- |
| `x_source_reference` | Ticket ID | TICKET-004 |
| `description` | Description | Can someone look at the board consent for the new subsidiary? |
| `requested_by` | Requester role | Executive office |
| `x_received_date` | Received date | 2026-12-04 |
| `type` | Request type | corporate |
| `value_band` | Value band | none |
| `personal_data` | Personal data | no (read as false) |
| `non_eea_transfer` | Non-EEA transfer | no (read as false) |
| `uncapped_liability` | Uncapped liability | no (read as false) |
| `urgency` | Urgency | standard |

## Before intake

1. In `imported-requests.csv`, replace every `TO CHECK` and fill every missing title, from the request or by asking its requester. Do not empty the cell: an empty cell takes the default (false or none), which can lower the risk.
2. Fill `type` as well. `validate` only warns about a type it does not know, and `triage` then decides without the type's own rules, which can lower the risk.
3. `sla_breached` is not taken from an export; legal sets it by hand. Where a service level was missed, add a column `sla_breached` with `yes`. Without it the decision has no escalation for the missed level.
4. Go through the ambiguous values and the ones that were not mapped.
5. Give each request a register number in place of its `REQ-DRAFT-` id.
6. Save the file under another name, because another import overwrites it. Then run `legal-function-os validate`, then `triage`.
