# 0015. A second ledger format closes a request without completion

- Status: Accepted
- Date: 2026-12-10
- Records the owner's decision of 2026-12-01: parent tower rows for matters closed
  without delivery close. They are not counted as completed work, not measured against the
  resolution target and not counted as stalled, and they are counted on their own. Built
  on 2026-12-10.
- Closes the item that [ADR 0010](0010-triage-verbs.md) recorded under "Known and out of
  scope".

## Context

The outcome control tower reads a service-event ledger in the format
`legal-function-os.service-event-ledger.v1`. The format is defined in one place,
`src/legal_function_os/outcome_control_tower.py`: the name, eleven event types, the
transitions between them and the checks of `_validate_inputs`. No schema file under
`contracts/` describes it, `contracts/README.md` names it in one sentence, and
`docs/INPUT_FORMAT.md` describes the request inputs only. Its documented example is the
bundled `src/legal_function_os/data/service_events.json`.

The ledger has one reader, `build_outcome_control_tower`. The command
`legal-function-os control-tower --events`, the flag `--events-input`, `make demo` and
`make check-generated` reach it, and so do the pilot's parent outcome view
(`metrics.build_parent_outcome_view`) and the review room's timing
(`timing.matter_timing`). The board pack and the capacity simulation do not read a
ledger, no MCP tool takes one, and the Pages site copies the tower's HTML for the bundled
v1 example. The records name no reader outside this repository.

The ledger has three writers. The bundled example is written by hand. The pilot writes
one ledger of all scripted matters for the rehearsal (`metrics.to_parent_ledger`) and one
ledger of a single matter for the room's timing, both through `ledger.matter_ledger`.

In v1 a request ends with `completed` or it stays open. `completed` follows
`work_started`, `resumed` or `approved`, counts the request as completed work and
measures it against the resolution target. A row that never completes is measured up to
the time the ledger is read: its gross time, a running wait and its inactive time grow,
its resolution target reads `open`, and once it has been inactive for the configured
time (16 business hours in the bundled outcome config) it is counted as stalled and
listed in the action queue.

The pilot closes a matter without delivery in three ways: a withdrawal, a decline and a
duplicate. Its ledger had nothing to say so. A store with one delivered matter and one
matter of each of the three showed three open rows in the parent outcome view, and all
three were counted as stalled and listed in the action queue once the ledger was read 16
business hours after the last of them had closed.

## Decision

1. **A second format.** `legal-function-os.service-event-ledger.v2` is v1 plus one event
   type, `closed_without_completion`. Nothing else is added and nothing of v1 is changed.
2. **Where the event may stand.** It may follow `submitted`, `acknowledged`, `assigned`,
   `work_started`, `waiting_on_business`, `resumed`, `approval_requested`, `approved` and
   `reopened`. It may not start a request and may not follow `completed`: a completed
   request is completed work. Nothing follows it: no state event and no
   `external_counsel_referred`. It ends a wait on the business that was still running.
3. **A reason category and no text.** The event carries `reason_category`, one of
   `withdrawn`, `declined` and `duplicate`, the three ways the pilot can close a matter
   without delivery. An event without one of the three is refused. The format has no
   field for the reason a person typed.
4. **A v1 ledger is read as before.** It stays valid, the event is not an event type of
   v1, and the tower's output for it does not change by a byte.
5. **A v2 ledger without the event** is checked by the same rules as the same ledger in
   v1, and every number the v1 output holds is the same. Its output is the second output
   format of Decision 8, with each new count at 0.
6. **One reader, both formats.** `build_outcome_control_tower` reads both, so the command,
   the flag, the pilot's parent outcome view and the room's timing take both. An unknown
   format is refused as before, with a `ValueError`. Its message now names both formats.
7. **A writer writes v1 whenever it can.** `ledger_schema_for` in the tower's module
   answers the format for a list of events: v1 whenever none of them is
   `closed_without_completion`, and v2 only when one is. A ledger that could be written
   before this record is therefore written byte for byte as it was.
8. **The tower's output follows the ledger's format.** For a v1 ledger it is
   `legal-function-os.outcome-control-tower.v1`, unchanged. For a v2 ledger it is
   `legal-function-os.outcome-control-tower.v2`: the v1 output plus the count of requests
   closed without completion, in total and by reason category, a count per queue and the
   reason category of each request row. No field, state or value is added to the v1
   output.
