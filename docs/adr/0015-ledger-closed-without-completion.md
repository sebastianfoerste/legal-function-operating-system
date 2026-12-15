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
   stays in the pilot's own records. Corrected in place on 2026-12-14: the bridge writes
   the closing entry only at a time the parent takes. Where the time of the closing event
   lies before the latest entry of the matter, or is not a time with a time zone, it
   writes no closing entry, and the row of that matter stays open as it did before this
   record. A closing at exactly the time of the latest entry is written. The note of
   2026-12-14 says why.
10. **The parent outcome view shows the row closed.** `metrics.to_parent_ledger` writes
    the event at the scripted time of the closing event and writes the ledger in v2 only
    when a matter of the store was closed so. A store without such a matter is written
    in v1 exactly as before. Added on 2026-12-14: the rehearsal reads its ledger one hour
    after the latest entry, and for a ledger it writes in v2 `metrics.to_parent_ledger`
    finds the latest by comparing the times as times. For a ledger it writes in v1 it
    finds the latest by comparing them as text, as before. The owner's delegate decided
    it that day, and the note of 2026-12-14 says what it changes.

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
- **A closing stamped before the latest entry of its matter** (added on 2026-12-14). The
  parent refuses a whole ledger in which an entry of a request is earlier than the entry
  before it. A closing event whose scripted time lies before the latest ledger entry of
  its matter therefore writes no closing entry. The row stays open, the ledger of a store
  with no other closing stays v1, and the parent outcome view of the whole store is the
  view the store gave before that closing. The same holds for a closing whose scripted
  time is not a time with a time zone. No time is moved and none is made up. A closing
  stamped at exactly the time of the latest entry is written and closes the row, because
  the parent takes two entries of a request at the same time. The room has no timing for
  a matter whose closing is stamped before an entry of it, as before: it reads a closed
  matter at the time of its closing event, and the parent refuses an entry after the time
  a ledger is read at.
- **Scripted times out of order** (recorded on 2026-12-14, and so before this record).
  The bridge checks the time of no other entry. Where the scripted time of an event lies
  before the entry before it, the parent refuses the ledger and the store has no parent
  outcome view. Two closings are reported as an entry of their own before they close: a
  decline or a duplicate on a request that was never acknowledged as `acknowledged`, and
  a closing that ends a snooze as `resumed`, both at the time of the closing. Stamped
  before the entry before it, that entry stops the view as it did before this record. The
  closing entry is then not written either, so the ledger is the one it was. `pilot
  verify` catches no error of the parent tower: where the view cannot be built it ends in
  a Python traceback and writes no `parent-outcome-view.json`. No scenario script stamps
  a step before the step before it.
- **The time a v1 rehearsal ledger is read at** (recorded on 2026-12-14 for every
  rehearsal ledger, and so before this record; a decision of the same day leaves it for
  v1 only). The rehearsal reads its ledger one hour after the latest entry, and for a
  ledger it writes in v1 `metrics.to_parent_ledger` finds the latest by comparing the
  times as text. Every scripted time of the three scripts is a whole second in UTC that
  ends in `Z`, where text and time agree. An entry written with another offset can be the
  latest in time and not as text. The ledger is then read at a time before that entry,
  and the parent refuses it: where the start of the review is stamped `08:00:00-05:00`
  after `acknowledged` at `09:10:00Z`, the ledger is read at `10:10:00Z`, and the store
  has no parent outcome view. The comparison is left as it is for v1: it sets the
  `as_of_utc` of every v1 ledger the rehearsal writes, and a v1 writer writes what it
  wrote. With entries at `09:20:00Z` and `09:20:00.500000Z` a v1 ledger is read at
  `10:20:00Z`, and compared as times it would be read at `10:20:00.500000Z`. A ledger
  with a closing entry is written in v2 and compares the times as times (Decision 10), so
  a closing entry is no such entry any more.
- **The Pages site** shows the v1 example as before. The v2 example is not published
  there.

Note (2026-12-14): a closing stamped before the latest entry of its matter writes no
closing entry. The owner's decision of 2026-12-01 stands as recorded. The owner's delegate
decided this case on 2026-12-14.

