# Modules, capabilities and repository layout

Detail moved out of the README. All bundled data is synthetic; every
consequential decision requires human review; nothing here is legal or
accounting advice.

## Operating model

Each incoming legal request moves through a deterministic pipeline:

`intake -> risk -> priority -> routing -> SLA -> approval matrix -> external-counsel decision -> escalation -> board reporting`

The synthetic request set produces:

- a risk and priority decision for every matter;
- an owning legal queue;
- response and resolution service levels;
- a binding human approval tier;
- an external-counsel decision;
- board-attention and SLA escalation flags;
- a request vault and guided workflow set; and
- a board operations pack.

The generated board pack surfaces three board-attention items, one SLA breach, and
three external-counsel referrals across eight synthetic requests.

## Core capabilities

| Capability | Deterministic output | Implementation |
| --- | --- | --- |
| Risk assessment | HIGH, MEDIUM, or LOW based on structured facts | `rules.assess_risk` |
| Priority | P1 to P4 from urgency and risk | `rules.assess_priority` |
| Routing | Owning legal queue by request type | `rules.route` |
| SLA model | Response and resolution targets | `rules.SLA` |
| Approval matrix | Human sign-off tier by value and risk | `rules.approval_chain` |
| External counsel | In-house or scoped specialist referral | `rules.external_counsel` |
| Escalation | SLA, value, dispute, and blocker flags | `rules.escalations` |
| Board reporting | Executive roll-up and request register | `board_pack.py` |
| Capacity simulation | Queue demand, binding constraints, minimum uplift, approval overflow, and scenario delta | `capacity_simulator.py` |
| Outcome control tower | Business-time SLAs, wait-state reconciliation, effort calibration, stalled-work queue, and value proxies | `outcome_control_tower.py` |
| Approval matrix view | The approval chain for every value band and risk level, unreachable combinations marked, each request in its cell | `approval_matrix.py` |
| Decision table | The rules a policy applies as one table to sign off, with the policy digest and the rules that stay in code (ADR 0016) | `decision_table.py`, `canonical.py`, `visible_text.py` |
| Policy coverage | Queues, approval tiers, referrals and escalations that no request can reach under a policy | `policy_coverage.py` |
| Request intake page | A static page that asks the request fields and per-type questions, checks the answers and saves a `legal-request.v1` file on the requester's device; it sends and decides nothing. With `--guidance`, it shows a team's own guidance for the chosen type, each text with a review record (ADR 0012) | `intake_page.py`, `data/intake_questions.json` |
| Message drafts | Request drafts from a synthetic message export, values copied only from labelled lines, every unstated decision field left blank for legal; it reads a file, sends nothing and decides nothing (ADR 0009) | `message_drafts.py`, `data/sample_messages.jsonl` |
| Request import | A request CSV from an export of a form or ticketing tool, with a review of every value that was mapped, not mapped or ambiguous; decision fields the export lacks are marked for a person to fill, `sla_breached` excepted ([format](INPUT_FORMAT.md#from-a-form-or-ticket-export)) | `request_import.py`, `data/sample_ticket_export.csv` |
| Audit trail | The intake, the routing and who must approve under the rules as a hash-chained log, and a check that finds changed, deleted, added or moved records, some of them only with the noted head ([AUDIT_TRAIL.md](AUDIT_TRAIL.md)) | `audit_trail.py` |
| Agent registry | Which AI agents may handle which requests, with permissions and approval tiers, and a hash-chained log of the actions they asked for; it changes no decision ([AGENT_REGISTRY.md](AGENT_REGISTRY.md)) | `agent_registry.py`, `data/agent_registry.json`, `data/agent_actions.json` |
| Service outcomes in the board pack | Throughput, SLA attainment and the AI-assisted share; what is not known is unknown, not zero ([CLI.md](CLI.md#service-outcomes-in-the-board-pack)) | `value_report.py` |
| Supervised agent runs | Step-by-step matter runs with evidence and a binding approval step | `agent_run.py` |
| Requester shared space | Status sharing behind a documented approval gate; an approval releases a request only as it was when the approval was given (ADR 0016) | `shared_space.py` |
| DPA clause review | Art. 28 Abs. 3 lit. a–h DSGVO (and UAbs. 2) coverage per document, element by element | `contract_intelligence.py` |

The workspace outputs add a deterministic request vault, guided workflows, a GC
command center, operational lists, and a local knowledge portal. Portal answers
cite approved local resources or return an insufficient-evidence result.

## DPA clause review (AVV / Auftragsverarbeitungsvertrag, Art. 28 GDPR / DSGVO)

The clause playbook checks a processing agreement (German: *Auftragsverarbeitungsvertrag*,
AVV) against each requirement of Article 28(3) GDPR and returns `pass`, `review`, or
`missing` per requirement, with the pinpoint citation, the statutory wording of the point
in full (as published in the Official Journal, OJ L 119, 4.5.2016) and the matched clause
excerpt. Each requirement is split into the elements the statute names: lit. a needs
documented instructions *and* the third-country transfer wording; lit. f needs the
security of processing (Art. 32), personal data breaches (Art. 33 and 34, one element),
the data protection impact assessment (Art. 35) *and* prior consultation (Art. 36),
unless the clause refers to Articles 32 to 36 as a whole; lit. h needs the information
to demonstrate compliance *and* audits including inspections. A clause passes only when every element is found; otherwise it is marked
`review` with the missing elements listed (`missing_elements` in the JSON, a column in
the Markdown). A matched term preceded by a negation within a few words ("no audits",
"keine Überprüfung") is reported as negated and yields `review`. A `missing` requirement
counts as a blocker. A ninth row covers Art. 28 Abs. 3 UAbs. 2 DSGVO (the processor
immediately informs the controller of an instruction that infringes data protection
law); when absent it yields `review`, not `missing`.

```bash
PYTHONPATH=src python -m legal_function_os.cli dpa-review --out examples
```

`make demo` writes the review of the two synthetic agreements in
[`src/legal_function_os/data/dpa_documents.json`](../src/legal_function_os/data/dpa_documents.json)
to [`examples/dpa-review.md`](../examples/dpa-review.md) and
[`examples/dpa-review.json`](../examples/dpa-review.json). DPA-001 passes every row.
DPA-002 is marked `review` for lit. a (no third-country transfer wording), lit. c (no
reference to Art. 32 DSGVO or technical and organisational measures), lit. f (breach
notice only: no security of processing, DPIA or prior consultation) and the UAbs. 2 row,
and `missing` for lit. h. The review states a coverage result of the statutory wording. It does not state
that an agreement is lawful, and it reads words, not meaning.

[DPA_OVERLAP.md](DPA_OVERLAP.md) sets these rows beside the checks of the separate
`dpa-and-data-transfer-review` project.

The check itself is deterministic and makes no model call. When an agent prepares the
input (for example through the `dpa_review` MCP tool), the model maps the agreement's
clauses to the playbook keys first, and the result depends on that mapping; a human
has to check it.

## Capacity simulation and outcome control tower

The [legal capacity simulation](../examples/legal-capacity-simulation.md) replays the
same synthetic portfolio across alternative queue, GC-approval, and
external-counsel assumptions. It makes backlog and constraint trade-offs visible
without executing a staffing decision or external instruction. Its decision brief
identifies each binding queue, approval, or coordination constraint and the minimum
illustrative uplift required to clear it. Each scenario needs a `name` and the points of at
least one queue under `queue_capacity_points`; `label`, `gc_approval_slots` and
`external_counsel_slots` can be left out, and no number may be above 1,000,000,000.

The [outcome control tower](../examples/legal-outcome-control-tower.md) (a service-delivery
dashboard: forecast versus observed outcomes) adds observed service-delivery evidence
to the forecast. A versioned synthetic event ledger reconciles gross cycle time,
business-wait time, legal-controlled time, approval dwell, SLA attainment, queue age,
effort, reopenings, and stalled work. It calibrates forecast points against observed
minutes and keeps every monetary figure inside an explicit assumption-based proxy.
Each headline tile shows its target (optional, under `kpi_targets` in the outcome
config), the difference from it in words, and the ledger's as-of time and source.

The ledger has two formats. `legal-function-os.service-event-ledger.v2` is v1 plus one
event, `closed_without_completion`, for a request that was withdrawn, declined or
closed as a duplicate. Such a request is closed and counted on its own: not as
completed work, not against the resolution target and not as stalled
([ADR 0015](adr/0015-ledger-closed-without-completion.md), with the format in full). The
tower reads both formats, and its output for a v1 ledger is unchanged. The
[output for the bundled v2 example](../examples/service-event-ledger-v2/legal-outcome-control-tower.md)
shows the count. In both formats a time has to lie in the years 1900 to 2999, and an effort is
at most 1,000,000,000 minutes. Times and the calendar are read alike under every Python
version, in each form that one of Python 3.10 to 3.15 knows: `2026-07-06T07:00:00Z`,
`2026-07-06T07:00:00.5+0100`, `20260706T070000Z`, a week date such as `2026-W28-1T07:00Z`, and,
for a time of the ledger, `24:00` as the midnight that ends the day.

Context: the
[2025 Thomson Reuters Legal Department Operations Index](https://legal.thomsonreuters.com/en/insights/reports/legal-department-operations-index)
reports under-resourcing, growing in-house workloads, and constrained budgets.
[Axiom's July 2026 research](https://www.axiomlaw.com/resources/press-releases/legal-ai-is-everywhere-but-only-7-of-legal-teams-have-made-it-work?hs_amp=true)
reports that most surveyed legal teams could not demonstrate AI return on
investment. The control tower therefore makes service outcomes and value
assumptions inspectable before a staffing, technology, or external-counsel decision.

## Specialist deal-desk case study: industrial robotics / Robotics-as-a-Service

A specialist deal-desk workflow for a synthetic 36-month, multi-site industrial
robotics transaction covering Germany and the United States. It demonstrates how the
general operating model can support a complex combination of hardware, software, AI,
deployment services, telemetry, maintenance, and recurring service fees. The "deal
room" is a generated HTML page of that review; the "decision cockpit" is its SVG summary.

Start with:

1. the [industrial RaaS case study](../RAAS_CASE_STUDY.md);
2. the generated [deal decision pack](../examples/raas-deal-pack.md);
3. the dated [primary-source manifest](../examples/raas-source-manifest.json); and
4. the generated [decision cockpit](../examples/raas-deal-desk.svg).

The generated HTML deal room is published at
[sebastianfoerste.github.io/legal-function-operating-system/raas-deal-room.html](https://sebastianfoerste.github.io/legal-function-operating-system/raas-deal-room.html)
and committed as a self-contained file at [`examples/raas-deal-room.html`](../examples/raas-deal-room.html).
Like the outcome control tower, it uses the shared design tokens
([ADR 0001](adr/0001-design-tokens.md)): it follows the reader's dark mode, fits a phone
with keyboard-reachable scrolling tables, and prints in the light palette.
A concise walkthrough is available in the [reviewer script](RAAS_REVIEWER_SCRIPT.md).

The specialist workflow preserves:

- clause-level playbook reviews and negotiation guardrails;
- signing blockers, escalation triggers, and named approvers;
- Finance review questions for IFRS 15, ASC 606, IFRS 16, and ASC 842;
- a regulatory readiness matrix with dated primary-source provenance;
- scoped external-counsel instruction packs; and
- a first 100-day legal-function implementation plan.

The signing answer for the bundled synthetic draft is explicit: **do not sign**.
Finance remains accountable for accounting conclusions, qualified external counsel
owns referred jurisdiction-specific advice, and the business retains every approval.

## Supervised agent

The supervised legal-operations agent is maintained in [`supervised-agent`](../supervised-agent).
Both components retain their own Python runtime and test gate. Their interoperability
boundary is [`contracts/legal-workflow-controls.v1.schema.json`](../contracts/legal-workflow-controls.v1.schema.json),
which normalizes review state, approval gates, source boundaries and audit events
without changing either component's public interfaces. Run `make contract-check` for
the shared contract, `make agent-check` for the agent and `make check` for the
combined gate.

The agent also carries one supervised pilot workflow from intake to an approved local
delivery package. It takes routing, service levels and the approval tier from the
rules in this package and reports through the outcome control tower's event ledger.
It is ready for a supervised trial with synthetic matters; see
[`supervised-agent/docs/pilot/CASE_STUDY.md`](../supervised-agent/docs/pilot/CASE_STUDY.md).

The pilot's review room (`/pilot` on 127.0.0.1) takes every decision in an inline
form that lists what is missing before anything is sent; the server's gates stay the
authority. Opening a synthetic matter shows the five required facts first, so a first
intake can be complete. Requesters see a plain stage, their next step and a note of
what is withheld; reviewers see the playbook's standard and fallback wording beside
each proposed change. The page uses the shared design tokens in
`src/legal_function_os/design_tokens.py` (light and dark) and stacks the changes table
on narrow screens. Reviewers also see which other simulated roles have the matter open
and on which revision, held in server memory only and never recorded, with a reload
prompt when the matter has moved on (ADR 0005). They also see the time spent on the
matter, in calendar and business hours against its service levels, measured by the
outcome control tower on one clock. Their history is one timeline of the
matter's event chain, grouped by version, with each event marked as a command, refusal,
decision or export; the chain check comes first, and a broken chain marks its first bad
event. The pilot's measurement report lists
the playbook rules reviewers keep overriding in closed matters, as proposals for the
legal team; it never changes the playbook. The reasons and the research behind these choices are in
[`docs/research/adaptation-plan.md`](research/adaptation-plan.md) and the
[architecture decision records](adr/README.md).

## Run from a clone

```bash
git clone https://github.com/sebastianfoerste/legal-function-operating-system
cd legal-function-operating-system
make install
make test
make demo
make check
```

Python 3.10 or later, standard library only. Execution is offline and deterministic.

`make demo` regenerates:

- [`examples/board-pack.md`](../examples/board-pack.md) / [`.json`](../examples/board-pack.json)
- [`examples/legal-capacity-simulation.md`](../examples/legal-capacity-simulation.md) / [`.json`](../examples/legal-capacity-simulation.json)
- [`examples/legal-outcome-control-tower.md`](../examples/legal-outcome-control-tower.md) / [`.json`](../examples/legal-outcome-control-tower.json) / [`.html`](../examples/legal-outcome-control-tower.html)
- [`examples/service-event-ledger-v2/legal-outcome-control-tower.md`](../examples/service-event-ledger-v2/legal-outcome-control-tower.md) / [`.json`](../examples/service-event-ledger-v2/legal-outcome-control-tower.json) / [`.html`](../examples/service-event-ledger-v2/legal-outcome-control-tower.html)
- [`examples/approval-matrix.md`](../examples/approval-matrix.md) / [`.json`](../examples/approval-matrix.json) / [`.html`](../examples/approval-matrix.html)
- [`examples/decision-table.md`](../examples/decision-table.md) / [`.json`](../examples/decision-table.json)
- [`examples/intake-page.html`](../examples/intake-page.html)
- [`examples/message-drafts.md`](../examples/message-drafts.md) / [`.json`](../examples/message-drafts.json)
- [`examples/imported-requests.csv`](../examples/imported-requests.csv) with its review, [`examples/import-review.md`](../examples/import-review.md) / [`.json`](../examples/import-review.json)
- [`examples/audit-trail.jsonl`](../examples/audit-trail.jsonl)
- [`examples/agent-registry.md`](../examples/agent-registry.md) / [`.json`](../examples/agent-registry.json) and [`examples/agent-actions.jsonl`](../examples/agent-actions.jsonl)
- [`examples/board-pack-with-outcomes/board-pack.md`](../examples/board-pack-with-outcomes/board-pack.md) / [`.json`](../examples/board-pack-with-outcomes/board-pack.json)
- [`examples/raas-deal-pack.md`](../examples/raas-deal-pack.md) / [`.json`](../examples/raas-deal-pack.json)
- [`examples/raas-deal-room.html`](../examples/raas-deal-room.html)
- [`examples/raas-deal-desk.svg`](../examples/raas-deal-desk.svg)
- [`examples/raas-source-manifest.json`](../examples/raas-source-manifest.json)

The specialist signing gate can be used in a pipeline:

```bash
PYTHONPATH=src python -m legal_function_os.raas_cli \
  --input src/legal_function_os/data/raas_deal.json \
  --out examples \
  --fail-on-blocker
```

Ordinary generation exits with status `0`. A blocked signing gate exits with
status `1`. Invalid input exits with status `2`.

## Repository structure

```text
src/legal_function_os/
  rules.py                 general request routing and approval rules
  board_pack.py            board operations pack
  outcome_control_tower.py observed service outcomes and value proxies
  approval_matrix.py       approval chain by value band and risk, from the rules
  decision_table.py        everything a policy decides, as a table to sign off
  policy_coverage.py       outcomes of the rules a policy cannot reach
  canonical.py             canonical JSON and its SHA-256, for every new digest
  iso_times.py             reads a date, a clock time or a moment alike under every Python
  json_values.py           checks of one value of a JSON input: its type, number and characters
  visible_text.py          white space and invisible characters of a policy text spelled out,
                           its Markdown escapes, and the characters a reader sees counted
  intake_page.py           intake page: question files, the saved request, the page
  message_drafts.py        request drafts from a synthetic message export (JSON lines)
  request_import.py        request CSV and review from a form or ticket export
  audit_trail.py           hash-chained log of the decisions, and its check
  agent_registry.py        AI agents, their limits, and the log of their actions
  value_report.py          throughput, SLA attainment and AI-assisted share for the board pack
  workspace.py             request vault and GC command center
  collaboration_workspace.py
                           approved local knowledge and supervised workflows
  raas_deal_desk.py        stable specialist deal-desk facade
  raas_models.py           versioned input contract and validation
  raas_rules.py            playbook, Finance, regulation, counsel, and plan rules
  raas_sources.py          dated primary-source registry
  raas_renderers.py        Markdown, HTML, SVG, and JSON outputs
  raas_cli.py              artifact generation and blocker gate
  bundled.py               locates the synthetic data shipped in the wheel; reads the JSON a
                           command is given and words a file it cannot read or write
  data/                    synthetic data, packaged so the demo runs uninstalled
    sample_requests.json   synthetic general legal requests
    sample_messages.jsonl  synthetic message export for message-drafts
    sample_ticket_export.csv  synthetic ticket export for request-import
    agent_registry.json    synthetic AI agents, their limits and approval tiers
    agent_actions.json     synthetic actions those agents asked for
    service_events.json    versioned synthetic request lifecycle
    service_events_v2.json the same lifecycle in the second ledger format, with three
                           requests closed without completion
    outcome_config.json    business calendar, value assumptions and KPI targets
    capacity_scenarios.json  illustrative capacity constraints
    dpa_documents.json     synthetic Art. 28 GDPR processing agreements
    raas_deal.json         synthetic specialist transaction
examples/                  committed reviewer and machine-readable outputs
site/                      generated Pages site (not committed)
tests/                     deterministic standard-library tests
scripts/                   artifact, site, and contract verification
```

## Controls

- Synthetic inputs only.
- Deterministic offline execution.
- Human approval for every consequential position.
- Primary-source provenance for regulatory controls.
- Explicit Finance and external-counsel review boundaries.
- No external communication.
- No contract signature or self-approval.
- No client or customer data.
- No automated legal or accounting conclusion.