9. **The pilot's bridge writes the event.** `ledger.matter_ledger` ends the ledger of a
   matter that was withdrawn, declined or marked a duplicate with
   `closed_without_completion`, at the time of the closing event of the matter and after
   whatever that event was reported as before. The reason category is `withdrawn` for
   `matter_withdrawn`, `declined` for `matter_declined` and `duplicate` for
   `matter_marked_duplicate`. The note of the entry is the fixed sentence that names the
   pilot event, as on every entry written from an event, and the reason a person typed
   stays in the pilot's own records.
10. **The parent outcome view shows the row closed.** `metrics.to_parent_ledger` writes
    the event at the scripted time of the closing event and writes the ledger in v2 only
    when a matter of the store was closed so. A store without such a matter is written
    in v1 exactly as before.

## The second format in full

A ledger is one JSON object.

| Key | Value |
| --- | --- |
| `schema` | `legal-function-os.service-event-ledger.v2` |
| `as_of_utc` | The time the ledger is read at: ISO 8601 with a time zone |
| `events` | A list of at least one event object |

An event is one JSON object.

| Key | Required | Value |
| --- | --- | --- |
| `event_id` | yes | Text, unique in the ledger |
| `request_id` | yes | The id of one of the requests the tower is given |
| `event_type` | yes | One of the twelve event types below |
| `occurred_at_utc` | yes | ISO 8601 with a time zone, not later than `as_of_utc`, and not earlier than the event before it of the same request |
| `effort_minutes` | no | A whole number of at least 0 |
| `actor_role` | no | The role whose hourly cost the effort is valued at; the default role of the outcome config where it is missing or unknown |
| `reason_category` | on `closed_without_completion` | `withdrawn`, `declined` or `duplicate` |

Any other key, such as `note`, is copied to the timeline of the request and is not read.
Every request needs at least one event. The events of a request are read in the order of
their time and, at the same time, of their `event_id`.

| After | May follow |
| --- | --- |
| the start of a request | `submitted` |
| `submitted` | `acknowledged`, `closed_without_completion` |
| `acknowledged` | `assigned`, `closed_without_completion` |
| `assigned` | `work_started`, `closed_without_completion` |
| `work_started` | `waiting_on_business`, `approval_requested`, `completed`, `closed_without_completion` |
| `waiting_on_business` | `resumed`, `closed_without_completion` |
| `resumed` | `work_started`, `waiting_on_business`, `approval_requested`, `completed`, `closed_without_completion` |
| `approval_requested` | `approved`, `waiting_on_business`, `closed_without_completion` |
| `approved` | `completed`, `closed_without_completion` |
| `completed` | `reopened` |
| `reopened` | `work_started`, `waiting_on_business`, `closed_without_completion` |
| `closed_without_completion` | nothing |

`external_counsel_referred` is the twelfth event type. It changes no state and may stand
anywhere but at the start of a request and after `submitted`, `acknowledged`, `completed`
or `closed_without_completion`. Without the last row of this table, the entry
`closed_without_completion` in its other rows and the key `reason_category`, the tables
are v1.

A request closed without completion, in a v2 ledger:

```json
{
  "schema": "legal-function-os.service-event-ledger.v2",
  "as_of_utc": "2026-07-17T16:00:00Z",
  "events": [
    {
      "event_id": "EVT-1008-01",
      "request_id": "REQ-1008",
      "event_type": "submitted",
      "occurred_at_utc": "2026-07-09T07:00:00Z",
      "actor_role": "Business Requester",
      "note": "Synthetic employment offer submitted."
    },
    {
      "event_id": "EVT-1008-02",
      "request_id": "REQ-1008",
      "event_type": "closed_without_completion",
      "occurred_at_utc": "2026-07-09T08:00:00Z",
      "actor_role": "Legal Operations",
      "effort_minutes": 5,
      "reason_category": "duplicate"
    }
  ]
}
```

The bundled example is `src/legal_function_os/data/service_events_v2.json`: the v1
example with one request withdrawn while it waited on the business, one declined after
legal's first response and one closed as a duplicate before any response. `make demo`
writes the tower's output for it to `examples/service-event-ledger-v2/`, and
`make check-generated` compares it.

## What each number does