- **What was wrong.** As built on 2026-12-10 the bridge wrote the closing entry at the
  time of the closing event, whatever that time was. A scripted store held the first
  script up to `review_started`, where the ledger ends with `work_started` at 09:20, and
  a withdrawal stamped 09:00. Its closing entry stood at 09:00 after an entry at 09:20,
  the parent refused the ledger ("event PM-ROUTINE-001-05 is out of chronological order
  for PM-ROUTINE-001"), and the store had no parent outcome view. Before this record the
  same store gave a view with the row open. A closing whose scripted time was not a time
  with a time zone left the store without a view as well.
- **What holds now.** The bridge writes the closing entry only at a time the parent
  takes: a time with a time zone that no entry of the matter is later than. Otherwise it
  writes none, as for a closing without a scripted time. The row stays open, a store with
  no other closing is written in v1 as before this record, and the view of the whole
  store is built. Times are compared as times, so the same moment written with another
  offset is the same time.
- **Not chosen.** The time of the closing is not moved to the time of the latest entry,
  and no time is made up: the ledger would say that the request closed at a time no
  event of the matter holds.
- **A closing at the time of the latest entry** is written, and the row closes. The
  parent refuses an entry that is earlier than the entry before it and takes one at the
  same time. A decline on a request that was never acknowledged was written so from the
  start: `acknowledged` and the closing entry at one time.
- **Corrected in place.** Decision 9 said that the bridge ends the ledger of every such
  matter with the event, at the time of the closing event. It now names the exception.
  "What stays out" has three more items, each with its day.
- **Recorded and not changed.** The second of those items was so before this record: an
  entry stamped before the entry before it stops the view of the store, and `pilot
  verify` ends in a traceback where the view cannot be built. The third was so before
  this record as well, and it is not changed for a v1 ledger: the time such a ledger is
  read at is found by comparing times as text.
- **Recorded as a limit, then decided and changed for v2.** The third of those items was
  first recorded on this day as a limit of every rehearsal ledger. It named a closing
  entry: a withdrawal stamped `08:00:00-05:00`, which is 13:00 in UTC, after
  `work_started` at `09:20:00Z` was written, the ledger was read at `10:20:00Z`, the
  parent refused it ("event PM-ROUTINE-001-05 occurs after as_of_utc"), and the store had
  no parent outcome view. Before this record the same store gave a view with the row
  open. The owner's delegate decided it on 2026-12-14: compare as times for v2 ledgers
  only. A ledger that holds a closing entry is written in v2, and
  `metrics.to_parent_ledger` now sets the time it is read at one hour after its latest
  entry as a time. That store has a view, its ledger is read at `09:00:00-05:00`, which
  is 14:00 in UTC, and its row is closed as withdrawn. Every entry of such a ledger is
  compared, not the closing entry alone.
- **What the read time of a v2 ledger looks like.** It is written as before: one hour
  after the latest entry, in the offset of that entry, with `Z` for an offset of zero and
  with its fraction of a second. Of entries at one moment the latest as text is taken. A
  v2 ledger in which text and time agree on the latest entry is therefore read at the
  time it was read at. They agree where every time is written as the three scripts write
  theirs, a whole second in UTC that ends in `Z`. Where they do not agree, a ledger that
  the parent read is now read later: a closing at `09:20:00.500000Z` after `work_started`
  at `09:20:00Z` is read at `10:20:00.500000Z` and was read at `10:20:00Z`. An entry
  whose time is not a time with a time zone is not compared. The parent refuses the
  ledger for that entry, and such a store had no view before either.
- **What stays for v1.** A ledger without a closing entry is written in v1, byte for byte
  as before: the line that compares the times as text is the line it was. Comparing as
  times for every ledger was not chosen, because it would change what a v1 writer writes.
  The limit stays for v1, and the third of those items now names that case only.
  Decision 10 has the rule. The room's ledger of one matter needed no change:
  `timing.matter_timing` has compared times as times since it was written.
- **Unchanged.** Both formats, the tower, the three scenario scripts, the dated rehearsal
  of 2026-10-06 and every schema file. A ledger that the bridge wrote on 2026-12-10 and
  the parent read is written as it was, entry for entry. Its read time is the one it was
  where text and time agree on its latest entry.
- **Tests.** `supervised-agent/tests/test_pilot_closed_without_completion.py` holds the
  store this was shown on, three more closings stamped before the latest entry, such a
  row beside a row that closes, a closing at the time of the latest entry, a closing
  whose time is no time with a time zone, `pilot verify` on such a store, and the
  second new item as it was. For the time a ledger is read at it holds the store the
  limit was shown on, closings with another offset and with a fraction of a second, a
  ledger in which another entry than the closing is the latest, and four v1 ledgers by
  their hash, one of them the ledger the parent refuses.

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
