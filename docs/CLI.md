# Command-line reference

Three entry points ship with the package. All of them read synthetic or your own
files and write files locally. They make no network or model calls.

| Command | What it does |
| --- | --- |
| `legal-function-os` | Request triage, board pack, DPA review, capacity, control tower, approval matrix, decision table, intake page, message drafts, request import, audit trail, agent registry and policy interview |
| `raas-deal-desk` | The industrial RaaS deal decision pack |
| `legal-function-os-mcp` | The same rules as a local stdio MCP server (optional `mcp` extra) |

`python -m legal_function_os` runs the same commands as `legal-function-os`.

## legal-function-os

```text
legal-function-os [--version] COMMAND [options]
```

Each command prints Markdown, or JSON with `--format json`. With `--out DIR` it writes the
same artifacts as files instead. `--policy PATH` applies your own value bands, queues,
service levels and thresholds instead of the bundled illustrative policy
([docs/CUSTOMIZE.md](CUSTOMIZE.md)); a note on standard error names the policy, and each
request type in it with white space or an invisible character that is easy to miss
([what is noted](CUSTOMIZE.md#how-a-policy-is-checked)). `--input PATH` takes a JSON array, a `.csv` file with
one request per row, or `-` for JSON on standard input ([docs/INPUT_FORMAT.md](INPUT_FORMAT.md)).
Without `--input`, the bundled synthetic requests are used.

| Command | Purpose | Options beyond `--input`, `--policy` and `--format` |
| --- | --- | --- |
| `triage` | Risk, priority, queue, SLA, approval chain and external counsel per request, with the reasons, the [digests](#digests) and the policy applied | `--id ID` (repeatable) shows only those requests |
| `board-pack` | Roll the decisions up into a board operations pack | `--period LABEL`, `--approvals PATH` (counts the documented [share approvals](#share-approvals) of requests in the log), `--events PATH` with `--config PATH` and `--agent-log PATH` ([service outcomes](#service-outcomes-in-the-board-pack)), `--out DIR`, `--fail-on-breach` |
| `validate` | Check requests against the request contract without deciding anything | `--coverage` also lists each queue, approval tier, referral and escalation that no request can reach under the policy ([what it checks](CUSTOMIZE.md#which-outcomes-a-policy-can-reach)). With it and no `--input`, only the policy is checked |
| `intake-page` | Write a page that helps a requester prepare a request file and saves it on their device; it sends and decides nothing ([ADR 0006](adr/0006-intake-question-files.md)) | `--questions PATH` (default: the bundled questions), `--guidance PATH` (a team's guidance per request type, each text with a review record; default: none, none is bundled; [ADR 0012](adr/0012-intake-guidance.md)), `--out DIR` (writes `intake-page.html`); no `--input`. Without `--out` it prints the question sheet, or the resolved form with `--format json` |
| `message-drafts` | Turn a synthetic message export into request drafts for legal to complete. Values are copied only from labelled lines such as `Value band: <50k`, and every decision field a message does not state is left blank. `validate` and `triage` refuse a draft with any blank but `type` until legal fills it; a blank `type` is only a warning, and `triage` then decides the draft without the type's own rules, so legal fills it before triage. It sends and decides nothing, and it is not an MCP tool ([ADR 0009](adr/0009-message-drafts.md)) | `--input` takes a message export (JSON lines, every sender a `syn-` handle; [format](INPUT_FORMAT.md#from-a-message-export-drafts)), not requests, and not standard input; `--policy` only changes which copied values the drafts' check flags; `--out DIR` writes `message-drafts.json` and `message-drafts.md`. Without `--out` it prints the Markdown, or the drafts array with `--format json` |
| `request-import` | Turn an export of a form or ticketing tool into a request CSV and a review of what was mapped, not mapped or ambiguous. A decision field the export does not state is written as `TO CHECK`, which `validate` and `triage` refuse in every field but `type`. `sla_breached` is neither copied nor marked, so add it by hand. It sends and decides nothing, and it is not an MCP tool | `--input` takes the export, a `.csv` file or a JSON array ([format](INPUT_FORMAT.md#from-a-form-or-ticket-export)), not requests, and not standard input; `--policy` only changes which copied values the review flags; `--out DIR` writes `imported-requests.csv`, `import-review.md` and `import-review.json`. Without `--out` it prints the review |
| `dpa-review` | Check data processing agreements for the Art. 28(3) GDPR (DSGVO) clauses | `--out DIR`; `--input` takes agreements, not requests; no `--policy` |
| `capacity` | Compare capacity scenarios and name the binding constraint | `--scenarios PATH` (required with `--input`), `--out DIR` |
| `control-tower` | Business-time SLAs, waiting time and value from a service-event ledger, in either of its two formats ([ADR 0015](adr/0015-ledger-closed-without-completion.md)) | `--events PATH` and `--config PATH` (both required with `--input`), `--out DIR` |
| `approval-matrix` | Who must sign off for each value band and risk level, from the rules and the policy, with each request placed in its cell. With `--policy` and no `--input`, no request is placed | `--out DIR` (writes `approval-matrix.md`, `.json` and `.html`) |
| `policy` | `policy show` prints the rules a policy applies as a table to sign off: approval matrix, risk, priority, service levels, routing, referrals, escalations and the rules that stay in code, with the policy digest. A name that would not read as itself, such as one with a space behind it, is printed in quotation marks with an escape, and what a Markdown renderer would take for markup is escaped with a backslash ([how](CUSTOMIZE.md#sign-off-and-the-policy-digest)) | `--out DIR` (writes `decision-table.md` and `.json`); no `--input` |
| `audit-trail` | `audit-trail export` writes the intake, the routing and who must approve under the rules as a hash-chained log. `audit-trail verify LOG` finds records that were changed, deleted, added or moved, some of them only with `--head` ([format and limits](AUDIT_TRAIL.md)) | `export`: `--period LABEL`, `--approvals PATH`, `--out DIR` (writes `audit-trail.jsonl`), no `--format`. `verify`: `--head DIGEST`; no `--input` and no `--policy` |
| `agents` | `agents show` checks the registry of AI agents and prints it with the agents that may act on each request. `agents log` decides each action an agent asked for against the registry and writes the outcomes as a log like the audit trail. Neither changes a decision ([files and outcomes](AGENT_REGISTRY.md)) | `--registry PATH` (required with `--input`), `--out DIR`. `log`: `--actions PATH` (required with `--input`), writes `agent-actions.jsonl`, no `--format` |
| `init` | Write a policy file from a short interview | `--out PATH` (default `policy.json`), `--defaults`, `--force`; no `--input` |

Examples:

```bash
legal-function-os triage --input examples/requests-template.csv
legal-function-os validate --input requests.csv --format json
legal-function-os board-pack --input requests.json --out reports --fail-on-breach
legal-function-os init --defaults --out policy.json
legal-function-os approval-matrix --policy policy.json --out reports
legal-function-os policy show --policy policy.json
legal-function-os validate --policy policy.json --coverage
legal-function-os intake-page --policy policy.json --questions questions.json --out reports
legal-function-os intake-page --policy policy.json --guidance guidance.json  # the question sheet with the guidance
legal-function-os message-drafts --input export.jsonl --out drafts
legal-function-os validate --input drafts/message-drafts.json  # names every blank until legal fills it
legal-function-os triage --policy policy.json --input requests.csv --id REQ-1001
legal-function-os request-import --input tickets.csv --out import
legal-function-os audit-trail export --input requests.csv --out logs
legal-function-os audit-trail verify logs/audit-trail.jsonl --head DIGEST
legal-function-os agents show --registry agents.json --input requests.csv
```

### Digests

A digest is a SHA-256 in lower-case hex. It is the same for the same values, whatever the
layout of the file they came from, and another one once a value it covers changes.

| Digest | Covers | Printed by |
| --- | --- | --- |
| `policy_digest` | Every value of the policy, without `$schema` and your own `x_` and `_` keys; in `routing.by_type` every key is a request type and is covered | `policy show`, `triage`, `board-pack`, `validate --coverage` and the MCP tools `triage_requests` and `board_pack` |
| `decision_digest` | The policy digest, the version of the rules (`rules_version`) and the nine request fields the rules read | `triage` and `triage_requests`, per request; the JSON of `board-pack` |
| `share_digests` | The decision digest, `deadline` and `awaiting_business_input` | `triage` and `triage_requests`, by request id |

[ADR 0016](adr/0016-digests-and-share-approvals.md) defines the form, and
[`contracts/digest-test-vector.v1.json`](../contracts/digest-test-vector.v1.json) holds expected
values for another implementation. Two digests that differ show that a value they cover
differs. They do not show which value it is, when it changed or who approved it, and a digest
does not hide what it covers.

### Share approvals

`--shared-space-output` writes a status entry per request for its requester. An entry is
released only while an approval covers it. `--approvals` names a JSON file that maps a
request id to that approval, here for the first bundled request:

```json
{
  "REQ-1001": {
    "approved_by": "Kim Example",
    "note": "Status checked; nothing confidential is shown.",
    "share_digest": "3cc38d159f67c063a64d6d2e99451964cdcde4c13a97986b1c591b1d46176370"
  }
}
```

- `approved_by` names the person who approved, with at least one visible character, and
  `note` has at least 20 visible characters. A run of white space counts as one character.
  A character nobody sees, such as a zero-width space, a control character or a private-use
  code point, is not counted. An approval that lacks one of the two is not documented and
  counts as no approval.
- `share_digest` is the digest `legal-function-os triage` prints for the request, all 64
  digits of it. One that is left out, `null` or `""` counts as no digest recorded; anything
  else that is not 64 lower-case hex digits is refused with exit status 2 before a file is
  written.
- Run `triage` with the same `--input` and `--policy` as the command that reads the approvals,
  because the digest covers the request and the whole policy, even its description. Without
  `--input`, `triage` prints the digests of the bundled sample requests. Under another policy,
  or without the option, it prints another digest. An approval that records one of these does
  not match, and the entry is withheld with the first note below, although neither the request
  nor a policy changed.
- An entry whose approval records another digest than the current one is withheld with the
  note "approval does not match the current digest: the request, the policy or the rules
  differ from what was approved". Either a value the digest covers changed after the approval,
  or the digest was taken under another policy or for another request. An approval without a
  digest is withheld with "approval records no digest; approve again against the current
  digest". A line on standard error names each of these requests. The way out is the same for
  all of them: run `triage` with the `--input` and the `--policy` of the command that reads the
  approvals, and have the request approved again with the digest it prints.
- An empty entry (`null`, `""` or `{}`) means no approval.

`board-pack --approvals PATH` counts the documented approvals of requests in the log:
released, not matching the current digest and without a digest. In all-in-one mode the pack
counts them when `--shared-space-output` is given too. An approval that is used for nothing is
in none of the counts, and both commands name it on standard error, one line each: "no such
request in the log" for an id that is not in the log, and "it needs a name and a note of at
least 20 visible characters" for one that is not documented. An empty path (`--approvals ""`,
as from a shell variable that is not set) is refused by both with exit status 2.

### Service outcomes in the board pack

`board-pack` adds the section "Service outcomes" when it is given a source for it:

| Option | Adds |
| --- | --- |
| `--events PATH` with `--config PATH` | Throughput, response and resolution SLA attainment, as `control-tower` measures them from the same two files |
| `--agent-log PATH` | The AI-assisted share: requests with an approved action for their current decision digest in a log of [`agents log`](AGENT_REGISTRY.md) |

What is not known is said to be unknown and never counted as zero. A figure without its source
reads "not measured", and attainment is over the measured requests, with the others counted
beside it. A request without an approved agent action on record is unknown, so the share is a
lower bound, rounded down, unless every request has one, and not known where none has.
`board-pack` checks the agent log without its head, so a changed record can pass
([when](AUDIT_TRAIL.md#what-verify-finds)): run `audit-trail verify LOG --head DIGEST` on it
first. The section holds no monetary figure. The SLA breaches in the executive summary are the
requests flagged `sla_breached` in the request log and can differ from the attainment measured
from the ledger. In the JSON, `value_report` is `null` without a source.
[`examples/board-pack-with-outcomes/`](../examples/board-pack-with-outcomes/board-pack.md) shows
the section.

### All-in-one mode

Without a command, `legal-function-os` prints the board pack for the bundled requests. The
original flags still work in that mode and are what `make demo` uses:

| Flag | Writes |
| --- | --- |
| `--input PATH`, `--policy PATH`, `--period LABEL`, `--out DIR`, `--quiet` | Board pack (`--quiet` suppresses the printed pack) |
| `--capacity-scenarios PATH` with `--capacity-output DIR` | Capacity simulation |
| `--events-input PATH`, `--outcome-config PATH` with `--outcome-output DIR` | Outcome control tower (Markdown, JSON, HTML) |
| `--dpa-input PATH` with `--dpa-output PATH` | DPA review JSON; each needs the other |
| `--workspace-output PATH` | Request vault, triage workflows and GC command centre JSON |
| `--collaboration-output-dir DIR` | Operational lists, workflow runs and the local knowledge portal |
| `--approval-matrix-output DIR` | Approval matrix (Markdown, JSON, HTML) |
| `--agent-runs-output PATH` | Supervised matter agent runs JSON |
| `--shared-space-output PATH` with optional `--approvals PATH` | Requester status JSON, each entry released only by a [share approval](#share-approvals) that covers it |
| `--fail-on-breach` | Exit status 1 when an SLA is breached |

Every folder an output needs is created. An input file that cannot be read, a wrong value in the
ledger or the configuration of the outcome control tower, or an output that cannot be written as
far as that shows beforehand (a file where a folder is needed, a folder where a file is, no
permission to create it), stops the command before it prints the pack or writes anything. What
shows only while writing ends with exit status 2 as well, and what was written until then stays.

### Exit status

| Status | Meaning |
| --- | --- |
| 0 | Done. Board-attention items, withheld share approvals and outcomes a policy does not reach are reported, not treated as failures. |
| 1 | `--fail-on-breach` was given and at least one request breached its SLA. |
| 2 | Invalid input, an invalid combination of flags, or an output that cannot be written, such as an `--out` that names an existing file. Also a log that `audit-trail verify` finds changed. The message names the problem. |

## raas-deal-desk

```text
raas-deal-desk [--input PATH] [--out DIR] [--quiet] [--fail-on-blocker]
```

Builds the review-gated RaaS deal decision pack from one synthetic deal object (default: the
bundled deal). `--fail-on-blocker` exits non-zero while the signing gate is blocked. Every
external action stays blocked until a named human approval is recorded.

## legal-function-os-mcp

```text
legal-function-os-mcp [--policy PATH]
```

A local stdio MCP server with four read-only tools: `triage_requests`, `board_pack`,
`dpa_review` and `legal_request_schema`. It runs only over stdio, as a process the MCP
client starts, and offers no HTTP transport ([ADR 0007](adr/0007-mcp-local-stdio-only.md)).
Input that breaks the request contract is rejected
rather than decided. `triage_requests` and `board_pack` name the policy they applied and
its digest. The tools take data, never file paths: the model calling the server
does not choose what the process reads. Your own policy applies either to every call, with
`--policy PATH` read once at start (a request type that is easy to misread is named on
standard error then), or per call as an inline `policy` object in the format
`legal-function-os init` writes; an inline policy wins, and one that cannot be applied is
rejected like any other bad input. It needs the optional extra, which is pinned to
`mcp>=1.30,<2`; [ADR 0002](adr/0002-mcp-2x-path.md) records why. The package is not on
PyPI: in a clone, install the extra with `pip install -e ".[mcp]"`; without a clone, run
the server with the `uvx` command in the [README](../README.md#mcp-server-and-claude-code-plugin).

## Related

- [Request input format](INPUT_FORMAT.md) and the generated contract in `contracts/`
- [Customising the policy](CUSTOMIZE.md)
- [Audit trail](AUDIT_TRAIL.md) and [agent registry](AGENT_REGISTRY.md)
- [Modules](MODULES.md)