A row closed without completion is a row whose last state event is
`closed_without_completion`. The rule behind each number: the row is closed, what was
recorded for it counts as for any row, and no measure of delivered work counts it.

In its row of `requests`:

- `state` is `closed_without_completion`, and `closed_without_completion_reason` is its
  reason category. That key is in every row of a v2 output and is `null` for a row that
  was not closed so.
- `request_id`, `title`, `request_type`, `queue`, `priority`, `risk`, `submitted_at_utc`
  and the two targets, `response_target_business_hours` and
  `resolution_target_business_hours`, are read from the request and its submission as for
  any row. The resolution target is shown and nothing is measured against it.
- `last_event_at_utc` is the time of the closing event.
- `gross_cycle_business_hours` runs from the submission to the closing event, as it runs
  to `completed` for a completed row. An open row runs to the time the ledger is read.
- `business_wait_hours` counts a wait that was still running up to the closing event, and
  `legal_controlled_hours` is the gross time less the waits. `approval_dwell_hours`
  counts an approval that was requested and not given up to the closing event.
- `inactive_business_hours` is 0 and `stalled` is false, so the row is not in
  `action_queue`.
- `first_response_business_hours` and `response_sla` are measured as for any row: from
  `submitted` to the first `acknowledged`. A row closed before any response has none: its
  response target reads `unmeasured`, and it is in neither count of the response
  attainment.
- `resolution_sla` is `not_applicable`, and the row is in neither count of the resolution
  attainment.
- `reopen_count`, `planned_effort_points` and `observed_effort_minutes` are counted as
  for any row. Effort recorded on the closing event is effort of the row.
- In `value_proxy` the internal cost is the cost of the recorded effort, as for any row.
  The estimated minutes avoided, the labour-efficiency value and the external-spend
  avoidance are 0: nothing was delivered, so no saving is claimed. The baseline is read
  as for any row.
- `timeline` holds the closing event as it was given, with its reason category.

In `executive_summary`:

- `requests` counts the row. `completed_requests` and `open_requests` do not, and
  `stalled_requests` does not.
- `closed_without_completion_requests` counts it, and
  `closed_without_completion_by_reason` counts it under its reason category. All three
  categories are listed, with 0 where no row closed so.
- `throughput_rate` is the completed rows over all rows, as in v1. The row is in the
  denominator and not in the numerator: it was a request, and it was not completed.
- `response_sla_attainment` counts it where it got a first response.
  `resolution_sla_attainment` does not count it.
- `reopen_count` counts its reopenings. `states` counts it under
  `closed_without_completion`.
- `binding_queue` is read from the queue rows, in which the row is neither stalled nor
  open.

In the rest of the output:

- The four tiles of `kpi_tiles` are the ones of v1. "Completed requests" shows the
  completed rows over all rows, and "Stalled requests" does not count the row.
- The totals of `value_proxy` hold its internal cost and nothing else of it.
- In `queue_calibration`, `requests` counts the row and
  `closed_without_completion_requests` counts it on its own. `open_requests` and
  `stalled_requests` do not. Its planned points and its recorded effort are left out of
  `planned_effort_points`, `observed_effort_minutes` and `observed_minutes_per_point`:
  the plan for it will not be carried out, and a calibration over it would set a full
  plan against part of the work for good. `bottlenecks` sorts the same rows.
- `schema` and `source.ledger_schema` name the v2 formats. `source.request_count` and
  `source.event_count` count the row and its closing event.
- `generated_at_utc`, `source.config_schema`, `calendar`, `kpi_targets`, `review_gate`
  and `external_action_allowed` are what they are for a v1 ledger.
- The Markdown and the HTML show the count with its reasons, a column "Closed without
  completion" in the queue table, and the state of the row with its reason category.

For a v2 ledger without the event the new counts are 0 and the reason of every row is
`null`.

## Consequences

- In the pilot's parent outcome view a withdrawn, declined or duplicate matter is closed.
  The store of the Context shows one completed request, three closed without completion,
  one of each reason, none open and none stalled.
- The closing entry follows what the closing event was reported as before. A decline or
  a duplicate on an unacknowledged request is `acknowledged` and then closed, both at the
  time of the closing. A closing that ends a snooze is `resumed` and then closed. A
  withdrawal while a question to the requester is open closes the request from
  `waiting_on_business`. A request withdrawn before legal responded closes from
  `submitted`, and its response target stays `unmeasured`.
