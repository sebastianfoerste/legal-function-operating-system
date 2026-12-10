# Legal Function Outcome Control Tower

**Observed at: 2026-07-17T16:00:00+00:00**

## KPI tiles

| KPI | Value | Against target | As of | Source |
| --- | --- | --- | --- | --- |
| Completed requests | 4/8 | -20.0 pp against target 70.0%: below target | 2026-07-17T16:00:00+00:00 | Service-event ledger, 48 events over 8 requests; target from the outcome config |
| Response SLA attainment | 85.7% | -4.3 pp against target 90.0%: below target | 2026-07-17T16:00:00+00:00 | Service-event ledger, 48 events over 8 requests; first response in business hours against each service level; target from the outcome config |
| Stalled requests | 1 | +1 against target 0: above target | 2026-07-17T16:00:00+00:00 | Service-event ledger, 48 events over 8 requests; open and inactive for 16 business hours or more; target from the outcome config |
| Binding queue | Commercial | No target set | 2026-07-17T16:00:00+00:00 | Queue calibration; most stalled, then most open requests |

## Executive outcome

- Requests: 8
- Completed: 4
- Open: 1
- Closed without completion: 3 (declined 1, duplicate 1, withdrawn 1)
- Stalled: 1
- Response SLA attainment: 85.7%
- Resolution SLA attainment: 50.0%
- Binding queue: Commercial

## Queue calibration

| Queue | Requests | Open | Closed without completion | Stalled | Planned points | Observed minutes | Minutes per point |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Commercial | 3 | 1 | 1 | 1 | 10 | 510 | 51.00 |
| Corporate / GC | 1 | 0 | 0 | 0 | 10 | 365 | 36.50 |
| Employment | 1 | 0 | 1 | 0 | 0 | 0 | n/a |
| Litigation | 1 | 0 | 0 | 0 | 13 | 340 | 26.15 |
| Privacy | 2 | 0 | 1 | 0 | 9 | 305 | 33.89 |

## Value proxies

All monetary figures are assumption-based management proxies over synthetic effort records. They are not realised savings or accounting conclusions.

- Estimated internal cost: EUR 5201.25
- Estimated labour-efficiency value: EUR 2706.67
- Estimated external-spend avoidance: EUR 2780.83

## Stalled action queue

- `REQ-1001` (Commercial, work_started, 26.00h): Review ownership, priority, and the next controlled step.

## Request outcomes

| Request | Queue | State | Gross h | Business wait h | Legal-controlled h | Response SLA | Resolution SLA |
| --- | --- | --- | ---: | ---: | ---: | --- | --- |
| REQ-1001 | Commercial | work_started | 81.00 | 5.00 | 76.00 | met | open |
| REQ-1002 | Privacy | closed_without_completion (withdrawn) | 19.00 | 9.00 | 10.00 | met | not_applicable |
| REQ-1003 | Commercial | completed | 3.00 | 0.00 | 3.00 | met | met |
| REQ-1004 | Privacy | completed | 22.00 | 0.00 | 22.00 | met | met |
| REQ-1005 | Corporate / GC | completed | 34.50 | 0.00 | 34.50 | met | breached |
| REQ-1006 | Commercial | closed_without_completion (declined) | 1.50 | 0.00 | 1.50 | met | not_applicable |
| REQ-1007 | Litigation | completed | 36.00 | 0.00 | 36.00 | breached | breached |
| REQ-1008 | Employment | closed_without_completion (duplicate) | 1.00 | 0.00 | 1.00 | unmeasured | not_applicable |

## Review gate

A human legal-operations owner must validate event completeness, calendar settings, effort records, value assumptions, and every staffing or external-counsel decision.