- Without its closing entries, the ledger of a store is the ledger it was before, entry
  for entry. Two things move with the closing entry. Effort recorded since the last
  reported event travels with it, so the row holds effort that had no entry to travel
  with. And the rehearsal reads its ledger one hour after the latest entry, which is now
  the closing entry where it is the latest.
- The room's timing of a matter is unchanged. It measured a closed matter to its closing
  event and called its resolution target not applicable before, and it reads the same
  from the tower now. Its one-matter ledger is written in v2 where the matter was closed
  without delivery.
- The pilot asks the tower's module for the format of each ledger it writes
  (`ledger_schema_for`), so it needs the tower's module of this record or later. In this
  repository both come from one checkout.
- No scenario script closes a matter without delivery. The three scripts and the dated
  rehearsal of 2026-10-06 are unchanged. A fresh rehearsal writes a v1 ledger and the
  parent outcome view it wrote before this record, byte for byte. It passes the checks of
  the dated rehearsal with the same steps, and `make demo` writes the same v1 examples.
- New files: the bundled v2 example and the tower's output for it, in Markdown, JSON and
  HTML. No file under `contracts/` but its README changes.
- Corrected in place, because this record made them untrue. ADR 0010 said under "Known
  and out of scope" that such rows "stay open" and that "only the rehearsal's parent
  outcome view shows them open". Its note of 2026-12-10 quotes what stood there. The
  adaptation plan said the same under F10 and under the owner choice of 2026-11-20 on
  withdrawn matters.
- Choices the owner can revisit without a new record: whether a row closed without
  completion stays in the denominator of the throughput rate (chosen: yes), whether its
  planned points and effort are left out of the queue calibration (chosen: yes), and
  whether it claims a labour-efficiency value or an external-spend avoidance (chosen:
  no).
- Tests: `tests/test_service_event_ledger_v2.py` holds the format rules, the numbers, the
  outputs and the examples. `supervised-agent/tests/test_pilot_closed_without_completion.py`
  holds the bridge, the parent outcome view and the room's timing for a withdrawal, a
  decline and a duplicate in each state a matter can be closed in, and a store without
  one. `tests/test_research_docs.py` holds this record, its row in the index and the note
  in ADR 0010.

## What stays out

- **v1 is not changed.** A v1 ledger cannot close a request without completion. A row of
  a v1 ledger that never completes stays open and is counted as stalled, as before.
- **No reopening.** Nothing follows `closed_without_completion`. The pilot's three ways to
  close a matter without delivery lead to states that accept no command.
- **No reason text and no further category.** The three categories are what the pilot can
  close for. Another category is another format version.
- **No target for the new count.** `legal-function-os.outcome-config.v1` is unchanged, and
  the count has no KPI tile.
- **No schema file.** v1 has none, and the tower's module stays the definition of both
  formats.
- **A closing without a scripted time.** The rehearsal's ledger holds scripted events
  only. A matter of a scripted store that was closed by a command without a scripted time
  keeps its row open in the parent outcome view, as before. The room measures such a
  matter on the recorded clock, where its closing event has a time.
- **The Pages site** shows the v1 example as before. The v2 example is not published
  there.

## Alternatives rejected

- **Add the event to v1.** A v1 reader that met it would refuse the ledger, and the rule
  for v1 formats is that no event type is added to them.
- **Report the closing as `completed`.** The request would count as completed work and be
  measured against the resolution target, and `completed` cannot follow `submitted`,
  `acknowledged` or `assigned`.
- **Leave such requests out of the ledger.** A request legal received and answered would
  vanish from the response measure and from every count.
- **Carry the typed reason in the event.** The ledger would hold free text of a matter,
  and the tower copies every key of an event to its output.
- **Keep one output format and add the counts to it.** The v1 output would gain fields, a
  state and a value of `resolution_sla`, which the rule for v1 formats excludes.
- **Write the v1 output for a v2 ledger without the event.** That output would name a
  ledger format in `source.ledger_schema` that no v1 output has named, a new value in a
  v1 format, and the format of the output would depend on the rows and not on the format
  that was read.
- **Write v2 always.** Every ledger the pilot writes today would change, and a reader
  that knows v1 only would refuse it.
